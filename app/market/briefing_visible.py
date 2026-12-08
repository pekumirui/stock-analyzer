from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.point_in_time import SQL_STAMP, readable_on

TANSHIN_WINDOW = timedelta(days=14)
FOUND_WINDOW = timedelta(days=8)
TANSHIN_SQL = (
    "SELECT substr(disclosed_at, 1, 19) FROM tanshin_covers WHERE code = :code AND disclosed_at IS NOT NULL "
    "UNION SELECT disclosed_date || ' ' || disclosed_time FROM earnings_events "
    "WHERE code = :code AND is_first = 1 AND disclosed_time IS NOT NULL"
)


def choose(pubdate: str, saved_at: datetime, tanshin: Iterable[datetime]) -> tuple[datetime, str]:
    evidence = readable_on(pubdate.strip().replace("T", " ")[:19])
    near = [t for t in tanshin if abs(t - evidence) <= TANSHIN_WINDOW]
    tanshin_at = min(near, key=lambda t: (abs(t - evidence), -t.timestamp())) if near else None
    floor, rule = (tanshin_at, "tanshin") if tanshin_at is not None and tanshin_at > evidence else (evidence, "file")
    seen = saved_at.replace(microsecond=0)
    return (seen, "seen") if seen - floor <= FOUND_WINDOW else (floor, rule)


def visible_at(pubdate: str, saved_at: datetime, tanshin: Iterable[datetime]) -> str:
    return choose(pubdate, saved_at, tanshin)[0].strftime(SQL_STAMP)


def parse_times(rows: Iterable[tuple[str]]) -> list[datetime]:
    return sorted({datetime.fromisoformat(str(at)[:19]) for (at,) in rows})


def tanshin_times(db: Session, code: str) -> list[datetime]:
    return parse_times(db.execute(text(TANSHIN_SQL), {"code": code}).all())
