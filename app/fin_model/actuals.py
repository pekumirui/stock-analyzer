from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from ..xbrl.segments import segment_table
from .segments import segment_periods
from ..config import EARNINGS_PARAMS as EP
from ..market.analytics import (
    ORDER,
    accounting_standard,
    attach_restated,
    attach_standards,
    current_statement,
    disclosure_order,
    forecast_bounds,
    forecast_values,
    is_actual,
    is_consolidated,
    is_quarter_flash_revision,
    next_year_forecast,
    previous_statement,
    quarters_up_to,
    report_order,
    single_from,
    single_span,
    standard_switched,
    statement_history,
)
from ..market.forecast_range import CURRENT_KEYS, NEXT_KEYS
from ..market.forecasts import outstanding_shares
from ..market.reported import latest_reported
from ..market.withdrawals import withdrawn_items
from ..models import DailyPrice, Stock
from ..point_in_time import JST, last_whole_day
from ..xbrl.gross_profit import attach_gross_profit
from ..xbrl.three_statements import Filing, financial_table, load_both

M = 1_000_000
QUARTER_ID = re.compile(r"^(\d{4})-([1-4])Q$")
HISTORY_QUARTERS = 20
SINGLE_QUARTER_DAYS = (75, 105)
RIGHTS_ISSUE = "3"
CONSOLIDATED = "consolidated"
NON_CONSOLIDATED = "non_consolidated"

ANCHOR_OF_STATEMENT_COLUMN = {"net_sales": "net_sales", "gross_profit": "gross_profit",
                              "operating_profit": "operating_income", "profit": "net_income", "eps": "eps"}
ANCHORS = ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
GUIDANCE_ITEMS = ("net_sales", "operating_profit", "profit", "eps")
STANDARDS_WHERE_SGA_IS_GROSS_MINUS_OPERATING = frozenset({"JPGAAP"})
CASH_KEYS = ("cash",)
DEBT_KEYS = ("short_debt", "lease_current", "long_debt", "lease_noncurrent")


def quarter_id(fiscal_year_end: date, n: int) -> str:
    return f"{fiscal_year_end.year}-{n}Q"


def parse_quarter_id(qid: str) -> tuple[int, int]:
    m = QUARTER_ID.match(qid or "")
    if m is None:
        raise ValueError(f"四半期 ID {qid!r} は YYYY-nQ で書く")
    return int(m.group(1)), int(m.group(2))


def fy_id(year: int) -> str:
    return f"FY{year % 100:02d}"


def _consolidated(consolidation: str | None) -> bool:
    if consolidation in (None, CONSOLIDATED):
        return True
    if consolidation == NON_CONSOLIDATED:
        return False
    raise ValueError(f"consolidation は {CONSOLIDATED} か {NON_CONSOLIDATED}")


def _m(value: float | None) -> float | None:
    return None if value is None else value / M


def _history(db: Session, code5: str, as_of: datetime | None) -> list:
    upto = as_of.date() if as_of is not None else datetime.now(JST).date()
    hist = statement_history(db, code5, upto, 366 * (HISTORY_QUARTERS // 4 + 2), with_raw_json=True, as_of=as_of)
    attach_gross_profit(db, hist, as_of=as_of)
    attach_standards(db, hist, as_of=as_of)
    attach_restated(db, hist, upto, as_of=as_of)
    return hist


def _basis_history(hist: list, consolidated: bool) -> list:
    if consolidated:
        return hist
    return [s for s in hist if not is_actual(s) or not is_consolidated(s)]


def _latest_actual(hist: list):
    actual = [s for s in hist if is_actual(s) and ORDER.get(s.type_of_period or "") and s.fiscal_year_end]
    return max(actual, key=report_order, default=None)


def _reported_sga(db: Session, code5: str, consolidated: bool, as_of: datetime | None,
                  filings: dict[bool, list[Filing]] | None) -> dict[tuple[str, str, bool], float]:
    table = financial_table(db, code5, statement="PL", periods=HISTORY_QUARTERS,
                            consolidated=None if consolidated else False, as_of=as_of, filings=filings)
    values: dict[tuple[str, str, bool], float] = {}
    for part in [table, *table["earlier"]]:
        row = next((r for r in part["rows"] if r["key"] == "sga"), None)
        if not row:
            continue
        periods = part["periods"]
        for i, (period, cell) in enumerate(zip(periods, row["cells"])):
            if cell and cell.get("quarter") is not None and not period["mixed_quarter"]:
                if period["period_type"] != "Q1" and i > 0 and periods[i - 1]["consolidated"] != period["consolidated"]:
                    continue
                key = (period["period_end"], period["period_type"], period["consolidated"])
                values[key] = cell["quarter"] / M
    return values


def _single_quarter(hist: list, s, tol: int, reported_sga: dict[tuple[str, str, bool], float]) -> dict[str, float | None] | None:
    single = single_from(hist, s, tol)
    if single is None:
        return None
    span = single_span(hist, s, tol)
    if span is None or not SINGLE_QUARTER_DAYS[0] <= (span[1] - span[0]).days <= SINGLE_QUARTER_DAYS[1]:
        return {**dict.fromkeys(ANCHORS), "consolidated": is_consolidated(s)}
    out = {anchor: single.get(k) if k == "eps" else _m(single.get(k)) for k, anchor in ANCHOR_OF_STATEMENT_COLUMN.items()}
    gp, op = out["gross_profit"], out["operating_income"]
    n = ORDER[s.type_of_period]
    key = (s.period_end.isoformat(), "FY" if n == 4 else f"Q{n}", is_consolidated(s))
    out["sga"] = reported_sga.get(key)
    prev = previous_statement(hist, s, tol) if n > 1 else None
    if prev is not None and (standard_switched(prev, s) or is_consolidated(prev) != is_consolidated(s)):
        out["sga"] = None
    elif out["sga"] is None and accounting_standard(s) in STANDARDS_WHERE_SGA_IS_GROSS_MINUS_OPERATING:
        out["sga"] = gp - op if gp is not None and op is not None else None
    return {**{anchor: out[anchor] for anchor in ANCHORS}, "consolidated": is_consolidated(s)}


def _quarters(hist: list, stmt, tol: int, reported_sga: dict) -> dict[str, dict[str, float | None]]:
    out: dict[str, dict[str, float | None]] = {}
    for period, s in reversed(quarters_up_to(hist, stmt, HISTORY_QUARTERS, tol)):
        if ORDER.get(period) is None:
            continue
        values = _single_quarter(hist, s, tol, reported_sga)
        if values is not None:
            out[quarter_id(s.fiscal_year_end, ORDER[period])] = values
    return dict(sorted(out.items(), key=lambda kv: parse_quarter_id(kv[0])))


def _guidance_values(s, prefix_keys: dict[str, str], values: dict[str, float | None],
                     withdrawn: frozenset[str]) -> dict[str, Any] | None:
    kept = {k: values.get(k) for k in GUIDANCE_ITEMS if k not in withdrawn}
    if all(v is None for v in kept.values()):
        return None
    bounds = forecast_bounds(s, {k: prefix_keys[k] for k in kept})
    out: dict[str, Any] = {ANCHOR_OF_STATEMENT_COLUMN[k]: kept.get(k) if k == "eps" else _m(kept.get(k))
                           for k in GUIDANCE_ITEMS}
    out["ranges"] = {ANCHOR_OF_STATEMENT_COLUMN[k]: [v if k == "eps" else v / M for v in pair]
                     for k, pair in bounds.items()}
    return out


def _guidance(hist: list, stmt) -> dict[str, Any] | None:
    if ORDER.get(stmt.type_of_period or "") == 4:
        target, _, values = next_year_forecast(stmt)
        reported = (stmt, NEXT_KEYS, values)
    else:
        target = stmt.fiscal_year_end
        reported = (stmt, CURRENT_KEYS, forecast_values(stmt, "fy_"))
    if target is None:
        return None
    later = [s for s in hist
             if s.fiscal_year_end == target and not is_actual(s) and not is_quarter_flash_revision(s)
             and disclosure_order(s) > disclosure_order(stmt)]
    revisions = [(s, CURRENT_KEYS, forecast_values(s, "fy_")) for s in sorted(later, key=disclosure_order, reverse=True)]
    withdrawn: frozenset[str] = frozenset()
    for s, keys, values in [*revisions, reported]:
        found = _guidance_values(s, keys, values, withdrawn)
        if found is not None:
            return {"fy": fy_id(target.year), **found}
        withdrawn |= withdrawn_items(s)
    return None


def post_save_quarters(quarters: dict[str, dict[str, Any]], actual_through: str | None) -> list[str]:
    if not actual_through:
        return []
    try:
        through = parse_quarter_id(actual_through)
    except ValueError:
        return []
    return [q for q, values in quarters.items()
            if parse_quarter_id(q) > through and any(values.get(k) is not None for k in ANCHORS)]


def build_actuals(db: Session, code5: str, *, consolidation: str | None = CONSOLIDATED,
                  as_of: datetime | None = None, actual_through: str | None = None,
                  hist: list | None = None, filings: dict[bool, list[Filing]] | None = None) -> dict[str, Any]:
    tol = EP["fy_match_tol_days"]
    hist = _basis_history(_history(db, code5, as_of) if hist is None else hist, _consolidated(consolidation))
    stmt = _latest_actual(hist)
    if stmt is None:
        return {"quarters": {}, "guidance": None, "postSaveQuarters": []}
    stmt = current_statement(hist, stmt)
    sga = _reported_sga(db, code5, _consolidated(consolidation), as_of, filings)
    quarters = _quarters(hist, stmt, tol, sga)
    return {"quarters": quarters, "guidance": _guidance(hist, stmt),
            "postSaveQuarters": post_save_quarters(quarters, actual_through)}


def _close_on_or_before(db: Session, code5: str, day: date | None) -> tuple[float | None, date | None]:
    q = db.query(DailyPrice.close, DailyPrice.date).filter(DailyPrice.code == code5, DailyPrice.close.isnot(None))
    if day is not None:
        q = q.filter(DailyPrice.date <= day)
    row = q.order_by(DailyPrice.date.desc()).first()
    return (row[0], row[1]) if row else (None, None)


def _split_multiplier(db: Session, code5: str, after: date, upto: date) -> float:
    rows = (db.query(DailyPrice.adj_factor, DailyPrice.ex_rt)
            .filter(DailyPrice.code == code5, DailyPrice.date > after, DailyPrice.date <= upto,
                    DailyPrice.adj_factor.isnot(None), DailyPrice.adj_factor != 1.0).all())
    factor = 1.0
    for adj, ex_rt in rows:
        if ex_rt != RIGHTS_ISSUE and adj > 0:
            factor *= adj
    return factor


def net_shares(db: Session, code5: str, hist: list, upto: date | None) -> float | None:
    found = latest_reported(hist, outstanding_shares)
    if found.value is None or found.disclosed_date is None:
        return None
    if upto is None or upto <= found.disclosed_date:
        return found.value
    return found.value / _split_multiplier(db, code5, found.disclosed_date, upto)


def balance_sheet(db: Session, code5: str, *, consolidation: str | None = CONSOLIDATED,
                  as_of: datetime | None = None, filings: dict[bool, list[Filing]] | None = None) -> dict[str, Any]:
    if db.get(Stock, code5) is None:
        return {"latestBsDate": None, "period": None, "rows": {}}
    consolidated = _consolidated(consolidation)
    table = financial_table(db, code5, statement="BS", periods=1, consolidated=consolidated, as_of=as_of,
                            filings=filings)
    if not table["periods"] or table["unit"] != "JPY" or table["periods"][-1]["consolidated"] != consolidated:
        return {"latestBsDate": None, "period": None, "rows": {}}
    period = table["periods"][-1]
    rows = {}
    for row in table["rows"]:
        cell = row["cells"][-1] if row["cells"] else None
        value = cell.get("value") if cell else None
        if value is not None:
            rows[row["key"]] = {"label": row["label"], "value": value / M, "source": cell.get("source")}
    return {"latestBsDate": period["period_end"], "period": period, "rows": rows}


def _sum_of(rows: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    found = [rows[k]["value"] for k in keys if k in rows]
    return sum(found) if found else None


def build_market(db: Session, code5: str, *, consolidation: str | None = CONSOLIDATED, as_of: datetime | None = None,
                 as_of_date: date | None = None, hist: list | None = None,
                 bs: dict[str, Any] | None = None) -> dict[str, Any]:
    price_day = last_whole_day(as_of) if as_of is not None else None
    price, priced_on = _close_on_or_before(db, code5, price_day)
    as_of_price = _close_on_or_before(db, code5, as_of_date)[0] if as_of_date is not None else None
    hist = _basis_history(_history(db, code5, as_of) if hist is None else hist, _consolidated(consolidation))
    shares = net_shares(db, code5, hist, priced_on)
    bs = balance_sheet(db, code5, consolidation=consolidation, as_of=as_of) if bs is None else bs
    cash = _sum_of(bs["rows"], CASH_KEYS)
    debt = _sum_of(bs["rows"], DEBT_KEYS)
    if debt is None and cash is not None:
        debt = 0.0
    return {
        "price": price,
        "asOfPrice": as_of_price,
        "netShares": shares,
        "marketCapM": price * shares / M if price is not None and shares else None,
        "cashM": cash,
        "debtM": debt,
        "netCashM": cash - (debt or 0.0) if cash is not None else None,
        "latestBsDate": bs["latestBsDate"],
    }


def _doc_meta(doc: object) -> tuple[str | None, date | None, str | None]:
    meta = doc.get("meta") if isinstance(doc, dict) else None
    horizon = doc.get("horizon") if isinstance(doc, dict) else None
    consolidation = meta.get("consolidation") if isinstance(meta, dict) else None
    if consolidation not in (CONSOLIDATED, NON_CONSOLIDATED):
        consolidation = CONSOLIDATED
    raw_day = meta.get("asOfDate") if isinstance(meta, dict) else None
    try:
        as_of_date = date.fromisoformat(raw_day) if isinstance(raw_day, str) else None
    except ValueError:
        as_of_date = None
    through = horizon.get("actualThrough") if isinstance(horizon, dict) else None
    return consolidation, as_of_date, through if isinstance(through, str) else None


def model_context(db: Session, code5: str, *, doc: object = None, consolidation: str | None = None,
                  as_of: datetime | None = None, as_of_date: date | None = None,
                  actual_through: str | None = None, include_meta: bool = False) -> dict[str, Any]:
    doc_consolidation, doc_day, doc_through = _doc_meta(doc)
    consolidation = consolidation or doc_consolidation
    hist = _history(db, code5, as_of)
    filings = load_both(db, code5, as_of=as_of)
    bs = balance_sheet(db, code5, consolidation=consolidation, as_of=as_of, filings=filings)
    out = {
        "market": build_market(db, code5, consolidation=consolidation, as_of=as_of,
                               as_of_date=as_of_date or doc_day, hist=hist, bs=bs),
        "actuals": build_actuals(db, code5, consolidation=consolidation, as_of=as_of,
                                 actual_through=actual_through or doc_through, hist=hist, filings=filings),
    }
    quarters = out["actuals"]["quarters"]
    if quarters:
        basis = _consolidated(consolidation)
        if include_meta:
            stmt = _latest_actual(_basis_history(hist, basis))
            stock = db.get(Stock, code5)
            out["meta"] = {"code": code5, "companyName": (stock and stock.name) or code5,
                           "fiscalYearEndMonth": stmt.fiscal_year_end.month, "consolidation": consolidation,
                           "asOfDate": (as_of or datetime.now(JST)).date().isoformat()}
        ids = {s.period_end.isoformat(): quarter_id(s.fiscal_year_end, ORDER[s.type_of_period])
               for s in hist if is_actual(s) and s.period_end and s.fiscal_year_end
               and ORDER.get(s.type_of_period) and is_consolidated(s) == basis}
        table = segment_table(db, code5, "quarterly", HISTORY_QUARTERS + 1, as_of, model_basis=basis)
        periods = segment_periods(table, ids, quarters)
        if periods:
            out["actuals"]["segments"] = periods
    return out
