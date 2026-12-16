from __future__ import annotations

import gzip
import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import corpus
from app.corpus import JST, Source
from app.db import run_sqlite_write
from app.models import Stock, Transcript as TranscriptRow, TranscriptTag

SECTION_CHARS = 128
KINDS = {"決算説明会": "earnings_call", "個人投資家向け説明会": "ir_seminar"}
OTHER_KIND = "other"


class Status(StrEnum):
    OK = "ok"
    TRUNCATED = "truncated"
    NO_CODE = "no_code"



@dataclass(frozen=True)
class Transcript:
    source: Source
    source_id: str
    url: str
    title: str
    subtitle: str | None
    company_name: str | None
    code: str | None
    held_on: date | None
    published_at: datetime
    tags: tuple[str, ...]
    sections: tuple[tuple[str, str], ...]
    truncated: bool
    extractor: str

    @property
    def doc_id(self) -> str:
        return doc_id(self.source, self.source_id)

    @property
    def kind(self) -> str:
        return kind(self.tags)


Parse = Callable[[str], Transcript]


def doc_id(source: Source | str, source_id: str) -> str:
    return f"{Source(source).value}-{source_id}"


def kind(tags: tuple[str, ...] | list[str]) -> str:
    return next((k for tag, k in KINDS.items() if tag in tags), OTHER_KIND)


def section_name(prefix: str, n: int, heading: str) -> str:
    return f"{prefix}-{n:02d} {heading}".strip()[:SECTION_CHARS]


def status_of(t: Transcript, listed: Callable[[str], bool]) -> Status:
    if t.code is None or not listed(t.code):
        return Status.NO_CODE
    return Status.TRUNCATED if t.truncated else Status.OK


def raw_path(raw_dir: Path, source_id: str) -> Path:
    return raw_dir / f"{source_id}.html.gz"


def save_raw(raw_dir: Path, source_id: str, html: bytes) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    dest = raw_path(raw_dir, source_id)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    tmp.write_bytes(gzip.compress(html, mtime=0))
    tmp.replace(dest)
    return dest


def known(db: Session, source: Source) -> dict[str, Status]:
    q = select(TranscriptRow.source_id, TranscriptRow.status).where(TranscriptRow.source == source.value)
    return {sid: Status(st) for sid, st in db.execute(q)}


def store(db: Session, engine: Engine, source_id: str, html: bytes, parse: Parse, *, fetched_at: datetime) -> Status:
    t = parse(html.decode("utf-8"))
    if t.source_id != source_id:
        raise ValueError(f"article {source_id} parsed as {t.source_id}")
    status = status_of(t, lambda code: db.get(Stock, code) is not None)
    if status is Status.OK:
        corpus.add(engine, corpus.Document(
            source=t.source, doc_id=t.doc_id, code=t.code, doc_type=t.kind, available_at=t.published_at,
            extractor=t.extractor, sections=dict(t.sections),
        ))
    run_sqlite_write(db, lambda: _ledger(db, t, status, fetched_at, hashlib.sha256(html).hexdigest()))
    return status


def ingest(db: Session, engine: Engine, raw_dir: Path, source_id: str, html: bytes, parse: Parse) -> Status:
    save_raw(raw_dir, source_id, html)
    return store(db, engine, source_id, html, parse, fetched_at=datetime.now(timezone.utc))


def rebuild(db: Session, engine: Engine, raw_dir: Path, parse: Parse) -> dict[Status, int]:
    counts = dict.fromkeys(Status, 0)
    for path in sorted(raw_dir.glob("*.html.gz")):
        fetched_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        status = store(db, engine, path.name.split(".")[0], gzip.decompress(path.read_bytes()), parse,
                       fetched_at=fetched_at)
        counts[status] += 1
    return counts


def _ledger(db: Session, t: Transcript, status: Status, fetched_at: datetime, sha: str) -> None:
    row = {
        "source": t.source.value, "source_id": t.source_id, "code": t.code, "company_name": t.company_name,
        "title": t.title, "subtitle": t.subtitle, "held_on": t.held_on,
        "published_at": t.published_at.astimezone(JST).replace(tzinfo=None), "url": t.url, "status": status.value,
        "fetched_at": fetched_at.astimezone(timezone.utc).replace(tzinfo=None), "raw_sha256": sha,
    }
    stmt = sqlite_insert(TranscriptRow).values(row)
    db.execute(stmt.on_conflict_do_update(
        index_elements=[TranscriptRow.source, TranscriptRow.source_id],
        set_={k: stmt.excluded[k] for k in row if k not in ("source", "source_id")},
    ))
    db.execute(delete(TranscriptTag).where(TranscriptTag.source == t.source.value,
                                           TranscriptTag.source_id == t.source_id))
    db.add_all(TranscriptTag(source=t.source.value, source_id=t.source_id, tag=tag) for tag in dict.fromkeys(t.tags))
