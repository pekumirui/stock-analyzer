from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.paper_trade.calendar import holidays, is_session, trading_days

JPX_2026_CLOSED = [date(2026, 1, d) for d in (1, 2, 12)] + [
    date(2026, 2, 11), date(2026, 2, 23), date(2026, 3, 20), date(2026, 4, 29), date(2026, 5, 4), date(2026, 5, 5),
    date(2026, 5, 6), date(2026, 7, 20), date(2026, 8, 11), date(2026, 9, 21), date(2026, 9, 22), date(2026, 9, 23),
    date(2026, 10, 12), date(2026, 11, 3), date(2026, 11, 23), date(2026, 12, 31),
]


def test_2026_weekday_closures_match_the_exchange_calendar() -> None:
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(365)]
    closed = [d for d in days if d.weekday() < 5 and not is_session(d)]
    assert closed == JPX_2026_CLOSED


@pytest.mark.parametrize("day,expected", [
    (date(2025, 5, 6), True),
    (date(2019, 5, 6), True),
    (date(2020, 2, 24), True),
    (date(2027, 3, 22), True),
    (date(2027, 1, 3), False),
])
def test_substitute_and_sandwiched_holidays(day, expected) -> None:
    assert (day in holidays(day.year)) is expected


def test_trading_days_extend_known_sessions_with_the_rule() -> None:
    known = (date(2026, 12, 28), date(2026, 12, 30))
    assert trading_days(known, date(2027, 1, 6)) == (*known, date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6))
    assert trading_days((), date(2026, 3, 23)) == (date(2026, 3, 23),)
