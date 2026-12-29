from __future__ import annotations

import json
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market.jquants_names import TOPIX_TR_CODE
from app.models import IndexBar, Statement, Topix
from app.paper_trade.corporate import last_cum_date
from app.paper_trade.market import Market
from events import STUDY, Bars, Window, find_events, first_fillable, load_bars

HORIZONS = (20, 60)


@dataclass(frozen=True)
class Dividend:
    record_date: date
    last_cum: date
    per_share: float | None


@dataclass(frozen=True)
class Benchmark:
    sessions: Sequence[date]
    open: Mapping[date, float]
    close: Mapping[date, float]
    total_return: Mapping[date, float]


@dataclass(frozen=True)
class Exit:
    day: str
    price_day: str
    stock: float
    topix: float
    excess: float
    unconfirmed_dividends: list[str]


@dataclass(frozen=True)
class Outcome:
    code: str
    r: str
    known_example: bool
    entry_day: str | None
    entry_delay: int | None
    entry_open: float | None
    exits: Mapping[str, Exit | None]


def load_benchmark(db: Session) -> Benchmark:
    rows = db.execute(select(Topix.date, Topix.open, Topix.close).where(Topix.close.is_not(None)).order_by(Topix.date)).all()
    total = db.execute(select(IndexBar.date, IndexBar.close).where(IndexBar.code == TOPIX_TR_CODE, IndexBar.close.is_not(None))).all()
    return Benchmark([r.date for r in rows], {r.date: r.open for r in rows}, {r.date: r.close for r in rows}, dict(total))


def exit_at(bars: Bars, bench: Benchmark, entry: date, day: date, dividends: Sequence[Dividend]) -> Exit | None:
    if day not in bench.total_return or entry not in bench.total_return:
        return None
    start = bars.at(entry)
    held = range(start, len(bars.until(day).days))
    last = max(i for i in held if not np.isnan(bars.close[i]))

    def shares(on: date) -> float:
        return float(np.prod([1 / bars.factor[i] for i in held if i > start and bars.days[i] <= on]))

    due = [d for d in dividends if entry <= d.last_cum < day]
    cash = sum(d.per_share * shares(d.last_cum) for d in due if d.per_share is not None)
    stock = float((bars.close[last] * shares(bars.days[last]) + cash) / bars.open[start] - 1)
    topix = bench.close[entry] / bench.open[entry] * bench.total_return[day] / bench.total_return[entry] - 1
    return Exit(str(day), str(bars.days[last]), stock, topix, stock - topix,
                [str(d.record_date) for d in due if d.per_share is None])


def outcome(code: str, r: date, known: bool, bars: Bars, bench: Benchmark, dividends: Sequence[Dividend]) -> Outcome:
    after = bisect_left(bench.sessions, r) + 1
    entry = first_fillable(bars, bench.sessions, bench.sessions[after]) if after < len(bench.sessions) else None
    if entry is None:
        return Outcome(code, str(r), known, None, None, None, dict.fromkeys([*map(str, HORIZONS), "last"]))
    at = bisect_left(bench.sessions, entry)
    days = {str(n): bench.sessions[at + n - 1] if at + n <= len(bench.sessions) else None for n in HORIZONS}
    days["last"] = bench.sessions[-1]
    exits = {k: exit_at(bars, bench, entry, d, dividends) if d else None for k, d in days.items()}
    return Outcome(code, str(r), known, str(entry), at - after, float(bars.open[bars.at(entry)]), exits)


def load_dividends(db: Session, market: Market, code: str, since: date, sessions: Sequence[date]) -> list[Dividend]:
    last = sessions[-1]
    records: set[date] = set()
    around = since
    while around <= last:
        records |= set(market.record_dates(code, around))
        around += timedelta(days=28)
    days = market.trading_days(last + timedelta(days=60))
    reported = set(db.scalars(select(Statement.period_end).where(
        Statement.code == code, Statement.period_end.in_(records), Statement.disclosed_date <= last,
        Statement.type_of_document.like("%FinancialStatements%"))))
    out = []
    for record in sorted(d for d in records if d <= days[-1]):
        per_share = market.dividend(code, record, last)
        out.append(Dividend(record, last_cum_date(record, days), 0.0 if per_share is None and record in reported else per_share))
    return out


def print_outcomes(window: Window = STUDY) -> None:
    from app.db import SessionLocal, engine

    market = Market(engine, Path("intraday"))
    with SessionLocal() as db:
        bench = load_benchmark(db)
        for event in find_events(db, window):
            r = date.fromisoformat(event.r)
            bars = load_bars(db, event.code, r, bench.sessions[-1])
            dividends = load_dividends(db, market, event.code, r, bench.sessions)
            print(json.dumps(asdict(outcome(event.code, r, event.known_example, bars, bench, dividends)), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    print_outcomes()
