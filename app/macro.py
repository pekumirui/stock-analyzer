from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from functools import cache
from itertools import groupby
from operator import itemgetter
from typing import Any, NamedTuple

from sqlalchemy import func, select

from . import boj, fred, jmtba
from .models import BojObservation, BojSeries, FredObservation, FredSeries, JmtbaValue


@dataclass(frozen=True)
class Breakdown:
    title: str
    series: tuple[str, ...]


@dataclass(frozen=True)
class View:
    short: str
    unit: str
    digits: int
    change: str
    listed: bool
    scale: float = 1.0
    parts: tuple[str, ...] = ()
    breakdowns: tuple[Breakdown, ...] = ()
    stages: tuple[str, ...] = ()


@dataclass(frozen=True)
class Series:
    id: str
    label: str
    group: str
    source: str
    parent: str | None
    title: str
    units: str | None
    frequency: str | None
    seasonal_adjustment: str | None
    view: View


class Version(NamedTuple):
    value: float | None
    readable_from: datetime
    release: str
    published: date
    mom: float | None = None
    yoy: float | None = None


class Period(NamedTuple):
    date: date
    versions: tuple[Version, ...]

    @property
    def first(self) -> Version:
        return self.versions[0]

    @property
    def latest(self) -> Version:
        return self.versions[-1]


def catalog(db: Any) -> list[Series]:
    meta = {r.series_id: r for r in db.execute(select(
        FredSeries.series_id, FredSeries.title, FredSeries.units, FredSeries.frequency, FredSeries.seasonal_adjustment,
    ))}
    boj_meta = {r.series_id: r for r in db.execute(select(
        BojSeries.series_id, BojSeries.db_name, BojSeries.title, BojSeries.units, BojSeries.frequency,
    ))}
    out = []
    for e in fred.load_registry():
        m = meta.get(e["id"])
        view = View(e["short"], e["unit"], e["digits"], e["change"], True, e.get("scale", 1.0))
        out.append(Series(e["id"], e["label"], e["group"], "fred", None, m.title if m else e["id"],
                          m.units if m else None, m.frequency if m else None, m.seasonal_adjustment if m else None, view))
    for e in boj.load_registry():
        m = boj_meta.get(e["id"])
        stages = tuple(boj.STAGES[s] for s in boj.STAGE_ORDER if s in e.get("stages", {}))
        view = View(
            e.get("short", e["label"]), e["unit"], e["digits"], e["change"], e.get("list", True),
            e.get("scale", 1.0), tuple(e.get("parts", ())),
            tuple(Breakdown(b["title"], tuple(b["series"])) for b in e.get("breakdowns", ())),
            stages,
        )
        out.append(Series(
            e["id"], e["label"], e["group"], "boj", e.get("parent"),
            m.title if m else e["label"], m.units if m else None,
            m.frequency if m else e["frequency"], None, view,
        ))
    for e in jmtba.load_registry().series:
        view = View(e.get("short", e["label"]), "百万円", 0, "published", e.get("list", False),
                    parts=tuple(e.get("parts", ())),
                    breakdowns=tuple(Breakdown(b["title"], tuple(b["series"])) for b in e.get("breakdowns", ())))
        out.append(Series(e["id"], e["label"], e["group"], "jmtba", e["parent"],
                          "日本工作機械工業会 受注統計", "百万円", "Monthly", None, view))
    return out


def find(db: Any, series_id: Any) -> Series:
    key = str(series_id or "").strip().lower()
    found = next((s for s in catalog(db) if s.id.lower() == key), None)
    if found is None:
        raise ValueError("series_id must be one of macro_list")
    return found


def _fred(db: Any, series_id: str, start: date | None, end: date | None) -> list[tuple[date, Version]]:
    q = select(FredObservation.date, FredObservation.realtime_start, FredObservation.value).where(
        FredObservation.series_id == series_id)
    if start is not None:
        q = q.where(FredObservation.date >= start)
    if end is not None:
        q = q.where(FredObservation.date <= end)
    return [(day, Version(value, *_fred_release(rs), rs))
            for day, rs, value in db.execute(q.order_by(FredObservation.date, FredObservation.realtime_start))]


@cache
def _fred_release(realtime_start: date) -> tuple[datetime, str]:
    return fred.readable_from(realtime_start), realtime_start.isoformat()


def _jmtba(db: Any, series_id: str, start: date | None, end: date | None) -> list[tuple[date, Version]]:
    times = jmtba.release_times(db)
    q = select(JmtbaValue.month, JmtbaValue.stage, JmtbaValue.value, JmtbaValue.mom, JmtbaValue.yoy).where(
        JmtbaValue.series_id == series_id)
    if start is not None:
        q = q.where(JmtbaValue.month >= f"{start.year:04d}-{start.month:02d}")
    if end is not None:
        q = q.where(JmtbaValue.month <= f"{end.year:04d}-{end.month:02d}")
    out = []
    for month, stage, value, mom, yoy in db.execute(q.order_by(JmtbaValue.month, JmtbaValue.stage.desc())):
        readable, published = times[(stage, month)]
        out.append((_month_start(month), Version(value, readable, jmtba.STAGES[stage], published, mom, yoy)))
    return out


def _month_start(month: str) -> date:
    return date(int(month[:4]), int(month[5:7]), 1)


def _boj(db: Any, series_id: str, start: date | None, end: date | None) -> list[tuple[date, Version]]:
    q = select(
        BojObservation.date, BojObservation.stage, BojObservation.published,
        BojObservation.readable_from, BojObservation.value,
    ).where(BojObservation.series_id == series_id)
    if start is not None:
        q = q.where(BojObservation.date >= start)
    if end is not None:
        q = q.where(BojObservation.date <= end)
    rows = db.execute(q.order_by(BojObservation.date, BojObservation.readable_from)).all()
    stage_rank = {s: i for i, s in enumerate(boj.STAGE_ORDER)}
    rows.sort(key=lambda r: (r[0], r[3], stage_rank.get(r[1], -1)))
    return [
        (day, Version(val, readable, boj.STAGES[stage] if stage else pub.isoformat(), pub))
        for day, stage, pub, readable, val in rows
    ]


LOADERS: dict[str, Callable[[Any, str, date | None, date | None], list[tuple[date, Version]]]] = {
    "fred": _fred,
    "boj": _boj,
    "jmtba": _jmtba,
}


def _fred_last(db: Any, series_id: str) -> date | None:
    return db.execute(select(func.max(FredObservation.date)).where(FredObservation.series_id == series_id)).scalar()


def _boj_last(db: Any, series_id: str) -> date | None:
    return db.execute(select(func.max(BojObservation.date)).where(BojObservation.series_id == series_id)).scalar()


def _jmtba_last(db: Any, series_id: str) -> date | None:
    month = db.execute(select(func.max(JmtbaValue.month)).where(JmtbaValue.series_id == series_id)).scalar()
    return None if month is None else _month_start(month)


LAST_DATES: dict[str, Callable[[Any, str], date | None]] = {"fred": _fred_last, "boj": _boj_last, "jmtba": _jmtba_last}


def last_date(db: Any, series: Series) -> date | None:
    return LAST_DATES[series.source](db, series.id)


def history(db: Any, series: Series, *, as_of: datetime | None = None,
            start: date | None = None, end: date | None = None) -> list[Period]:
    rows = LOADERS[series.source](db, series.id, start, end)
    if as_of is not None:
        rows = [(day, v) for day, v in rows if v.readable_from <= as_of]
    out = []
    for day, group in groupby(rows, key=itemgetter(0)):
        versions = [v for _, v in group]
        out.append(Period(day, tuple(versions) if len(versions) == 1 else tuple(sorted(versions, key=_readable))))
    return out


def _readable(version: Version) -> datetime:
    return version.readable_from


@dataclass(frozen=True)
class Upcoming:
    series: frozenset[str]
    period: date
    release: str
    at: datetime


def upcoming(db: Any, now: datetime) -> list[Upcoming]:
    return [Upcoming(ids, _month_start(month), jmtba.STAGES[stage], at)
            for stage, month, at, ids in jmtba.announced(db, jmtba.load_registry(), now)]
