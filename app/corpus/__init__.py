from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path

from sqlalchemy import Column, Index, Integer, String, Text, UniqueConstraint, and_, create_engine, event, func, select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import aliased, declarative_base

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs, sqlite_readonly_engine
from app.models import JstDateTime, UtcDateTime, _one_of
from app.share_paths import share_path

JST = timezone(timedelta(hours=9))
CODE_LENGTH = 5
TRIGRAM = 3
SNIPPET_CHARS = 60
Base = declarative_base()


class Source(StrEnum):
    TDNET = "tdnet"
    EDINET = "edinet"


class SectionRow(Base):
    __tablename__ = "sections"
    id = Column(Integer, primary_key=True)
    source = Column(_one_of(*(s.value for s in Source), length=8), nullable=False)
    doc_id = Column(String(64), nullable=False, comment="tdnet は xbrl_filings.doc_id（ZIP は TDnet の書類 ID、PDF は 14 桁の開示番号）、edinet は docID")
    code = Column(String(5), nullable=False)
    doc_type = Column(String(32), nullable=False, comment="xbrl_filings.doc_type と同じ語")
    section = Column(String(128), nullable=False, comment="tdnet は qualitative、edinet は TextBlock の local_name")
    available_at = Column(JstDateTime, nullable=False, comment="開示の時刻。抽出した時刻ではない")
    text = Column(Text, nullable=False)
    chars = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False, comment="text の")
    extractor = Column(String(64), nullable=False, comment="抽出器の版。直したら上げて行を足す")
    created_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("source", "doc_id", "section", "extractor", name="uq_sections_version"),
        Index("ix_sections_available_at", "available_at"),
        Index("ix_sections_code", "code", "available_at"),
    )


class ExtractionRow(Base):
    __tablename__ = "extractions"
    source = Column(_one_of(*(s.value for s in Source), length=8), primary_key=True)
    doc_id = Column(String(64), primary_key=True)
    extractor = Column(String(64), primary_key=True)
    sections = Column(Integer, nullable=False, comment="入れた章の数。0 は対象の章が無かった書類")
    created_at = Column(UtcDateTime, nullable=False)


FTS_DDL = (
    (
        "CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5("
        "text, content='sections', content_rowid='id', tokenize='trigram')"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS sections_latest_only AFTER INSERT ON sections BEGIN "
        "INSERT INTO sections_fts(sections_fts, rowid, text) "
        "SELECT 'delete', s.id, s.text FROM sections s WHERE s.id = ("
        "SELECT max(p.id) FROM sections p WHERE p.source = new.source AND p.doc_id = new.doc_id "
        "AND p.section = new.section AND p.id < new.id); "
        "INSERT INTO sections_fts(rowid, text) VALUES (new.id, new.text); "
        "END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS sections_append_only_update BEFORE UPDATE ON sections BEGIN "
        "SELECT RAISE(ABORT, 'sections is append only'); END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS sections_append_only_delete BEFORE DELETE ON sections BEGIN "
        "SELECT RAISE(ABORT, 'sections is append only'); END"
    ),
)


@dataclass(frozen=True)
class Document:
    source: Source
    doc_id: str
    code: str
    doc_type: str
    available_at: datetime
    extractor: str
    sections: dict[str, str]


@dataclass(frozen=True)
class Entry:
    id: int
    source: Source
    doc_id: str
    code: str
    doc_type: str
    section: str
    available_at: datetime
    chars: int
    sha256: str
    extractor: str


@dataclass(frozen=True)
class Hit:
    source: Source
    doc_id: str
    code: str
    doc_type: str
    section: str
    available_at: datetime
    snippet: str


def default_path() -> Path:
    return share_path("corpus") / "corpus.db"


def sha256(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def open_engine(path: Path | None = None) -> Engine:
    path = Path(path) if path is not None else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{path}"
    engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for ddl in FTS_DDL:
            conn.exec_driver_sql(ddl)
    return engine


def read_engine(path: Path | None = None) -> Engine:
    path = Path(path) if path is not None else default_path()
    if not path.is_file():
        raise FileNotFoundError(f"corpus.db が無い: {path}")
    return sqlite_readonly_engine(path)


def _jst_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("available_at needs a time zone")
    return value.astimezone(JST).replace(tzinfo=None)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=JST)


def add(engine: Engine, doc: Document) -> int:
    if len(doc.code) != CODE_LENGTH:
        raise ValueError(f"code must be {CODE_LENGTH} characters: {doc.code!r}")
    available_at = _jst_naive(doc.available_at)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = [
        {
            "source": doc.source.value, "doc_id": doc.doc_id, "code": doc.code, "doc_type": doc.doc_type,
            "section": name, "available_at": available_at, "text": body, "chars": len(body),
            "sha256": sha256(body), "extractor": doc.extractor, "created_at": now,
        }
        for name, body in doc.sections.items() if body
    ]
    with engine.begin() as conn:
        added = 0
        for row in rows:
            added += conn.execute(sqlite_insert(SectionRow).values(row).on_conflict_do_nothing()).rowcount
        conn.execute(sqlite_insert(ExtractionRow).values(
            source=doc.source.value, doc_id=doc.doc_id, extractor=doc.extractor, sections=len(rows), created_at=now,
        ).on_conflict_do_nothing())
    return added


def extracted(engine: Engine, source: Source, extractor: str) -> set[str]:
    q = select(ExtractionRow.doc_id).where(ExtractionRow.source == source.value, ExtractionRow.extractor == extractor)
    with engine.connect() as conn:
        return set(conn.scalars(q))


def _latest():
    newer = aliased(SectionRow)
    return ~select(newer.id).where(
        newer.source == SectionRow.source, newer.doc_id == SectionRow.doc_id,
        newer.section == SectionRow.section, newer.id > SectionRow.id,
    ).exists()


def latest(engine: Engine, source: Source, section: str, *, since: date | None = None) -> list[Entry]:
    S = SectionRow
    q = (select(S.id, S.source, S.doc_id, S.code, S.doc_type, S.section, S.available_at, S.chars, S.sha256, S.extractor)
         .where(S.source == source.value, S.section == section, _latest())
         .order_by(S.available_at.desc(), S.id.desc()))
    if since is not None:
        q = q.where(S.available_at >= datetime.combine(since, datetime.min.time()))
    with engine.connect() as conn:
        return [Entry(r.id, Source(r.source), r.doc_id, r.code, r.doc_type, r.section, _aware(r.available_at),
                      r.chars, r.sha256, r.extractor) for r in conn.execute(q)]


def document(doc_id: str, *, engine: Engine | None = None) -> list[Entry]:
    S = SectionRow
    q = (select(S.id, S.source, S.doc_id, S.code, S.doc_type, S.section, S.available_at, S.chars, S.sha256, S.extractor)
         .where(S.doc_id == doc_id, _latest()).order_by(S.id))
    engine = engine or read_engine()
    with engine.connect() as conn:
        return [Entry(r.id, Source(r.source), r.doc_id, r.code, r.doc_type, r.section, _aware(r.available_at),
                      r.chars, r.sha256, r.extractor) for r in conn.execute(q)]


def text_of(engine: Engine, entry: Entry) -> str:
    with engine.connect() as conn:
        return conn.scalar(select(SectionRow.text).where(SectionRow.id == entry.id))


def _snippet(body: str, terms: list[str]) -> str:
    at = min((i for i in (body.find(t) for t in terms) if i >= 0), default=0)
    start, end = max(0, at - SNIPPET_CHARS), at + SNIPPET_CHARS * 2
    return ("…" if start else "") + body[start:end].replace("\n", " ") + ("…" if end < len(body) else "")


def search(query: str, *, code: str | None = None, section: str | None = None, since: date | None = None,
           until: date | None = None, as_of: datetime | None = None, limit: int = 20,
           engine: Engine | None = None) -> list[Hit]:
    terms = query.split()
    if not terms:
        raise ValueError("query is empty")
    S = SectionRow
    conds = [_latest()]
    long_terms = [t for t in terms if len(t) >= TRIGRAM]
    if long_terms:
        match = " ".join('"' + t.replace('"', '""') + '"' for t in long_terms)
        conds.append(S.id.in_(select(text("rowid")).select_from(text("sections_fts"))
                              .where(text("sections_fts MATCH :match").bindparams(match=match))))
    for t in terms:
        if len(t) < TRIGRAM:
            conds.append(S.text.contains(t, autoescape=True))
    if code is not None:
        conds.append(S.code == code)
    if section is not None:
        conds.append(S.section == section)
    if since is not None:
        conds.append(S.available_at >= datetime.combine(since, datetime.min.time()))
    if until is not None:
        conds.append(S.available_at < datetime.combine(until + timedelta(days=1), datetime.min.time()))
    if as_of is not None:
        conds.append(S.available_at <= _jst_naive(as_of))
    q = (select(S.source, S.doc_id, S.code, S.doc_type, S.section, S.available_at, S.text)
         .where(and_(*conds)).order_by(S.available_at.desc(), S.id.desc()).limit(limit))
    engine = engine or read_engine()
    with engine.connect() as conn:
        return [Hit(Source(r.source), r.doc_id, r.code, r.doc_type, r.section, _aware(r.available_at),
                    _snippet(r.text, terms)) for r in conn.execute(q)]


def sizes(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            "sections": conn.scalar(select(func.count()).select_from(SectionRow)),
            "indexed": conn.exec_driver_sql("SELECT count(*) FROM sections_fts_docsize").scalar(),
        }
