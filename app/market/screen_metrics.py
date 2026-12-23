from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, insert, select, text
from sqlalchemy.orm import Session

from ..config import EARNINGS_PARAMS as EP
from ..db import run_sqlite_write
from ..models import DailyPrice, Indicator, MarginBalance, ScreenMetric, Topix
from ..revisions import ACTUAL, revision_rows
from .adjust import RIGHTS_ISSUE
from .analytics import (ORDER, SIGNED, find_statement, growth_cell, growth_map, is_actual, metrics,
                        prefetch_full_history, quarter_summary, same_period_last_year, shift_year)
from .forecast_range import parse_raw
from .forecasts import num
from .margin import balances_on, margin_ratio, margin_types_on
from .market_index import POPULATION
from .reported import period_newest_last
from .revisions import statement_points
from .stock_classes import OPEN
from .valuation import valuation

JST = ZoneInfo("Asia/Tokyo")
CODES_PER_CHUNK = 200
PRICE_LOOKBACK_DAYS = 400
TURNOVER_DAYS = 20
GROWTH_SPANS = (2, 3, 5)
ITEMS = {"sales": "net_sales", "gp": "gross_profit", "op": "operating_profit", "np": "profit", "eps": "eps"}
FORECAST_ITEMS = ("sales", "op", "np", "eps")
DIVIDEND_PARTS = (("Div1Q", 9), ("Div2Q", 6), ("Div3Q", 3), ("DivFY", 0))
RECORD_DATE_LAG_DAYS = 5
SAME_DIVIDEND = 0.001

Splits = list[tuple[date, float]]
Row = dict[str, Any]


def _tol() -> int:
    return EP["fy_match_tol_days"]


def _last_annual_end(hist: list) -> date | None:
    return max((s.fiscal_year_end for s in hist
                if is_actual(s) and ORDER.get(s.type_of_period or "") == 4 and s.fiscal_year_end), default=None)


def annual_growth(hist: list) -> Row:
    end = _last_annual_end(hist)
    if end is None:
        return {}
    years = [find_statement(hist, shift_year(end, -i), "FY", _tol()) for i in range(max(GROWTH_SPANS) + 1)]
    linked = [cur is not None and same_period_last_year(cur, prev) is not None for cur, prev in zip(years, years[1:])]
    values = [metrics(s) if s is not None else {} for s in years]
    out: Row = {}
    for name, key in ITEMS.items():
        v = [x.get(key) for x in values]
        pct = [growth_cell(v[i], v[i + 1], SIGNED[key])["pct"] if ok else None for i, ok in enumerate(linked)]
        out[f"{name}_growth_1y"] = pct[0]
        for n in GROWTH_SPANS:
            if None not in pct[:n]:
                out[f"{name}_growth_min_{n}y"] = min(pct[:n])
            if all(linked[:n]) and v[0] is not None and v[n] is not None and v[0] > 0 and v[n] > 0:
                out[f"{name}_growth_avg_{n}y"] = round(((v[0] / v[n]) ** (1 / n) - 1) * 100, 1)
    op, sales = values[0].get("operating_profit"), values[0].get("net_sales")
    if op is not None and sales and sales > 0:
        out["op_margin"] = round(op / sales * 100, 1)
    return out


def latest_quarter(db: Session, hist: list) -> Row:
    stmt = max((s for s in hist if is_actual(s) and s.fiscal_year_end), key=period_newest_last, default=None)
    if stmt is None:
        return {}
    summary = quarter_summary(db, stmt, hist=hist)
    out: Row = {"last_earnings_date": min(s.disclosed_date for s in hist if is_actual(s)
                                          and s.fiscal_year_end == stmt.fiscal_year_end
                                          and s.type_of_period == stmt.type_of_period)}
    for col, growth in (("yoy_q", summary["yoy_single"]), ("yoy_cum", summary["yoy"])):
        for name, key in ITEMS.items():
            out[f"{name}_{col}"] = growth[key]["pct"] if growth else None
    if summary["yoy"] and summary["yoy"]["operating_profit"]["state"] != "na":
        out["op_turned_profit"] = summary["yoy"]["operating_profit"]["state"] == "turn_profit"
    progress = summary["progress"] or {}
    cur, prev = ((progress.get(k) or {}).get("operating_profit") for k in ("cur", "prev"))
    out["op_progress"] = cur
    if cur is not None and prev is not None:
        out["op_progress_diff"] = round(cur - prev, 1)
    return out


def forecast_growth(hist: list) -> Row:
    points = statement_points(hist)
    fy_end = max((p.fy_end for p in points if p.kind != ACTUAL), default=None)
    if fy_end is None:
        return {}
    year = [p for p in points if (p.fy_end.year, p.fy_end.month) == (fy_end.year, fy_end.month)]
    if any(p.kind == ACTUAL for p in year):
        return {}
    current = max(year, key=lambda p: (p.disclosed, p.order)).values
    last_year = find_statement(hist, shift_year(fy_end, -1), "FY", _tol())
    growth = growth_map(current, metrics(last_year) if last_year else None) or {}
    out: Row = {f"fc_{name}_growth": growth[ITEMS[name]]["pct"] for name in FORECAST_ITEMS if growth}
    shown = revision_rows(year, 1)
    if shown and shown[0]["kind"] == "forecast_initial":
        initial, op = shown[0]["values"]["operating_profit"], current["operating_profit"]
        if initial and op is not None:
            out["fc_op_revision"] = round((op - initial) / abs(initial) * 100, 1)
    return out


def _split_after(splits: Splits, record_date: date) -> float:
    f = 1.0
    for ex_date, factor in splits:
        if ex_date > record_date - timedelta(days=RECORD_DATE_LAG_DAYS):
            f *= factor
    return f


def _months_earlier(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(y, m + 1, min(d.day, 28)) if months else d


def annual_dividend(reports: list, splits: Splits) -> float | None:
    for s in sorted(reports, key=lambda s: (s.disclosed_date, s.disclosed_time or "", s.disclosure_no), reverse=True):
        raw = parse_raw(s)
        total = num(raw, "DivAnn")
        if total is not None:
            return total * _split_after(splits, s.fiscal_year_end)
        parts = [(num(raw, key), _months_earlier(s.fiscal_year_end, back)) for key, back in DIVIDEND_PARTS]
        if parts[-1][0] is not None:
            return sum(v * _split_after(splits, day) for v, day in parts if v is not None)
    return None


def dividend_streak(hist: list, splits: Splits) -> Row:
    end = _last_annual_end(hist)
    if end is None:
        return {}
    by_end: dict[date, list] = defaultdict(list)
    for s in hist:
        if is_actual(s) and ORDER.get(s.type_of_period or "") == 4 and s.fiscal_year_end:
            by_end[s.fiscal_year_end].append(s)

    def paid(back: int) -> float | None:
        want = shift_year(end, -back)
        near = [d for d in by_end if abs((d - want).days) <= _tol()]
        return annual_dividend(by_end[min(near, key=lambda d: abs((d - want).days))], splits) if near else None

    newer, older, years = paid(0), paid(1), 0
    if newer is None or older is None:
        return {}
    while older is not None and newer > older * (1 + SAME_DIVIDEND):
        years += 1
        newer, older = older, paid(years + 1)
    return {"div_up_years": years, "div_up_from_start": older is None}


def _recent_days(rows: list[tuple], market_days: list[date]) -> list[date]:
    window = market_days[-TURNOVER_DAYS:]
    return window[bisect_left(window, rows[0][0]):]


def price_metrics(rows: list[tuple], market_days: list[date], indicator: tuple | None) -> Row:
    last_date, *_, cap, _ = rows[-1]
    adj = [a if a is not None else c for _, c, a, *_ in rows]

    def ret(back: int) -> float | None:
        return round((adj[-1] / adj[-1 - back] - 1) * 100, 1) if len(adj) > back and adj[-1 - back] else None

    window = _recent_days(rows, market_days)
    traded = sum(t or 0 for d, _, _, t, *_ in rows if window and d >= window[0])
    out: Row = {"price_date": last_date, "ret_20d": ret(20), "ret_60d": ret(60),
                "market_cap": None if cap is None else round(cap / 100, 1),
                "turnover_20d": round(traded / len(window) / 1e8, 3) if window else None}
    if indicator is not None and indicator[0] == last_date:
        _, high, rs_rank = indicator
        out["rs_rank"] = rs_rank
        if high:
            out["from_high_52w"] = round((adj[-1] / high - 1) * 100, 1)
    return out


def _shares_now(shares: float, day: date, splits: Splits) -> float:
    for ex_date, factor in splits:
        if ex_date > day:
            shares /= factor
    return shares


def margin_metrics(balance: MarginBalance | None, rows: list[tuple], market_days: list[date], splits: Splits) -> Row:
    if balance is None:
        return {}
    window = _recent_days(rows, market_days)
    traded = sum(_shares_now(v or 0, d, splits) for d, *_, v in rows if window and d >= window[0])

    def days(shares: float | None) -> float | None:
        return None if shares is None or not traded else round(
            _shares_now(shares, balance.date, splits) / (traded / len(window)), 2)

    return {"margin_ratio": margin_ratio(balance.long_vol, balance.short_vol),
            "margin_long_days": days(balance.long_vol), "margin_short_days": days(balance.short_vol)}


def _pct(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(v * 100, digits)


def _peg(per: float | None, growth: float | None) -> float | None:
    return round(per / growth, 2) if per is not None and growth is not None and growth > 0 else None


def value_metrics(stmts: list, days: list[date], factors: list[float], close: float | None, row: Row) -> Row:
    v = valuation(stmts, days, factors, close)
    return {"per": None if v.per is None else round(v.per, 1), "pbr": None if v.pbr is None else round(v.pbr, 2),
            "dividend_yield": _pct(v.dividend_yield, 2), "roe": _pct(v.roe), "equity_ratio": _pct(v.equity_ratio),
            "payout_fc": _pct(v.dividend / v.eps) if v.dividend is not None and v.eps and v.eps > 0 else None,
            "peg_3y": _peg(v.per, row.get("eps_growth_avg_3y")), "peg_fc": _peg(v.per, row.get("fc_eps_growth"))}


def listed_codes(db: Session) -> list[str]:
    return list(db.scalars(text(f"SELECT code FROM stock_class_intervals WHERE {POPULATION} AND valid_to = :open ORDER BY code"),
                           {"open": OPEN.isoformat()}))


def _all_splits(db: Session, upto: date) -> tuple[dict[str, Splits], dict[str, Splits]]:
    price: dict[str, Splits] = defaultdict(list)
    shares: dict[str, Splits] = defaultdict(list)
    for code, d, f, ex_rt in db.execute(
            select(DailyPrice.code, DailyPrice.date, DailyPrice.adj_factor, DailyPrice.ex_rt)
            .where(DailyPrice.adj_factor != 1.0, DailyPrice.date <= upto)
            .order_by(DailyPrice.code, DailyPrice.date)):
        price[code].append((d, f))
        if ex_rt != RIGHTS_ISSUE:
            shares[code].append((d, f))
    return price, shares


def _prices(db: Session, codes: list[str], since: date, upto: date) -> dict[str, list[tuple]]:
    out: dict[str, list[tuple]] = defaultdict(list)
    for code, *rest in db.execute(
            select(DailyPrice.code, DailyPrice.date, DailyPrice.close, DailyPrice.adj_close, DailyPrice.turnover,
                   DailyPrice.market_cap, DailyPrice.volume)
            .where(DailyPrice.code.in_(codes), DailyPrice.date >= since, DailyPrice.date <= upto,
                   DailyPrice.close.isnot(None))
            .order_by(DailyPrice.code, DailyPrice.date)):
        out[code].append(tuple(rest))
    return out


def _indicators(db: Session, codes: list[str], since: date, upto: date) -> dict[str, tuple]:
    return {code: tuple(rest) for code, *rest in db.execute(
        select(Indicator.code, Indicator.date, Indicator.high_52w, Indicator.rs_rank)
        .where(Indicator.code.in_(codes), Indicator.date >= since, Indicator.date <= upto)
        .order_by(Indicator.code, Indicator.date))}


def _factors(days: list[date], splits: Splits) -> tuple[list[date], list[float]]:
    known = days
    for d, _ in splits:
        i = bisect_left(known, d)
        if i == len(known) or known[i] != d:
            known = list(known)
            insort(known, d)
    factors = [1.0] * len(known)
    for d, f in splits:
        factors[bisect_left(known, d)] = f
    return known, factors


def compute(db: Session, as_of: date) -> list[Row]:
    codes = listed_codes(db)
    days = list(db.scalars(select(Topix.date).where(Topix.date <= as_of).order_by(Topix.date)))
    splits, share_splits = _all_splits(db, as_of)
    margin_types, balances = margin_types_on(db, as_of), balances_on(db, as_of)
    since = as_of - timedelta(days=PRICE_LOOKBACK_DAYS)
    now = datetime.now(JST).replace(tzinfo=None, microsecond=0)
    recent = days[bisect_right(days, since):]
    out: list[Row] = []
    for i in range(0, len(codes), CODES_PER_CHUNK):
        chunk = codes[i:i + CODES_PER_CHUNK]
        prices = _prices(db, chunk, since, as_of)
        indicators = _indicators(db, chunk, since, as_of)
        history = prefetch_full_history(db, chunk, as_of, splits)
        for code in chunk:
            if code not in prices:
                continue
            row: Row = {"code": code, "computed_at": now, "margin_type": margin_types.get(code),
                        **price_metrics(prices[code], recent, indicators.get(code)),
                        **margin_metrics(balances.get(code), prices[code], recent, share_splits.get(code, []))}
            hist = history.get(code)
            if hist:
                row.update(annual_growth(hist))
                row.update(latest_quarter(db, hist))
                row.update(forecast_growth(hist))
                row.update(dividend_streak(hist, splits.get(code, [])))
                row.update(value_metrics(hist, *_factors(days, splits.get(code, [])), prices[code][-1][1], row))
            out.append(row)
        db.expunge_all()
    return out


def rebuild(db: Session, as_of: date) -> int:
    columns = [c.key for c in ScreenMetric.__table__.columns]
    rows = [{c: row.get(c) for c in columns} for row in compute(db, as_of)]

    def write() -> None:
        db.execute(delete(ScreenMetric))
        if rows:
            db.execute(insert(ScreenMetric), rows)

    run_sqlite_write(db, write)
    return len(rows)
