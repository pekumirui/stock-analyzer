from __future__ import annotations

import json
import re
import sys
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import EARNINGS_PARAMS as EP
from app.market.analytics import (MID_PERIODS, attach_restated, attach_standards, current_statement, disclosure_state,
                                  forecast_revision, forecast_values, is_actual, last_year_statement, metrics, progress_map,
                                  shift_year, single_from, single_last_year, statement_history)
from app.market.chart_fund import fund_steps
from app.market.margin import alerts_on, balances_on, newest_balance, short_reports_on
from app.market.revisions import HISTORY_DAYS, forecast_change
from app.market.trading_days import first_trading_day
from app.models import DailyPrice, EdinetTenderOffer, Statement, Stock, StockClassInterval, TdnetDisclosure, Topix
from app.point_in_time import readable_on
from app.xbrl.gross_profit import attach_gross_profit

COMMON_STOCK = "011"
AS_OF_CLOCK = time(19, 0)
LOCK_LOOKBACK_DAYS = 40
PRICE_DAYS = 366 * 3 + 40
YEAR_SESSIONS = 250
PER_YEARS = 3
PER_MIN_SESSIONS = 120
TENDER_DAYS = 365
KNOWN_EXAMPLES = frozenset({"63170", "49010", "49680", "53810", "287A0", "62980"})
_TENDER = re.compile(r"(?=.*公開買付)(?=.*当社(?:普通)?株)(?!.*自己株)|MBOの実施")
_TENDER_OVER = re.compile(r"結果|不成立|撤回|終了")


@dataclass(frozen=True)
class Window:
    since: date
    until: date


STUDY = Window(date(2026, 7, 1), date(2026, 11, 30))


@dataclass(frozen=True)
class Limits:
    forecast_raise_pct: float = 10.0
    quarter_growth: float = 1.5
    quarter_increase_yen: float = 100_000_000
    progress_pct: Mapping[str, float] = field(default_factory=lambda: {"1Q": 35.0, "2Q": 65.0, "3Q": 90.0})
    reaction: float = 0.03
    turnover_ratio: float = 2.0
    turnover_mean_yen: float = 100_000_000
    short_total: float = 0.03


LIMITS = Limits()


@dataclass(frozen=True)
class Bars:
    days: list[date]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    turnover: np.ndarray
    factor: np.ndarray
    upper: np.ndarray
    cap: np.ndarray

    def until(self, day: date) -> Bars:
        n = bisect_right(self.days, day)
        return Bars(self.days[:n], *(getattr(self, f)[:n] for f in
                                     ("open", "high", "low", "close", "turnover", "factor", "upper", "cap")))

    def at(self, day: date) -> int | None:
        i = bisect_left(self.days, day)
        return i if i < len(self.days) and self.days[i] == day else None

    def fillable(self, day: date) -> bool:
        i = self.at(day)
        if i is None or np.isnan(self.close[i]) or np.isnan(self.open[i]):
            return False
        return not (self.upper[i] == 1 and self.open[i] == self.high[i] == self.low[i] == self.close[i])

    def scale(self) -> np.ndarray:
        later = np.append(self.factor[1:], 1.0)
        return np.cumprod(later[::-1])[::-1]


@dataclass(frozen=True)
class Disclosure:
    no: str
    at: str
    document: str
    period: str | None
    title: str | None


@dataclass(frozen=True)
class Hit:
    rule: str
    disclosure_no: str
    values: Mapping[str, float | str | None]


@dataclass(frozen=True)
class Event:
    code: str
    name: str
    sector33: str | None
    market: str | None
    market_cap_million_yen: float | None
    d0: str
    r: str
    as_of: str
    disclosures: list[Disclosure]
    hits: list[Hit]
    reaction: float
    stock_change: float
    turnover_ratio: float
    turnover_mean_yen: float
    high_52w_ratio: float
    close_vs_ma25: float
    close_vs_ma75: float
    close_vs_ma200: float | None
    run_up_1y: float | None
    forward_per: float | None
    per_position: float | None
    margin: Mapping[str, float | str | None] | None
    short_total: float
    known_example: bool


def load_sessions(db: Session) -> tuple[list[date], dict[date, float]]:
    rows = db.execute(select(Topix.date, Topix.close).where(Topix.close.is_not(None)).order_by(Topix.date)).all()
    return [d for d, _ in rows], dict(rows)


def load_bars(db: Session, code: str, since: date, until: date) -> Bars:
    p = DailyPrice
    rows = db.execute(select(p.date, p.open, p.high, p.low, p.close, p.turnover, p.adj_factor, p.upper_limit, p.market_cap)
                      .where(p.code == code, p.date >= since, p.date <= until).order_by(p.date)).all()
    days, *columns = zip(*rows) if rows else [()] * 9
    values = [np.array(c, dtype=float) for c in columns]
    values[5] = np.where(np.isnan(values[5]), 1.0, values[5])
    return Bars(list(days), *values)


def first_fillable(bars: Bars, sessions: Sequence[date], since: date) -> date | None:
    return next((d for d in sessions[bisect_left(sessions, since):] if bars.fillable(d)), None)


def _classes(db: Session, window: Window) -> dict[str, list]:
    t = StockClassInterval
    out: dict[str, list] = {}
    for row in db.execute(select(t.code, t.valid_from, t.valid_to, t.sector33, t.market, t.product_category)
                          .where(t.valid_from <= window.until, t.valid_to > window.since)):
        out.setdefault(row.code, []).append(row)
    return out


def under_tender_offer(db: Session, code: str, as_of: datetime) -> bool:
    since = as_of - timedelta(days=TENDER_DAYS)
    o = EdinetTenderOffer
    filed = db.execute(select(o.result_date).where(o.target_code == code, o.is_issuer.is_(False),
                                                   o.announced_date > since.date(), o.announced_date <= as_of.date())).all()
    if any(ended is None or ended > as_of.date() for (ended,) in filed):
        return True
    t = TdnetDisclosure
    titles = db.scalars(select(t.title).where(t.code == code, t.disclosed_at > since, t.disclosed_at <= as_of, t.title.is_not(None))
                        .order_by(t.disclosed_at, t.disclosure_no))
    plain = [re.sub(r"\s+", "", unicodedata.normalize("NFKC", title)) for title in titles]
    offers = [title for title in plain if _TENDER.search(title)]
    return bool(offers) and not _TENDER_OVER.search(offers[-1])


def _raise_hit(hist: list[Statement], s: Statement, limits: Limits) -> Hit | None:
    if is_actual(s):
        move = forecast_revision(hist, s)
        pct, new = (move["pct"] if move else None), s.fy_operating_profit
    else:
        change = forecast_change(hist, s)
        full_year = change is not None and change.scope == "fy"
        pct, new = (change.op_pct, change.values["operating_profit"]) if full_year else (None, None)
    if pct is None or pct < limits.forecast_raise_pct:
        return None
    return Hit("forecast_raised", s.disclosure_no, {"fiscal_year_end": str(s.fiscal_year_end), "raise_pct": pct,
                                                    "new_operating_profit_forecast": new})


def _quarter_hit(hist: list[Statement], s: Statement, limits: Limits) -> Hit | None:
    if not is_actual(s) or s.type_of_period not in MID_PERIODS or disclosure_state(hist, s) != "first":
        return None
    tol = EP["fy_match_tol_days"]
    now = current_statement(hist, s)
    single = single_from(hist, now, tol)
    before = single_last_year(hist, now, last_year_statement(hist, now, tol), tol)
    progress = (progress_map(metrics(now), forecast_values(now, "fy_")) or {}).get("operating_profit")
    cur, prev = ((x or {}).get("operating_profit") for x in (single, before))
    if None in (cur, prev, progress) or prev <= 0:
        return None
    if cur < prev * limits.quarter_growth or cur - prev < limits.quarter_increase_yen:
        return None
    if progress < limits.progress_pct[s.type_of_period]:
        return None
    return Hit("quarter_ahead", s.disclosure_no, {"period": s.type_of_period, "quarter_operating_profit": cur,
                                                  "year_ago_operating_profit": prev, "progress_pct": progress})


def number_hits(db: Session, hist: list[Statement], nos: set[str], as_of: datetime, limits: Limits) -> list[Hit]:
    mine = [s for s in hist if s.disclosure_no in nos]
    if any(is_actual(s) and s.type_of_period in MID_PERIODS for s in mine):
        attach_gross_profit(db, hist, as_of=as_of)
        attach_standards(db, hist, as_of=as_of)
        attach_restated(db, hist, as_of.date(), as_of=as_of)
    return [hit for s in mine for rule in (_raise_hit, _quarter_hit) if (hit := rule(hist, s, limits))]


def forward_per(hist: list[Statement], bars: Bars) -> tuple[float | None, float | None]:
    close = bars.close * bars.scale()
    steps = fund_steps(hist, bars.days, list(bars.factor))
    if not steps["t"] or not steps["eps"][-1] or steps["eps"][-1] <= 0:
        return None, None
    now = float(close[-1] / steps["eps"][-1])
    since = shift_year(bars.days[-1], -PER_YEARS)
    past = []
    for day, price in zip(bars.days[:-1], close[:-1]):
        i = bisect_right(steps["t"], day.isoformat()) - 1
        eps = steps["eps"][i] if i >= 0 else None
        if day >= since and eps and eps > 0 and not np.isnan(price):
            past.append(price / eps)
    if len(past) < PER_MIN_SESSIONS:
        return now, None
    return now, float(np.mean(np.array(past) < now))


@dataclass(frozen=True)
class PriceFacts:
    d0: date
    stock_change: float
    reaction: float
    turnover_mean: float
    turnover_ratio: float
    above_ma25: float | None
    above_ma75: float | None
    above_ma200: float | None
    high_ratio: float
    run_up: float | None


def _over_mean(close: np.ndarray, n: int) -> float | None:
    return float(close[-1] / close[-n:].mean() - 1) if len(close) >= n else None


def price_facts(bars: Bars, first: date, sessions: Sequence[date], topix: Mapping[date, float]) -> PriceFacts | None:
    r = bars.days[-1]
    scale = bars.scale()
    traded = ~np.isnan(bars.close)
    days = [d for d, ok in zip(bars.days, traded) if ok]
    close, high = (bars.close * scale)[traded], (bars.high * scale)[traded]
    d0 = sessions[bisect_left(sessions, first) - 1]
    base = bisect_right(days, d0) - 1
    if base < 0:
        return None
    k = bisect_left(sessions, r)
    turnover = dict(zip(bars.days, np.nan_to_num(bars.turnover)))
    mean = float(np.mean([turnover.get(d, 0.0) for d in sessions[k - 20:k]]))
    change = float(close[-1] / close[base] - 1)
    before = close[max(0, base - YEAR_SESSIONS):base]
    return PriceFacts(
        d0=d0, stock_change=change, reaction=change - (topix[r] / topix[d0] - 1), turnover_mean=mean,
        turnover_ratio=turnover[r] / mean if mean else 0.0,
        above_ma25=_over_mean(close, 25), above_ma75=_over_mean(close, 75), above_ma200=_over_mean(close, 200),
        high_ratio=float(close[-1] / high[-YEAR_SESSIONS:].max()),
        run_up=float(close[base] / before.min()) if len(before) else None)


def _price_rules(limits: Limits) -> tuple:
    return (
        ("対 TOPIX の反応", lambda f: f.reaction >= limits.reaction),
        ("売買代金の倍率", lambda f: f.turnover_ratio >= limits.turnover_ratio),
        ("25・75 日線の上", lambda f: (f.above_ma25 or 0) > 0 and (f.above_ma75 or 0) > 0),
        ("売買代金の平均", lambda f: f.turnover_mean >= limits.turnover_mean_yen),
    )


def _margin(db: Session, code: str, day: date) -> dict | None:
    b = newest_balance(balances_on(db, day, code).get(code), alerts_on(db, day).get(code))
    return None if b is None else {"app_date": str(b.app_date), "long_shares": b.long_vol, "short_shares": b.short_vol,
                                   "ratio": b.ratio}


@dataclass(frozen=True)
class Group:
    code: str
    r: date
    first: date
    nos: frozenset[str]


def _groups(code: str, rows: list, bars: Bars, sessions: Sequence[date], window: Window) -> Iterator[Group]:
    found: dict[date, list[tuple[date, str]]] = {}
    for no, day, clock in rows:
        first = first_trading_day(readable_on(day, clock), sessions)
        r = first_fillable(bars, sessions, first) if first else None
        if r is not None and window.since <= r <= window.until:
            found.setdefault(r, []).append((first, no))
    for r, items in sorted(found.items()):
        yield Group(code, r, min(first for first, _ in items), frozenset(no for _, no in items))


def _disclosures(db: Session, hist: list[Statement], nos: frozenset[str]) -> list[Disclosure]:
    t = TdnetDisclosure
    titles = dict(db.execute(select(t.disclosure_no, t.title).where(t.disclosure_no.in_(nos))).all())
    return [Disclosure(s.disclosure_no, readable_on(s.disclosed_date, s.disclosed_time).isoformat(), s.type_of_document,
                       s.type_of_period, titles.get(s.disclosure_no))
            for s in hist if s.disclosure_no in nos]


def find_events(db: Session, window: Window = STUDY, limits: Limits = LIMITS, funnel: Counter | None = None) -> Iterator[Event]:
    funnel = Counter() if funnel is None else funnel
    sessions, topix = load_sessions(db)
    classes = _classes(db, window)
    names = dict(db.execute(select(Stock.code, Stock.name)).all())
    rows: dict[str, list] = {}
    for code, *row in db.execute(
            select(Statement.code, Statement.disclosure_no, Statement.disclosed_date, Statement.disclosed_time)
            .where(Statement.disclosed_date >= window.since - timedelta(days=LOCK_LOOKBACK_DAYS),
                   Statement.disclosed_date <= window.until).order_by(Statement.code)):
        rows.setdefault(code, []).append(row)
    for code, mine in rows.items():
        all_bars = load_bars(db, code, window.since - timedelta(days=PRICE_DAYS), window.until)
        for g in _groups(code, mine, all_bars, sessions, window):
            funnel["短信と予想修正（銘柄 × 反応日）"] += 1
            listed = next((c for c in classes.get(code, ()) if c.valid_from <= g.r < c.valid_to), None)
            if listed is None or listed.product_category != COMMON_STOCK:
                continue
            funnel["内国普通株"] += 1
            as_of = datetime.combine(g.r, AS_OF_CLOCK)
            db.expunge_all()
            hist = statement_history(db, code, g.r, HISTORY_DAYS, with_raw_json=True, as_of=as_of)
            hits = number_hits(db, hist, set(g.nos), as_of, limits)
            if not hits:
                continue
            funnel["業績の条件"] += 1
            bars = all_bars.until(g.r)
            facts = price_facts(bars, g.first, sessions, topix)
            if facts is None:
                continue
            passed = True
            for label, rule in _price_rules(limits):
                passed = passed and rule(facts)
                funnel[label] += passed
            if not passed:
                continue
            shorts = sum(p.ratio for p in short_reports_on(db, code, g.r))
            if shorts >= limits.short_total:
                continue
            funnel["空売りの報告が少ない"] += 1
            if under_tender_offer(db, code, as_of):
                continue
            funnel["公開買付けの対象でない"] += 1
            per, position = forward_per(hist, bars)
            cap = bars.cap[-1]
            yield Event(
                code=code, name=names.get(code) or code, sector33=listed.sector33, market=listed.market,
                market_cap_million_yen=None if np.isnan(cap) else float(cap), d0=str(facts.d0), r=str(g.r),
                as_of=as_of.isoformat(timespec="minutes"), disclosures=_disclosures(db, hist, g.nos), hits=hits,
                reaction=facts.reaction, stock_change=facts.stock_change, turnover_ratio=facts.turnover_ratio,
                turnover_mean_yen=facts.turnover_mean, high_52w_ratio=facts.high_ratio, close_vs_ma25=facts.above_ma25,
                close_vs_ma75=facts.above_ma75, close_vs_ma200=facts.above_ma200, run_up_1y=facts.run_up, forward_per=per,
                per_position=position, margin=_margin(db, code, g.r), short_total=shorts,
                known_example=code in KNOWN_EXAMPLES)


def print_events(window: Window) -> None:
    from app.db import SessionLocal

    funnel: Counter = Counter()
    hits: Counter = Counter()
    with SessionLocal() as db:
        for event in find_events(db, window, funnel=funnel):
            hits.update({h.rule for h in event.hits})
            print(json.dumps(asdict(event), ensure_ascii=False), flush=True)
    for label, n in (*funnel.items(), *hits.items()):
        print(f"{label}\t{n}", file=sys.stderr)


if __name__ == "__main__":
    print_events(STUDY)
