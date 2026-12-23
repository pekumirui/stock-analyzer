from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from sqlalchemy import func, select

from ..models import MonthlyPastValue, MonthlyValue
from ..point_in_time import JST, readable_on
from .publications import Pub, PublicationError, parse_publication


@dataclass(frozen=True)
class Revised:
    until: datetime
    ref: str | None = None


class Unkept(Enum):
    MISREAD = "misread"
    NOT_STATED = "not_stated"


Change = Revised | Unkept


def _now() -> datetime:
    return datetime.now(JST).replace(tzinfo=None, microsecond=0)


def revised_by(pub: Pub) -> Revised:
    return Revised(readable_on(pub.on, pub.time) or _now(), pub.ref)


def parse_change(raw: object) -> Change:
    if raw is None:
        return Unkept.NOT_STATED
    if not isinstance(raw, dict) or raw.get("reason") not in ("revised", "misread"):
        raise PublicationError("change は {\"reason\": \"revised\", \"on\": 訂正の公表日} か {\"reason\": \"misread\"} です。")
    if raw["reason"] == "misread":
        return Unkept.MISREAD
    return revised_by(parse_publication({
        "basis": "manual", "on": raw.get("on"), "time": raw.get("time"), "ref": raw.get("ref")}))


def _rows(db, code: str, year: int, element: str):
    return db.query(MonthlyPastValue).filter_by(code=code, year=year, element=element)


def keep(db, row: MonthlyValue, change: Revised) -> None:
    db.flush()
    last = (db.query(func.max(MonthlyPastValue.until))
            .filter_by(code=row.code, year=row.year, element=row.element, month=row.month).scalar())
    until = change.until
    if last is not None and until <= last:
        if until == last:
            return
        until = _now()
    db.add(MonthlyPastValue(code=row.code, year=row.year, element=row.element, month=row.month,
                            until=until, value=row.value, replaced_by=change.ref))


def drop(db, code: str, year: int, element: str, month: int | None = None) -> None:
    q = _rows(db, code, year, element)
    if month is not None:
        q = q.filter_by(month=month)
    q.delete(synchronize_session="fetch")


def move(db, code: str, year: int, names: dict[str, str]) -> None:
    db.flush()
    rows = [r for old in names for r in _rows(db, code, year, old)]
    moved = [(names[r.element], r.month, r.until, r.value, r.replaced_by) for r in rows]
    for r in rows:
        db.delete(r)
    db.flush()
    for element, month, until, value, ref in moved:
        db.add(MonthlyPastValue(code=code, year=year, element=element, month=month,
                                until=until, value=value, replaced_by=ref))
    db.flush()


def value_by(as_of: datetime | None):
    if as_of is None:
        return MonthlyValue.value
    p = MonthlyPastValue
    then = (select(p.value)
            .where(p.code == MonthlyValue.code, p.year == MonthlyValue.year, p.element == MonthlyValue.element,
                   p.month == MonthlyValue.month, p.until > as_of)
            .order_by(p.until).limit(1).correlate(MonthlyValue).scalar_subquery())
    return func.coalesce(then, MonthlyValue.value).label("value")
