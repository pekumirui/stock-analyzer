from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import String, and_, case, func, literal

JST = timezone(timedelta(hours=9))
END_OF_DAY = time(23, 59, 59)
SQL_STAMP = "%Y-%m-%d %H:%M:%S"


def parse_as_of(raw: str | datetime) -> datetime:
    dt = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).strip())
    if dt.tzinfo is not None:
        dt = dt.astimezone(JST).replace(tzinfo=None)
    return dt


def readable_on(day: object, clock: object = None) -> datetime | None:
    if day in (None, ""):
        return None
    if isinstance(day, datetime) and day.tzinfo is not None:
        day = day.astimezone(JST).replace(tzinfo=None)
    text = str(day).strip().replace("T", " ")
    d = date.fromisoformat(text[:10])
    hhmmss = (str(clock).strip() if clock else text[11:19]) or ""
    at = time.fromisoformat(hhmmss) if hhmmss else time()
    return datetime.combine(d, END_OF_DAY if at == time() else at)


def visible(as_of: datetime | None, day: object, clock: object = None) -> bool:
    if as_of is None:
        return True
    at = readable_on(day, clock)
    return at is not None and at <= as_of


def last_whole_day(as_of: datetime) -> date:
    return as_of.date() if as_of.time() >= END_OF_DAY else as_of.date() - timedelta(days=1)


def readable_sql(column):
    return case(
        (func.time(column) == "00:00:00", func.datetime(func.date(column), "+86399 seconds")),
        else_=func.datetime(column),
    )


def visible_sql(column, as_of: datetime):
    next_day = datetime.combine(as_of.date() + timedelta(days=1), time()).strftime(SQL_STAMP)
    return and_(column < literal(next_day, String()),
                readable_sql(column) <= literal(as_of.strftime(SQL_STAMP), String()))
