from __future__ import annotations

import calendar as month_calendar
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.market import margin
from app.market.intraday import read_day
from app.market.jquants_names import TOPIX_TR_CODE
from app.models import DailyPrice, IndexBar, MarginAlert, Statement, Stock, Topix
from app.paper_trade import calendar
from app.paper_trade.fill import Bar, hits_trigger
from app.paper_trade.schedule import JST

TRADABLE = "011"
DIVIDEND_KEYS = {"1Q": "Div1Q", "2Q": "Div2Q", "3Q": "Div3Q", "FY": "DivFY"}
SPLIT_KINDS = {"1": "split", "2": "consolidation"}


def _last_day(year: int, month: int) -> int:
    return month_calendar.monthrange(year, month)[1]


@dataclass(frozen=True)
class DayPrice:
    close: float | None
    volume: float | None
    adj_factor: float
    ex_rt: str | None

    @property
    def split_kind(self) -> str | None:
        return None if self.adj_factor == 1.0 else SPLIT_KINDS.get(self.ex_rt or "")


@dataclass(frozen=True)
class Listing:
    name: str
    product_category: str | None


@dataclass(frozen=True)
class GenbikiStops:
    listed_on: date
    by_code: Mapping[str, margin.GenbikiStop]


class Market:
    def __init__(self, engine: Engine, intraday_root: Path) -> None:
        self.engine = engine
        self.intraday_root = intraday_root

    def _all(self, query):
        with self.engine.connect() as conn:
            return conn.execute(query).all()

    def _one(self, query):
        with self.engine.connect() as conn:
            return conn.execute(query).first()

    def sessions(self) -> tuple[date, ...]:
        query = select(Topix.date).where(Topix.close.is_not(None)).order_by(Topix.date)
        return tuple(row[0] for row in self._all(query))

    def trading_days(self, until: date) -> tuple[date, ...]:
        return calendar.trading_days(self.sessions(), until)

    def has_prices(self, day: date) -> bool:
        return self._one(select(DailyPrice.code).where(DailyPrice.date == day).limit(1)) is not None

    def listing(self, code: str) -> Listing | None:
        row = self._one(select(Stock.name, Stock.product_category).where(Stock.code == code))
        return None if row is None else Listing(row[0] or code, row[1])

    def names(self, codes: Iterable[str]) -> dict[str, str]:
        return {code: name or code for code, name in self._all(select(Stock.code, Stock.name).where(Stock.code.in_(set(codes))))}

    def last_close(self, code: str, before: date | None = None) -> tuple[date, float] | None:
        query = select(DailyPrice.date, DailyPrice.close).where(DailyPrice.code == code, DailyPrice.close.is_not(None))
        if before is not None:
            query = query.where(DailyPrice.date < before)
        row = self._one(query.order_by(DailyPrice.date.desc()).limit(1))
        return None if row is None else (row[0], float(row[1]))

    def day(self, code: str, day: date) -> DayPrice | None:
        row = self._one(select(DailyPrice.close, DailyPrice.volume, DailyPrice.adj_factor, DailyPrice.ex_rt)
                        .where(DailyPrice.code == code, DailyPrice.date == day))
        if row is None:
            return None
        return DayPrice(row[0], row[1], float(row[2]) if row[2] is not None else 1.0, row[3])

    def prev_close(self, code: str, day: date) -> float:
        last = self.last_close(code, day)
        if last is None:
            return 0.0
        today = self.day(code, day)
        return last[1] * (today.adj_factor if today is not None else 1.0)

    def mark(self, code: str, before: date, settled: date) -> float:
        last = self.last_close(code, before)
        if last is None:
            return 0.0
        traded, close = last
        early, late = sorted((traded, settled))
        splits = self._all(select(DailyPrice.adj_factor).where(
            DailyPrice.code == code, DailyPrice.date > early, DailyPrice.date <= late,
            DailyPrice.ex_rt.in_(SPLIT_KINDS), DailyPrice.adj_factor.is_not(None)))
        factor = math.prod(float(f) for (f,) in splits)
        return close / factor if traded > settled else close * factor

    def margin_type(self, code: str, day: date) -> str | None:
        with Session(self.engine) as db:
            return margin.margin_types_on(db, day, code).get(code) or db.scalar(select(Stock.margin_type).where(Stock.code == code))

    def alert(self, code: str, day: date) -> MarginAlert | None:
        with Session(self.engine) as db:
            return margin.alerts_on(db, day).get(code)

    def has_alerts(self, day: date) -> bool:
        with Session(self.engine) as db:
            return margin.has_alerts_published_on(db, day)

    def lending_fees(self, app_date: date) -> dict[str, float] | None:
        with Session(self.engine) as db:
            return margin.lending_fees_for(db, app_date)

    def genbiki_stops(self, session: date) -> GenbikiStops | None:
        with Session(self.engine) as db:
            listed_on = margin.latest_lending_stops_date(db, session)
            return None if listed_on is None else GenbikiStops(listed_on, margin.genbiki_stops_for(db, session) or {})

    def fell_to_trigger(self, code: str, day: date) -> bool:
        row = self._one(select(DailyPrice.low).where(DailyPrice.code == code, DailyPrice.date == day))
        base = self.prev_close(code, day)
        return row is not None and row[0] is not None and base > 0 and hits_trigger(row[0], base)

    def bars(self, code: str, day: date) -> list[Bar]:
        frame = read_day(self.intraday_root, day, [code])
        return [
            Bar(ts.to_pydatetime().astimezone(JST), float(o), float(h), float(lo), float(c), int(v))
            for ts, o, h, lo, c, v in zip(frame["ts"], frame["open"], frame["high"], frame["low"], frame["close"], frame["volume"])
        ]

    def topix_close(self, day: date) -> float | None:
        row = self._one(select(Topix.close).where(Topix.date == day))
        return None if row is None or row[0] is None else float(row[0])

    def topix_tr_closes(self, since: date, until: date) -> dict[date, float]:
        query = select(IndexBar.date, IndexBar.close).where(
            IndexBar.code == TOPIX_TR_CODE, IndexBar.date.between(since, until), IndexBar.close.is_not(None))
        return {day: float(close) for day, close in self._all(query)}

    def record_dates(self, code: str, around: date) -> list[date]:
        query = (select(Statement.period_end).distinct()
                 .where(Statement.code == code, Statement.type_of_period.in_(DIVIDEND_KEYS), Statement.period_end.is_not(None)))
        out = set()
        for (period_end,) in self._all(query):
            month_end = period_end.day == _last_day(period_end.year, period_end.month)
            for year in (around.year, around.year + 1):
                last = _last_day(year, period_end.month)
                out.add(date(year, period_end.month, last if month_end else min(period_end.day, last)))
        return sorted(d for d in out if around < d <= around + timedelta(days=31))

    def dividend(self, code: str, period_end: date, through: date) -> float | None:
        query = (select(Statement.type_of_period, Statement.raw_json)
                 .where(Statement.code == code, Statement.period_end == period_end, Statement.disclosed_date <= through,
                        Statement.type_of_period.in_(DIVIDEND_KEYS), Statement.type_of_document.like("%FinancialStatements%"))
                 .order_by(Statement.disclosed_date, Statement.disclosed_time, Statement.disclosure_no))
        for type_of_period, raw in self._all(query):
            value = json.loads(raw or "{}").get(DIVIDEND_KEYS[type_of_period])
            if value not in (None, ""):
                return float(value)
        return None

    def latest_price_day(self) -> date | None:
        row = self._one(select(func.max(DailyPrice.date)))
        return None if row is None else row[0]
