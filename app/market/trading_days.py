from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.models import DailyPrice

JST = timezone(timedelta(hours=9))

CLOSE_TIMES: tuple[tuple[date, time], ...] = (
    (date.min, time(15, 0)),
    (date(2024, 11, 5), time(15, 30)),
)


def close_time(day: date, schedule: Sequence[tuple[date, time]] = CLOSE_TIMES) -> time:
    for effective_from, closing in reversed(schedule):
        if day >= effective_from:
            return closing
    raise ValueError(f"close_time has no entry for {day}")


def load_trading_days(db: Session | Engine | Connection) -> tuple[date, ...]:
    q = select(DailyPrice.date).distinct().order_by(DailyPrice.date)
    if isinstance(db, Engine):
        with db.connect() as conn:
            return tuple(conn.scalars(q))
    return tuple(db.scalars(q))


def _to_jst_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(JST).replace(tzinfo=None)


def first_trading_day(
    available_at: datetime,
    trading_days: Sequence[date],
    *,
    schedule: Sequence[tuple[date, time]] = CLOSE_TIMES,
) -> date | None:
    if not trading_days:
        return None
    jst = _to_jst_naive(available_at)
    day = jst.date()
    if day < trading_days[0]:
        return None
    idx = bisect_left(trading_days, day)
    if idx >= len(trading_days):
        return None
    if trading_days[idx] == day:
        if jst.time() < close_time(day, schedule):
            return day
        return trading_days[idx + 1] if idx + 1 < len(trading_days) else None
    return trading_days[idx]
