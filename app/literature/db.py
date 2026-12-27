from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from functools import cache
from pathlib import Path

from sqlalchemy import Boolean, Column, Float, Index, Integer, LargeBinary, String, Text, create_engine, event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import declarative_base

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs, sqlite_readonly_engine
from app.models import JstDateTime, _one_of
from app.share_paths import share_path

JST = timezone(timedelta(hours=9))
Base = declarative_base()


class State(StrEnum):
    FOUND = "found"
    REJECTED = "rejected"
    BORDERLINE = "borderline"
    WANTED = "wanted"
    HAS_PDF = "has_pdf"
    NO_TEXT = "no_text"
    READY = "ready"


class Kind(StrEnum):
    ABSTRACT = "abstract"
    BODY = "body"
    REFERENCES = "references"


class IdKind(StrEnum):
    ARXIV = "arxiv"
    DOI = "doi"
    OPENALEX = "openalex"


class TextSource(StrEnum):
    ARXIV_HTML = "arxiv_html"
    PDF_AI = "pdf_ai"


class Lane(StrEnum):
    ARXIV = "arxiv"
    OPENALEX = "openalex"
    JALC = "jalc"
    JSTAGE = "jstage"
    JUDGE = "judge"
    CONVERT = "convert"
    RELATE = "relate"


class WorkRow(Base):
    __tablename__ = "works"
    work_id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(Text, nullable=False)
    authors = Column(Text, nullable=False, comment="著者名の JSON 配列")
    abstract = Column(Text, nullable=False, default="", comment="要旨。無ければ空")
    published = Column(String(10), nullable=False, comment="公開日。YYYY か YYYY-MM か YYYY-MM-DD")
    venue = Column(String(32), nullable=False, comment="config/literature/venues.json の key")
    landing_url = Column(Text, comment="公式ページ")
    pdf_url = Column(Text)
    title_key = Column(Text, comment="同じ論文を題名と筆頭著者でまとめるキー。題名が短ければ NULL")
    arxiv_version = Column(Integer)
    arxiv_updated_at = Column(JstDateTime, comment="arXiv での最後の更新")
    withdrawn = Column(Boolean, nullable=False, default=False)
    state = Column(_one_of(*(s.value for s in State), length=16), nullable=False)
    text_source = Column(_one_of(*(s.value for s in TextSource), length=16), comment="今の本文の作り方。本文が無ければ NULL")
    needs_review = Column(Boolean, nullable=False, default=False, comment="変換した本文に要確認の印")
    relevance = Column(Float, comment="最新の判定の確率")
    fail_reason = Column(Text, comment="今の状態で最後に失敗した理由。no_text では本文が無い理由")
    fail_count = Column(Integer, nullable=False, default=0, comment="今の状態で続けて失敗した回数")
    created_at = Column(JstDateTime, nullable=False)
    updated_at = Column(JstDateTime, nullable=False)
    __table_args__ = (
        Index("ix_works_state", "state", "published"),
        Index("ix_works_title_key", "title_key"),
        Index("ix_works_arxiv_updated_at", "arxiv_updated_at"),
    )


class WorkIdRow(Base):
    __tablename__ = "work_ids"
    kind = Column(_one_of(*(k.value for k in IdKind), length=16), primary_key=True)
    value = Column(String(256), primary_key=True)
    work_id = Column(Integer, nullable=False, index=True)


class JudgementRow(Base):
    __tablename__ = "judgements"
    id = Column(Integer, primary_key=True, autoincrement=True)
    work_id = Column(Integer, nullable=False)
    relevance = Column(Float, nullable=False)
    tags = Column(Text, nullable=False, comment='札の JSON。{"target": {"value": …, "confidence": …}, …}')
    question_set = Column(String(16), nullable=False, comment="質問の版")
    model = Column(String(64), nullable=False)
    created_at = Column(JstDateTime, nullable=False)
    __table_args__ = (
        Index("ix_judgements_work", "work_id", "id"),
        Index("ix_judgements_created_at", "created_at"),
    )


class SectionRow(Base):
    __tablename__ = "sections"
    id = Column(Integer, primary_key=True)
    work_id = Column(Integer, nullable=False)
    seq = Column(Integer, nullable=False, comment="0 は題名と要旨")
    title = Column(Text, nullable=False)
    kind = Column(_one_of(*(k.value for k in Kind), length=16), nullable=False)
    text = Column(Text, nullable=False)
    chars = Column(Integer, nullable=False)
    __table_args__ = (Index("uq_sections_work_seq", "work_id", "seq", unique=True),)


class RequestRow(Base):
    __tablename__ = "requests"
    kind = Column(_one_of(*(k.value for k in IdKind), length=16), primary_key=True)
    value = Column(String(256), primary_key=True)
    asked_at = Column(JstDateTime, nullable=False)
    fail_reason = Column(Text, comment="書誌を引けなかった理由。まだ引いていなければ NULL")


class JstageRow(Base):
    __tablename__ = "jstage"
    doi = Column(String(256), primary_key=True)
    asked_at = Column(JstDateTime, nullable=False, comment="最後に頼んだ時刻。PDF は、頼む直前に書く")
    times = Column(Integer, nullable=False, comment="頼んだ回数")
    received_at = Column(JstDateTime, comment="PDF を受け取った時刻。あれば二度と頼まない")
    fail_reason = Column(Text, comment="最後に取れなかった理由。received_at も NULL なら、返事を見届ける前に落ちた")


class CitationRow(Base):
    __tablename__ = "citations"
    work_id = Column(Integer, primary_key=True)
    cited_openalex = Column(String(32), primary_key=True, index=True)


class EmbeddingRow(Base):
    __tablename__ = "embeddings"
    work_id = Column(Integer, primary_key=True)
    model = Column(String(64), primary_key=True)
    vector = Column(LargeBinary, nullable=False, comment="float32 の並び")


class SimilarRow(Base):
    __tablename__ = "similar"
    work_id = Column(Integer, primary_key=True)
    other_id = Column(Integer, primary_key=True)
    cosine = Column(Float, nullable=False)


class BatchRow(Base):
    __tablename__ = "batches"
    batch_id = Column(String(128), primary_key=True)
    work_id = Column(Integer, primary_key=True)
    sent_at = Column(JstDateTime, nullable=False)
    status = Column(_one_of("sent", "done", "failed", length=16), nullable=False)


FTS_DDL = (
    (
        "CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5("
        "title, text, content='sections', content_rowid='id', tokenize='trigram')"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS sections_index_insert AFTER INSERT ON sections WHEN new.kind <> 'references' BEGIN "
        "INSERT INTO sections_fts(rowid, title, text) VALUES (new.id, new.title, new.text); END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS sections_index_delete AFTER DELETE ON sections WHEN old.kind <> 'references' BEGIN "
        "INSERT INTO sections_fts(sections_fts, rowid, title, text) VALUES ('delete', old.id, old.title, old.text); END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS sections_replace_only BEFORE UPDATE OF title, kind, text ON sections BEGIN "
        "SELECT RAISE(ABORT, 'sections は消して入れ直す'); END"
    ),
)


def db_path() -> Path:
    raw = (os.environ.get("LITERATURE_DB") or "").strip()
    return Path(raw) if raw else share_path("literature") / "literature.db"


def now_jst() -> datetime:
    return datetime.now(JST).replace(tzinfo=None)


def open_engine(path: Path | None = None) -> Engine:
    path = Path(path) if path is not None else db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{path}"
    engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    with writing(engine) as conn:
        Base.metadata.create_all(conn)
        for ddl in FTS_DDL:
            conn.exec_driver_sql(ddl)
    return engine


@contextmanager
def writing(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        yield conn
        conn.commit()


@cache
def _read_engine(path: Path) -> Engine:
    return sqlite_readonly_engine(path)


def read_engine(path: Path | None = None) -> Engine:
    path = Path(path) if path is not None else db_path()
    if not path.is_file():
        raise FileNotFoundError(f"literature.db が無い: {path}")
    return _read_engine(path)


def work_dir(engine: Engine, work_id: int) -> Path:
    opened = (engine.url.database or "").removeprefix("file:")
    return Path(opened).parent / str(int(work_id))


@contextmanager
def lane(name: Lane) -> Iterator[bool]:
    import fcntl

    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{path}.{name.value}.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
