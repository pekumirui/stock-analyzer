from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.point_in_time import SQL_STAMP, readable_on

TANSHIN_WINDOW = timedelta(days=14)
FOUND_WINDOW = timedelta(days=8)
FAR_FLOOR = timedelta(days=1)
EXCEPTIONS = Path(__file__).resolve().parents[2] / "config" / "market" / "briefing_floor_exceptions.json"
TANSHIN_SQL = (
    "SELECT substr(disclosed_at, 1, 19) FROM tanshin_covers WHERE code = :code AND disclosed_at IS NOT NULL "
    "UNION SELECT disclosed_date || ' ' || disclosed_time FROM earnings_events "
    "WHERE code = :code AND is_first = 1 AND disclosed_time IS NOT NULL"
)


def evidence_at(pubdate: str) -> datetime:
    return readable_on(pubdate.strip().replace("T", " ")[:19])


def file_pubdate(listed: str, file_at: datetime | None, fetched_at: datetime) -> str:
    if file_at is None or file_at > fetched_at:
        return listed
    stamp = file_at.replace(microsecond=0).strftime(SQL_STAMP)
    return stamp if not listed or file_at > evidence_at(listed) else listed


def load_exceptions(path: Path = EXCEPTIONS) -> frozenset[tuple[str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("exceptions") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"{path}: exceptions must be a list")
    out: set[tuple[str, str]] = set()
    for item in items:
        doc_id, pubdate, note = (str(item.get(k) or "").strip() for k in ("document_id", "pubdate", "note"))
        if not doc_id or len(pubdate) != 19 or not note:
            raise ValueError(f"{path}: each exception needs document_id, pubdate (YYYY-MM-DD HH:MM:SS) and note")
        if (doc_id, pubdate) in out:
            raise ValueError(f"{path}: duplicate {doc_id}")
        out.add((doc_id, pubdate))
    return frozenset(out)


def choose(
    pubdate: str, saved_at: datetime, tanshin: Iterable[datetime], *, floor: bool = True,
) -> tuple[datetime, str]:
    evidence = evidence_at(pubdate)
    near = [t for t in tanshin if floor and abs(t - evidence) <= TANSHIN_WINDOW]
    tanshin_at = min(near, key=lambda t: (abs(t - evidence), -t.timestamp())) if near else None
    floor, rule = (tanshin_at, "tanshin") if tanshin_at is not None and tanshin_at > evidence else (evidence, "file")
    seen = saved_at.replace(microsecond=0)
    return (seen, "seen") if seen - floor <= FOUND_WINDOW else (floor, rule)


def visible_at(pubdate: str, saved_at: datetime, tanshin: Iterable[datetime], *, floor: bool = True) -> str:
    return choose(pubdate, saved_at, tanshin, floor=floor)[0].strftime(SQL_STAMP)


def far_floor(pubdate: str, at: datetime, rule: str) -> bool:
    return rule == "tanshin" and at - evidence_at(pubdate) > FAR_FLOOR


def parse_times(rows: Iterable[tuple[str]]) -> list[datetime]:
    return sorted({datetime.fromisoformat(str(at)[:19]) for (at,) in rows})


def tanshin_times(db: Session, code: str) -> list[datetime]:
    return parse_times(db.execute(text(TANSHIN_SQL), {"code": code}).all())
