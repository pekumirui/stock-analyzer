from datetime import date, datetime, timedelta, timezone

import pytest

from app.paper_trade.schedule import Window, delivery_schedule, schedule

DAYS = [date(2026, 1, day) for day in (8, 9, 13, 14)]


def at(day, clock):
    return datetime.fromisoformat(f"2026-01-{day:02d}T{clock}+09:00")


@pytest.mark.parametrize("day,next_day", [(8, 9), (9, 13), (13, 14)])
@pytest.mark.parametrize("received,start,cancel", [
    ("00:00:00", "09:00", "08:59:59"),
    ("08:59:59", "09:00", "08:59:59"),
    ("09:00:00", "09:01", None),
    ("10:59:59.999999", "11:00", None),
    ("11:29:59", "11:30", None),
    ("11:30:00", "12:30", "12:29:59"),
    ("12:29:59", "12:30", "12:29:59"),
    ("12:30:00", "12:31", None),
    ("15:24:59", "15:25", None),
    ("15:25:00", "09:00", "08:59:59"),
    ("23:59:59", "09:00", "08:59:59"),
])
def test_session_boundaries(day, next_day, received, start, cancel):
    target = next_day if received >= "15:25" else day
    expected = at(target, start)
    result = schedule(at(day, received).astimezone(timezone.utc), DAYS)
    assert result == Window(expected.date(), expected, at(target, cancel) if cancel else None)
    assert result.start_at.utcoffset() == timedelta(hours=9)


@pytest.mark.parametrize("day", [10, 11, 12])
@pytest.mark.parametrize("clock", ["00:00", "09:00", "11:30", "12:30", "15:24:59", "15:25", "23:59:59"])
def test_weekend_and_holiday(day, clock):
    assert schedule(at(day, clock), DAYS) == Window(DAYS[2], at(13, "09:00"), at(13, "08:59:59"))


@pytest.mark.parametrize("received,days", [
    (at(8, "09:00").replace(tzinfo=None), DAYS),
    (at(14, "16:00"), DAYS),
    (at(8, "09:00"), []),
])
@pytest.mark.parametrize("window", [schedule, delivery_schedule])
def test_unknown_session(received, days, window):
    with pytest.raises(ValueError):
        window(received, days)


@pytest.mark.parametrize("day,next_day", [(8, 9), (9, 13), (13, 14)])
@pytest.mark.parametrize("received,today,cancellable", [
    ("00:00:00", True, True), ("06:29:59.999999", True, True), ("06:30:00", True, False), ("12:00:00", True, False),
    ("15:59:59.999999", True, False), ("16:00:00", False, True), ("23:59:59", False, True),
])
def test_deliveries_are_taken_until_16_and_cancelled_until_6_30(day, next_day, received, today, cancellable):
    target, moment = day if today else next_day, at(day, received)
    want = Window(at(target, "06:30").date(), at(target, "06:30"), at(target, "06:29:59")) if cancellable else Window(moment.date(), moment, None)
    assert delivery_schedule(moment.astimezone(timezone.utc), DAYS) == want


@pytest.mark.parametrize("day", [10, 11, 12])
@pytest.mark.parametrize("clock", ["00:00", "06:30", "15:59:59", "23:59:59"])
def test_deliveries_on_a_holiday_wait_for_the_next_session(day, clock):
    assert delivery_schedule(at(day, clock), DAYS) == Window(DAYS[2], at(13, "06:30"), at(13, "06:29:59"))
