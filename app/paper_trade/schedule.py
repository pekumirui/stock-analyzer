from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")


@dataclass(frozen=True)
class Window:
    session_date: date
    start_at: datetime
    cancel_until: datetime | None


def _session(received_at: datetime, trading_days: Sequence[date], closes_at: time) -> tuple[datetime, date]:
    if received_at.utcoffset() is None:
        raise ValueError("受付時刻にはタイムゾーンが必要です")
    local = received_at.astimezone(JST)
    earliest = local.date() + timedelta(days=1) if local.time() >= closes_at else local.date()
    index = bisect_left(trading_days, earliest)
    if index == len(trading_days):
        raise ValueError("対象営業日が営業日一覧にありません")
    return local, trading_days[index]


def _until(start: datetime) -> Window:
    return Window(start.date(), start, start - timedelta(seconds=1))


def schedule(received_at: datetime, trading_days: Sequence[date]) -> Window:
    local, session = _session(received_at, trading_days, time(15, 25))
    clock = local.time()
    if session != local.date() or clock < time(9):
        return _until(datetime.combine(session, time(9), JST))
    if time(11, 30) <= clock < time(12, 30):
        return _until(datetime.combine(session, time(12, 30), JST))
    return Window(session, local.replace(second=0, microsecond=0) + timedelta(minutes=1), None)


def delivery_schedule(received_at: datetime, trading_days: Sequence[date]) -> Window:
    local, session = _session(received_at, trading_days, time(16))
    opens = datetime.combine(session, time(6, 30), JST)
    return _until(opens) if local < opens else Window(session, local, None)
