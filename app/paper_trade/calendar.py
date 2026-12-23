from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from functools import cache

FIXED_HOLIDAYS = ((1, 1), (2, 11), (2, 23), (4, 29), (5, 3), (5, 4), (5, 5), (8, 11), (11, 3), (11, 23))
HAPPY_MONDAYS = ((1, 2), (7, 3), (9, 3), (10, 2))
EXCHANGE_CLOSED = ((12, 31), (1, 2), (1, 3))


def _nth_monday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(7 - first.weekday()) % 7 + 7 * (n - 1))


def _equinoxes(year: int) -> tuple[date, date]:
    drift = 0.242194 * (year - 1980) - (year - 1980) // 4
    return date(year, 3, int(20.8431 + drift)), date(year, 9, int(23.2488 + drift))


@cache
def holidays(year: int) -> frozenset[date]:
    named = {date(year, m, d) for m, d in FIXED_HOLIDAYS}
    named |= {_nth_monday(year, m, n) for m, n in HAPPY_MONDAYS}
    named |= set(_equinoxes(year))
    one = timedelta(days=1)
    days = named | {d + one for d in named if d + 2 * one in named and d + one not in named}
    for day in sorted(named):
        if day.weekday() == 6:
            sub = day + one
            while sub in days:
                sub += one
            days.add(sub)
    return frozenset(days)


def is_session(day: date) -> bool:
    return day.weekday() < 5 and (day.month, day.day) not in EXCHANGE_CLOSED and day not in holidays(day.year)


def next_session(day: date) -> date:
    day += timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day


def previous_session(day: date) -> date:
    day -= timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day


def trading_days(known: Sequence[date], until: date) -> tuple[date, ...]:
    last = known[-1] if known else until - timedelta(days=1)
    ahead = (last + timedelta(days=i) for i in range(1, (until - last).days + 1))
    return (*known, *(d for d in ahead if is_session(d)))
