from __future__ import annotations

from datetime import date, datetime, time, timezone

import pytest

from app.db import SessionLocal
from app.market.trading_days import CLOSE_TIMES, JST, close_time, first_trading_day, load_trading_days
from app.models import DailyPrice

CALENDAR = (
    date(2024, 10, 31),
    date(2024, 11, 1),
    date(2024, 11, 5),
    date(2024, 11, 6),
    date(2024, 11, 7),
    date(2024, 11, 8),
    date(2024, 11, 11),
    date(2024, 12, 30),
    date(2025, 1, 6),
)


@pytest.mark.parametrize(
    ("available_at", "expected"),
    [
        (datetime(2024, 10, 31, 0, 0, 0), date(2024, 10, 31)),
        (datetime(2024, 10, 31, 14, 59, 59), date(2024, 10, 31)),
        (datetime(2024, 10, 31, 15, 0, 0), date(2024, 11, 1)),
        (datetime(2024, 10, 31, 15, 0, 1), date(2024, 11, 1)),
        (datetime(2024, 11, 1, 8, 59, 59), date(2024, 11, 1)),
        (datetime(2024, 11, 1, 9, 0, 0), date(2024, 11, 1)),
        (datetime(2024, 11, 1, 11, 30, 0), date(2024, 11, 1)),
        (datetime(2024, 11, 1, 14, 59, 59), date(2024, 11, 1)),
        (datetime(2024, 11, 1, 15, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 1, 15, 0, 1), date(2024, 11, 5)),
        (datetime(2024, 11, 1, 15, 29, 59), date(2024, 11, 5)),
        (datetime(2024, 11, 1, 23, 59, 59), date(2024, 11, 5)),
        (datetime(2024, 11, 2, 10, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 3, 18, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 4, 0, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 4, 15, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 5, 0, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 5, 14, 59, 59), date(2024, 11, 5)),
        (datetime(2024, 11, 5, 15, 0, 0), date(2024, 11, 5)),
        (datetime(2024, 11, 5, 15, 29, 59), date(2024, 11, 5)),
        (datetime(2024, 11, 5, 15, 30, 0), date(2024, 11, 6)),
        (datetime(2024, 11, 5, 15, 30, 1), date(2024, 11, 6)),
        (datetime(2024, 11, 5, 18, 0, 0), date(2024, 11, 6)),
        (datetime(2024, 11, 8, 15, 29, 59), date(2024, 11, 8)),
        (datetime(2024, 11, 8, 15, 30, 0), date(2024, 11, 11)),
        (datetime(2024, 11, 8, 16, 0, 0), date(2024, 11, 11)),
        (datetime(2024, 12, 30, 15, 29, 59), date(2024, 12, 30)),
        (datetime(2024, 12, 30, 15, 30, 0), date(2025, 1, 6)),
        (datetime(2025, 1, 1, 9, 0, 0), date(2025, 1, 6)),
        (datetime(2025, 1, 6, 15, 29, 59), date(2025, 1, 6)),
        (datetime(2025, 1, 6, 15, 30, 0), None),
        (datetime(2025, 1, 7, 9, 0, 0), None),
        (datetime(2024, 10, 30, 15, 0, 0), None),
    ],
)
def test_first_trading_day_boundaries(available_at: datetime, expected: date | None) -> None:
    assert first_trading_day(available_at, CALENDAR) == expected


def test_first_trading_day_handles_aware_datetimes_and_empty_calendar() -> None:
    assert first_trading_day(datetime(2024, 11, 5, 15, 29, tzinfo=JST), CALENDAR) == date(2024, 11, 5)
    assert first_trading_day(datetime(2024, 11, 5, 15, 30, tzinfo=JST), CALENDAR) == date(2024, 11, 6)
    assert first_trading_day(datetime(2024, 11, 5, 6, 29, tzinfo=timezone.utc), CALENDAR) == date(2024, 11, 5)
    assert first_trading_day(datetime(2024, 11, 5, 6, 30, tzinfo=timezone.utc), CALENDAR) == date(2024, 11, 6)
    assert first_trading_day(datetime(2024, 11, 1, 15, 30, tzinfo=timezone.utc), CALENDAR) == date(2024, 11, 5)
    assert first_trading_day(datetime(2024, 11, 5, 12, 0), ()) is None


def test_close_time_schedule_and_custom_override() -> None:
    assert CLOSE_TIMES == ((date.min, time(15, 0)), (date(2024, 11, 5), time(15, 30)))
    assert close_time(date(2024, 11, 4)) == time(15, 0)
    assert close_time(date(2024, 11, 5)) == time(15, 30)
    half_day = ((date.min, time(11, 0)), (date(2010, 1, 4), time(15, 0)))
    assert first_trading_day(datetime(2009, 1, 5, 10, 59), (date(2009, 1, 5), date(2009, 1, 6)), schedule=half_day) == date(2009, 1, 5)
    assert first_trading_day(datetime(2009, 1, 5, 11, 0), (date(2009, 1, 5), date(2009, 1, 6)), schedule=half_day) == date(2009, 1, 6)
    with pytest.raises(ValueError):
        close_time(date(2024, 11, 5), ())


def test_load_trading_days_reads_distinct_sorted_dates_from_daily_prices() -> None:
    db = SessionLocal()
    try:
        db.add_all([
            DailyPrice(code="11110", date=date(2024, 11, 5), close=100.0),
            DailyPrice(code="22220", date=date(2024, 11, 5), close=200.0),
            DailyPrice(code="11110", date=date(2024, 11, 1), close=99.0),
            DailyPrice(code="11110", date=date(2024, 11, 6), close=101.0),
        ])
        db.commit()
        expected = (date(2024, 11, 1), date(2024, 11, 5), date(2024, 11, 6))
        assert load_trading_days(db) == expected
        assert load_trading_days(db.get_bind()) == expected
        with db.get_bind().connect() as conn:
            assert load_trading_days(conn) == expected
        assert first_trading_day(datetime(2024, 11, 1, 15, 0), load_trading_days(db)) == date(2024, 11, 5)
        assert first_trading_day(datetime(2024, 11, 5, 15, 0), load_trading_days(db)) == date(2024, 11, 5)
    finally:
        db.close()
