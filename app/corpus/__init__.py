from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path

from sqlalchemy import (
    Boolean, Column, Date, Index, Integer, String, Text, UniqueConstraint, and_, create_engine, event, func, select, text,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import aliased, declarative_base

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs, sqlite_readonly_engine
from app.models import JstDateTime, UtcDateTime, _one_of
from app.point_in_time import visible_sql
from app.share_paths import share_path

JST = timezone(timedelta(hours=9))
CODE_LENGTH = 5
TRIGRAM = 3
SNIPPET_CHARS = 60
PERIOD_TYPES = ("FY", "Q1", "Q2", "Q3")
WRITE_LOCK_WAIT_SEC = 600
WRITE_LOCK_POLL_SEC = 5
Base = declarative_base()


class Source(StrEnum):
    TDNET = "tdnet"
    EDINET = "edinet"
    TIMELY = "timely"
    LOGMI = "logmi"


class SectionRow(Base):
    __tablename__ = "sections"
    id = Column(Integer, primary_key=True)
    source = Column(_one_of(*(s.value for s in Source), length=8), nullable=False)
    doc_id = Column(String(64), nullable=False, comment="tdnet は xbrl_filings.doc_id（ZIP は TDnet の書類 ID、PDF は 14 桁の開示番号）、edinet は docID、timely は 14 桁の開示番号、logmi は logmi-<記事番号>")
    code = Column(String(5), nullable=False)
    doc_type = Column(String(32), nullable=False, comment="xbrl_filings.doc_type と同じ語。timely は app/disclosure_kinds.py の種類を + でつないだもの")
    section = Column(String(128), nullable=False, comment="tdnet は app/corpus/tanshin_sections.py の SECTIONS のキー、edinet は TextBlock の local_name、logmi は pres-NN <見出し> と qa-NN <問い>")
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


class DocumentRow(Base):
    __tablename__ = "documents"
    source = Column(_one_of(*(s.value for s in Source), length=8), primary_key=True)
    doc_id = Column(String(64), primary_key=True)
    code = Column(String(5), nullable=False)
    period_type = Column(_one_of(*PERIOD_TYPES, length=8), nullable=True)
    period_end = Column(Date, nullable=True)
    is_amendment = Column(Boolean, nullable=False, default=False)
    available_at = Column(JstDateTime, nullable=False)
    __table_args__ = (
        Index("ix_documents_period", "source", "code", "period_type", "period_end"),
        Index("ix_documents_available_at", "available_at"),
    )


class SectionSeriesRow(Base):
    __tablename__ = "section_series"
    source = Column(_one_of(*(s.value for s in Source), length=8), primary_key=True)
    section = Column(String(128), primary_key=True)
    series = Column(String(64), nullable=False)
    part_order = Column(Integer, nullable=False, default=1)
    __table_args__ = (
        Index("ix_section_series_series", "source", "series"),
    )


_PREVIOUS_EXTRACTOR = (
    "(SELECT p.extractor FROM sections p WHERE p.source = new.source AND p.doc_id = new.doc_id "
    "AND p.id < new.id ORDER BY p.id DESC LIMIT 1)"
)
_LATEST_SQL = (
    "s.extractor = (SELECT p.extractor FROM sections p "
    "WHERE p.source = s.source AND p.doc_id = s.doc_id ORDER BY p.id DESC LIMIT 1)"
)

FTS_DDL = (
    (
        "CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5("
        "text, content='sections', content_rowid='id', tokenize='trigram')"
    ),
    "DROP TRIGGER IF EXISTS sections_latest_only",
    (
        "CREATE TRIGGER sections_latest_only AFTER INSERT ON sections BEGIN "
        "INSERT INTO sections_fts(sections_fts, rowid, text) "
        "SELECT 'delete', s.id, s.text FROM sections s "
        "WHERE s.source = new.source AND s.doc_id = new.doc_id AND s.id < new.id "
        f"AND s.extractor = {_PREVIOUS_EXTRACTOR} AND s.extractor <> new.extractor; "
        "INSERT INTO sections_fts(rowid, text) "
        "SELECT s.id, s.text FROM sections s "
        "WHERE s.source = new.source AND s.doc_id = new.doc_id AND s.extractor = new.extractor "
        f"AND (s.id = new.id OR (s.id < new.id AND new.extractor <> {_PREVIOUS_EXTRACTOR})); "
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

VIEWS_DDL = (
    "DROP VIEW IF EXISTS section_yoy",
    "DROP VIEW IF EXISTS series_sections",
    "DROP VIEW IF EXISTS document_yoy",
    "DROP VIEW IF EXISTS canonical_documents",
    "DROP VIEW IF EXISTS latest_sections",
    (
        "CREATE VIEW latest_sections AS "
        "SELECT s.id, s.source, s.doc_id, s.code, s.doc_type, s.section, s.available_at, "
        "s.text, s.chars, s.sha256, s.extractor, s.created_at "
        "FROM sections s "
        f"WHERE {_LATEST_SQL}"
    ),
    (
        "CREATE VIEW canonical_documents AS "
        "SELECT d.source, d.doc_id, d.code, d.period_type, d.period_end, d.is_amendment, d.available_at "
        "FROM documents d "
        "WHERE d.period_type IS NOT NULL AND d.period_end IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM sections s WHERE s.source = d.source AND s.doc_id = d.doc_id) "
        "AND NOT EXISTS ("
        "SELECT 1 FROM documents b "
        "WHERE b.source = d.source AND b.code = d.code "
        "AND b.period_type = d.period_type AND b.period_end = d.period_end "
        "AND EXISTS (SELECT 1 FROM sections s2 WHERE s2.source = b.source AND s2.doc_id = b.doc_id) "
        "AND (b.is_amendment < d.is_amendment "
        "OR (b.is_amendment = d.is_amendment AND b.available_at < d.available_at) "
        "OR (b.is_amendment = d.is_amendment AND b.available_at = d.available_at AND b.doc_id < d.doc_id)))"
    ),
    (
        "CREATE VIEW document_yoy AS "
        "SELECT cur.source, cur.code, cur.period_type, "
        "cur.period_end, cur.doc_id, cur.available_at, cur.is_amendment, "
        "prev.period_end AS prev_period_end, prev.doc_id AS prev_doc_id, "
        "prev.available_at AS prev_available_at, prev.is_amendment AS prev_is_amendment "
        "FROM canonical_documents cur "
        "JOIN canonical_documents prev "
        "ON prev.source = cur.source "
        "AND prev.code = cur.code "
        "AND prev.period_type = cur.period_type "
        "AND CAST(substr(prev.period_end, 1, 4) AS INTEGER) = CAST(substr(cur.period_end, 1, 4) AS INTEGER) - 1 "
        "AND substr(prev.period_end, 6, 2) = substr(cur.period_end, 6, 2) "
        "AND ("
        "substr(prev.period_end, 9, 2) = substr(cur.period_end, 9, 2) "
        "OR ("
        "prev.period_end = date(prev.period_end, 'start of month', '+1 month', '-1 day') "
        "AND cur.period_end = date(cur.period_end, 'start of month', '+1 month', '-1 day')"
        "))"
    ),
    (
        "CREATE VIEW section_yoy AS "
        "SELECT dy.source, dy.code, sr.series, dy.period_type, "
        "dy.period_end, dy.doc_id, "
        "(SELECT group_concat(s.section, ',' ORDER BY ss.part_order, s.section) "
        "FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.doc_id AND ss.series = sr.series) AS sections, "
        "dy.available_at, dy.is_amendment, "
        "(SELECT group_concat(s.text, char(10) || char(10) ORDER BY ss.part_order, s.section) "
        "FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.doc_id AND ss.series = sr.series) AS text, "
        "(SELECT sum(s.chars) + (count(*) - 1) * 2 "
        "FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.doc_id AND ss.series = sr.series) AS chars, "
        "dy.prev_period_end, dy.prev_doc_id, "
        "(SELECT group_concat(s.section, ',' ORDER BY ss.part_order, s.section) "
        "FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.prev_doc_id AND ss.series = sr.series) AS prev_sections, "
        "dy.prev_available_at, dy.prev_is_amendment, "
        "(SELECT group_concat(s.text, char(10) || char(10) ORDER BY ss.part_order, s.section) "
        "FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.prev_doc_id AND ss.series = sr.series) AS prev_text, "
        "(SELECT sum(s.chars) + (count(*) - 1) * 2 "
        "FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.prev_doc_id AND ss.series = sr.series) AS prev_chars "
        "FROM document_yoy dy "
        "JOIN (SELECT DISTINCT source, series FROM section_series) sr ON sr.source = dy.source "
        "WHERE EXISTS ("
        "SELECT 1 FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.doc_id AND ss.series = sr.series) "
        "AND EXISTS ("
        "SELECT 1 FROM latest_sections s JOIN section_series ss ON ss.source = s.source AND ss.section = s.section "
        "WHERE s.source = dy.source AND s.doc_id = dy.prev_doc_id AND ss.series = sr.series)"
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
    period_type: str | None = None
    period_end: date | None = None
    is_amendment: bool = False


@dataclass(frozen=True)
class DocumentMeta:
    source: Source
    doc_id: str
    code: str
    period_type: str | None
    period_end: date | None
    is_amendment: bool
    available_at: datetime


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
class LatestDocument:
    source: Source
    doc_id: str
    code: str
    doc_type: str
    available_at: datetime
    chars: int


@dataclass(frozen=True)
class Hit:
    source: Source
    doc_id: str
    code: str
    doc_type: str
    section: str
    available_at: datetime
    snippet: str


@dataclass(frozen=True)
class SectionPair:
    source: Source
    code: str
    series: str
    period_type: str
    period_end: date
    doc_id: str
    sections: tuple[str, ...]
    available_at: datetime
    is_amendment: bool
    text: str
    chars: int
    prev_period_end: date
    prev_doc_id: str
    prev_sections: tuple[str, ...]
    prev_available_at: datetime
    prev_is_amendment: bool
    prev_text: str
    prev_chars: int


def default_path() -> Path:
    return share_path("corpus") / "corpus.db"


def sha256(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def series_rows() -> list[dict[str, object]]:
    from app.corpus.edinet import SECTIONS, SECTION_SERIES
    from app.corpus.tanshin import WHOLE
    from app.corpus.tanshin_sections import SECTIONS as TANSHIN_SECTIONS

    seen: dict[str, int] = {}
    rows: list[dict[str, object]] = []
    for name in SECTIONS:
        series = SECTION_SERIES[name]
        order = seen.get(series, 0) + 1
        seen[series] = order
        rows.append({"source": Source.EDINET.value, "section": name, "series": series, "part_order": order})
    for name in (*TANSHIN_SECTIONS, WHOLE):
        rows.append({"source": Source.TDNET.value, "section": name, "series": name, "part_order": 1})
    return rows


def _sync_series(conn: Connection) -> None:
    conn.execute(SectionSeriesRow.__table__.delete())
    conn.execute(SectionSeriesRow.__table__.insert(), series_rows())


_write_locks: dict[Path, int] = {}


def _hold_write_lock(path: Path) -> None:
    import fcntl

    key = path.resolve()
    if key in _write_locks:
        return
    lock = os.open(f"{path}.lock", os.O_CREAT | os.O_WRONLY, 0o644)
    deadline = time.monotonic() + WRITE_LOCK_WAIT_SEC
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(lock)
                print(f"busy {path} はほかのジョブが書いている。今回は書かずに終わる", flush=True)
                raise SystemExit(0) from None
            time.sleep(WRITE_LOCK_POLL_SEC)
    _write_locks[key] = lock


def open_engine(path: Path | None = None) -> Engine:
    path = Path(path) if path is not None else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _hold_write_lock(path)
    url = f"sqlite:///{path}"
    engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for ddl in (*FTS_DDL, *VIEWS_DDL):
            conn.exec_driver_sql(ddl)
        _sync_series(conn)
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


def _to_date(value: date | str) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value[:10])


def _to_aware_dt(value: datetime | str) -> datetime:
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return _aware(dt)


def _doc_row(meta: DocumentMeta) -> dict[str, object]:
    if len(meta.code) != CODE_LENGTH:
        raise ValueError(f"code must be {CODE_LENGTH} characters: {meta.code!r}")
    if meta.period_type is not None and meta.period_type not in PERIOD_TYPES:
        raise ValueError(f"unknown period_type: {meta.period_type!r}")
    return {
        "source": meta.source.value,
        "doc_id": meta.doc_id,
        "code": meta.code,
        "period_type": meta.period_type,
        "period_end": meta.period_end,
        "is_amendment": bool(meta.is_amendment),
        "available_at": _jst_naive(meta.available_at),
    }


def _upsert_document_rows(conn: Connection, rows: Sequence[dict[str, object]]) -> int:
    if not rows:
        return 0
    stmt = sqlite_insert(DocumentRow)
    upsert = stmt.on_conflict_do_update(
        index_elements=[DocumentRow.source, DocumentRow.doc_id],
        set_={
            "code": stmt.excluded.code,
            "period_type": stmt.excluded.period_type,
            "period_end": stmt.excluded.period_end,
            "is_amendment": stmt.excluded.is_amendment,
            "available_at": stmt.excluded.available_at,
        },
    )
    conn.execute(upsert, rows)
    return len(rows)


def upsert_documents(engine: Engine, docs: Sequence[DocumentMeta]) -> int:
    rows = [_doc_row(d) for d in docs]
    with engine.begin() as conn:
        return _upsert_document_rows(conn, rows)


def add(engine: Engine, doc: Document) -> int:
    if len(doc.code) != CODE_LENGTH:
        raise ValueError(f"code must be {CODE_LENGTH} characters: {doc.code!r}")
    available_at = _jst_naive(doc.available_at)
    doc_meta = _doc_row(DocumentMeta(
        doc.source, doc.doc_id, doc.code, doc.period_type, doc.period_end, doc.is_amendment, doc.available_at,
    ))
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
        _upsert_document_rows(conn, (doc_meta,))
    return added


def extracted(engine: Engine, source: Source, extractor: str) -> set[str]:
    q = select(ExtractionRow.doc_id).where(ExtractionRow.source == source.value, ExtractionRow.extractor == extractor)
    with engine.connect() as conn:
        return set(conn.scalars(q))


def _latest():
    newest = aliased(SectionRow)
    return SectionRow.extractor == (
        select(newest.extractor)
        .where(newest.source == SectionRow.source, newest.doc_id == SectionRow.doc_id)
        .order_by(newest.id.desc()).limit(1).scalar_subquery()
    )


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


def document(doc_id: str, *, as_of: datetime | None = None, engine: Engine | None = None) -> list[Entry]:
    S = SectionRow
    engine = engine or read_engine()
    with engine.connect() as conn:
        q = (select(S.id, S.source, S.doc_id, S.code, S.doc_type, S.section, S.available_at, S.chars, S.sha256,
                    S.extractor)
             .where(S.source.in_([s.value for s in Source]), S.doc_id == doc_id, _latest()).order_by(S.id))
        if as_of is not None:
            q = q.where(visible_sql(S.available_at, _jst_naive(as_of)))
        return [Entry(r.id, Source(r.source), r.doc_id, r.code, r.doc_type, r.section, _aware(r.available_at),
                      r.chars, r.sha256, r.extractor) for r in conn.execute(q)]


def tdnet_section_names(engine: Engine, code: str) -> dict[str, tuple[str, ...]]:
    S = SectionRow
    q = select(S.source, S.doc_id, S.section).where(S.code == code, _latest()).order_by(S.id)
    names: dict[str, tuple[str, ...]] = {}
    with engine.connect() as conn:
        for r in conn.execute(q):
            names[r.doc_id] = names.get(r.doc_id, ()) + ((r.section,) if r.source == Source.TDNET else ())
    return names


def latest_documents(engine: Engine, source: Source, *, since: date | None = None) -> list[LatestDocument]:
    S = SectionRow
    q = (select(S.doc_id, S.code, S.doc_type, S.available_at,
                (func.sum(S.chars) + func.count() - 1).label("chars"))
         .where(S.source == source.value, _latest())
         .group_by(S.doc_id)
         .order_by(S.available_at.desc(), func.max(S.id).desc()))
    if since is not None:
        q = q.where(S.available_at >= datetime.combine(since, datetime.min.time()))
    with engine.connect() as conn:
        return [LatestDocument(source, r.doc_id, r.code, r.doc_type, _aware(r.available_at), r.chars)
                for r in conn.execute(q)]


def document_text(engine: Engine, doc: LatestDocument) -> str:
    S = SectionRow
    q = select(S.text).where(S.source == doc.source.value, S.doc_id == doc.doc_id, _latest()).order_by(S.id)
    with engine.connect() as conn:
        return "\n".join(conn.scalars(q))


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
        conds.append(visible_sql(S.available_at, _jst_naive(as_of)))
    q = (select(S.source, S.doc_id, S.code, S.doc_type, S.section, S.available_at, S.text)
         .where(and_(*conds)).order_by(S.available_at.desc(), S.id.desc()).limit(limit))
    engine = engine or read_engine()
    with engine.connect() as conn:
        return [Hit(Source(r.source), r.doc_id, r.code, r.doc_type, r.section, _aware(r.available_at),
                    _snippet(r.text, terms)) for r in conn.execute(q)]


def yoy(
    engine: Engine | None = None,
    *,
    source: Source | None = None,
    code: str | None = None,
    series: str | None = None,
    period_type: str | None = None,
    since: date | None = None,
    limit: int | None = None,
) -> list[SectionPair]:
    clauses: list[str] = []
    params: dict[str, object] = {}
    if source is not None:
        clauses.append("source = :source")
        params["source"] = source.value
    if code is not None:
        clauses.append("code = :code")
        params["code"] = code
    if series is not None:
        clauses.append("series = :series")
        params["series"] = series
    if period_type is not None:
        clauses.append("period_type = :period_type")
        params["period_type"] = period_type
    if since is not None:
        clauses.append("period_end >= :since")
        params["since"] = since.isoformat()
    sql = (
        "SELECT source, code, series, period_type, period_end, doc_id, sections, available_at, is_amendment, "
        "text, chars, prev_period_end, prev_doc_id, prev_sections, prev_available_at, prev_is_amendment, "
        "prev_text, prev_chars FROM section_yoy"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY period_end DESC, code ASC, series ASC"
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = limit
    engine = engine or read_engine()
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return [
        SectionPair(
            Source(r.source), r.code, r.series, r.period_type,
            _to_date(r.period_end), r.doc_id, tuple(r.sections.split(",")),
            _to_aware_dt(r.available_at), bool(r.is_amendment), r.text, r.chars,
            _to_date(r.prev_period_end), r.prev_doc_id, tuple(r.prev_sections.split(",")),
            _to_aware_dt(r.prev_available_at), bool(r.prev_is_amendment), r.prev_text, r.prev_chars,
        )
        for r in rows
    ]


def sizes(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            "sections": conn.scalar(select(func.count()).select_from(SectionRow)),
            "indexed": conn.exec_driver_sql("SELECT count(*) FROM sections_fts_docsize").scalar(),
        }
