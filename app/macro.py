from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby
from operator import itemgetter
from typing import Any

from sqlalchemy import select

from . import fred, jmtba
from .models import FredObservation, FredSeries, JmtbaValue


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
    seasonal_adjustment: str | None = None


@dataclass(frozen=True)
class Version:
    value: float | None
    readable_from: datetime
    release: str
    mom: float | None = None
    yoy: float | None = None


@dataclass(frozen=True)
class Period:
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
    out = []
    for e in fred.load_registry():
        m = meta.get(e["id"])
        out.append(Series(e["id"], e["label"], e["group"], "fred", None, m.title if m else e["id"],
                          m.units if m else None, m.frequency if m else None, m.seasonal_adjustment if m else None))
    for e in jmtba.load_registry().series:
        out.append(Series(e["id"], e["label"], e["group"], "jmtba", e["parent"],
                          "日本工作機械工業会 受注統計", "百万円", "Monthly"))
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
    return [(day, Version(value, fred.readable_from(rs), rs.isoformat()))
            for day, rs, value in db.execute(q.order_by(FredObservation.date, FredObservation.realtime_start))]


def _jmtba(db: Any, series_id: str, start: date | None, end: date | None) -> list[tuple[date, Version]]:
    times = jmtba.release_times(db)
    q = select(JmtbaValue.month, JmtbaValue.stage, JmtbaValue.value, JmtbaValue.mom, JmtbaValue.yoy).where(
        JmtbaValue.series_id == series_id)
    if start is not None:
        q = q.where(JmtbaValue.month >= f"{start.year:04d}-{start.month:02d}")
    if end is not None:
        q = q.where(JmtbaValue.month <= f"{end.year:04d}-{end.month:02d}")
    return [
        (date(int(month[:4]), int(month[5:7]), 1), Version(value, times[(stage, month)], jmtba.STAGES[stage], mom, yoy))
        for month, stage, value, mom, yoy in db.execute(q.order_by(JmtbaValue.month, JmtbaValue.stage.desc()))
    ]


LOADERS: dict[str, Callable[[Any, str, date | None, date | None], list[tuple[date, Version]]]] = {
    "fred": _fred,
    "jmtba": _jmtba,
}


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
