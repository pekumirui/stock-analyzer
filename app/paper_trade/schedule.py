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


def schedule(received_at: datetime, trading_days: Sequence[date]) -> Window:
    if received_at.utcoffset() is None:
        raise ValueError("受付時刻にはタイムゾーンが必要です")
    local = received_at.astimezone(JST)
    today = local.date()
    clock = local.time()
    earliest = today + timedelta(days=1) if clock >= time(15, 25) else today
    index = bisect_left(trading_days, earliest)
    if index == len(trading_days):
        raise ValueError("対象営業日が営業日一覧にありません")
    session = trading_days[index]
    if session != today or clock < time(9):
        start = datetime.combine(session, time(9), JST)
    elif time(11, 30) <= clock < time(12, 30):
        start = datetime.combine(session, time(12, 30), JST)
    else:
        start = local.replace(second=0, microsecond=0) + timedelta(minutes=1)
        return Window(session, start, None)
    return Window(session, start, start - timedelta(seconds=1))
