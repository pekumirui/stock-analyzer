from __future__ import annotations

import filecmp
import gzip
import hashlib
import json
import os
import re
import shutil
import tempfile
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import batched
from pathlib import Path

from sqlalchemy import and_, delete, exists, func, insert, or_, select, text, tuple_, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine, Row
from sqlalchemy.orm import aliased

from app.fts import split_query
from app.literature import venues
from app.literature.db import (
    BatchRow, CitationRow, EmbeddingRow, IdKind, JudgementRow, Kind, SectionRow, SimilarRow, State, TextSource,
    WorkIdRow, WorkRow, now_jst, work_dir, writing,
)
from app.literature.markdown import FIGURE_AWAITED, Section, awaited_figures, settle_figures

WANTED_FROM = 0.5
WANTED_BY_TITLE_FROM = 0.7
BORDERLINE_FROM = 0.15
TAG_CONFIDENCE = 0.6
MAX_FAILURES = 3
RETRY_AFTER = timedelta(hours=20)
TITLE_KEY_CHARS = 25
SNIPPET_CHARS = 60
ORIGINAL_PDF = "original.pdf"
SOURCE_HTML = "source.html.gz"
FIGURES = "figures"
FIGURE_BOX = ".figures-"
FIGURE_NAME = re.compile(r"f\d{2,3}\.(?:png|jpg|gif|svg|webp)")
ARXIV_DOI = "10.48550/arxiv."
NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})
PROGRESS = (State.FOUND, State.REJECTED, State.BORDERLINE, State.NO_TEXT, State.WANTED, State.HAS_PDF, State.READY)
REFETCHED = (State.READY, State.HAS_PDF, State.NO_TEXT)
WITHOUT_TEXT = (State.HAS_PDF, State.NO_TEXT)
PDF_TAKEN = (State.BORDERLINE, State.WANTED, State.HAS_PDF, State.NO_TEXT, State.READY)
LISTED = (State.READY, State.HAS_PDF, State.WANTED, State.NO_TEXT)
JUDGED_AGAIN = (State.REJECTED, State.BORDERLINE)
RELEVANT = (State.WANTED, State.HAS_PDF, State.NO_TEXT, State.READY)
NOTHING_TO_FETCH = "自動で取れる本文が無い"
JSTAGE_FAILED = "J-STAGE から取れない"
UNLISTED = (State.FOUND, *JUDGED_AGAIN)


@dataclass(frozen=True)
class Record:
    ids: Mapping[IdKind, str]
    title: str
    authors: tuple[str, ...]
    abstract: str
    published: str
    venue: str
    landing_url: str | None = None
    pdf_url: str | None = None
    arxiv_version: int | None = None
    arxiv_updated_at: datetime | None = None
    withdrawn: bool = False
    text_available: bool = False


@dataclass(frozen=True)
class Tag:
    value: str
    confidence: float


@dataclass(frozen=True)
class Work:
    work_id: int
    title: str
    authors: tuple[str, ...]
    abstract: str
    published: str
    venue: str
    venue_name: str
    landing_url: str | None
    pdf_url: str | None
    arxiv_version: int | None
    withdrawn: bool
    state: State
    text_source: TextSource | None
    needs_review: bool
    relevance: float | None
    fail_reason: str | None
    created_at: datetime
    tags: Mapping[str, str]


@dataclass(frozen=True)
class Heading:
    seq: int
    title: str
    kind: Kind
    chars: int


@dataclass(frozen=True)
class WorkDetail:
    work: Work
    ids: Mapping[IdKind, tuple[str, ...]]
    toc: tuple[Heading, ...]
    has_original_pdf: bool
    awaited_figures: int


@dataclass(frozen=True)
class Hit:
    work: Work
    seq: int
    section: str
    snippet: str
    matches: int


@dataclass(frozen=True)
class Page:
    hits: tuple[Hit, ...]
    total: int


@dataclass(frozen=True)
class Found:
    work_id: int
    seq: int
    matches: int
    published: str
    venue: str
    has_text: bool
    relevance: float | None
    created_at: datetime
    tags: Mapping[str, str]


@dataclass(frozen=True)
class Added:
    work_id: int
    created: bool = False
    renewed: bool = False


@dataclass(frozen=True)
class Pending:
    work_id: int
    title: str
    abstract: str
    updated_at: datetime
    arxiv: str | None = None
    arxiv_version: int | None = None
    withdrawn: bool = False
    openalex: tuple[str, ...] = ()
    published: str = ""
    listed: bool = False


@dataclass(frozen=True)
class AwaitedFigures:
    work_id: int
    urls: tuple[str, ...]
    fail_count: int
    updated_at: datetime
    box: Path


@dataclass(frozen=True)
class WaitingPdf:
    data: bytes
    updated_at: datetime


@dataclass(frozen=True)
class OpenBatch:
    batch_id: str
    sent_at: datetime
    work_ids: tuple[int, ...]


@dataclass
class Changes:
    values: dict[str, object] = field(default_factory=dict)

    def set(self, row: Row, name: str, value: object) -> bool:
        if value == getattr(row, name):
            return False
        self.values[name] = value
        return True


def normal_ids(ids: Mapping[IdKind, str]) -> dict[IdKind, str]:
    out: dict[IdKind, str] = {}
    for kind, raw in ids.items():
        value = raw.strip().lower() if kind is not IdKind.OPENALEX else raw.strip().rsplit("/", 1)[-1].upper()
        if kind is IdKind.DOI:
            value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", "", value)
            if value.startswith(ARXIV_DOI):
                kind, value = IdKind.ARXIV, value.removeprefix(ARXIV_DOI)
        if kind is IdKind.ARXIV:
            value = re.sub(r"v\d+$", "", value.removeprefix("arxiv:"))
        if value:
            out[kind] = value
    return out


def _folded(value: str) -> str:
    plain = unicodedata.normalize("NFKD", value).casefold()
    return "".join(c for c in plain if c.isalnum())


def _surname(author: str) -> str:
    if re.search(r"[぀-ヿ㐀-鿿가-힣]", author):
        return _folded(author.split()[0])
    if "," in author:
        return _folded(author.split(",", 1)[0])
    names = [n for n in map(_folded, author.split()) if n and n not in NAME_SUFFIXES]
    return names[-1] if names else ""


def title_key(title: str, authors: Sequence[str]) -> str | None:
    name = _folded(title)
    surname = _surname(authors[0]) if authors and authors[0].strip() else ""
    return f"{name}|{surname}" if len(name) >= TITLE_KEY_CHARS and surname else None


def _matching(conn: Connection, ids: Mapping[IdKind, str], key: str | None) -> list[int]:
    found = []
    for kind, value in ids.items():
        hit = conn.scalar(select(WorkIdRow.work_id).where(WorkIdRow.kind == kind.value, WorkIdRow.value == value))
        if hit is not None and hit not in found:
            found.append(hit)
    if found or key is None:
        return found
    same = select(WorkRow.work_id).where(WorkRow.title_key == key).order_by(WorkRow.work_id)
    if IdKind.ARXIV in ids:
        same = same.where(~exists().where(WorkIdRow.work_id == WorkRow.work_id, WorkIdRow.kind == IdKind.ARXIV.value))
    return list(conn.scalars(same.limit(1)))


def _abstract_section(conn: Connection, work_id: int, title: str, abstract: str) -> None:
    conn.execute(delete(SectionRow).where(SectionRow.work_id == work_id, SectionRow.seq == 0))
    conn.execute(insert(SectionRow).values(
        work_id=work_id, seq=0, title=title, kind=Kind.ABSTRACT.value, text=abstract, chars=len(abstract)))


def _row(conn: Connection, work_id: int) -> Row:
    return conn.execute(select(WorkRow.__table__).where(WorkRow.work_id == work_id)).one()


def _current(conn: Connection, work_id: int, unchanged_since: datetime | None) -> Row | None:
    row = conn.execute(select(WorkRow.__table__).where(WorkRow.work_id == work_id)).one_or_none()
    return row if row is not None and unchanged_since in (None, row.updated_at) else None


def _join(conn: Connection, engine: Engine, work_ids: list[int]) -> int:
    rows = sorted((_row(conn, i) for i in work_ids), key=lambda r: (-PROGRESS.index(State(r.state)), r.work_id))
    keep = rows[0].work_id
    for drop in (r.work_id for r in rows[1:]):
        for table in (WorkIdRow, JudgementRow):
            conn.execute(update(table).where(table.work_id == drop).values(work_id=keep))
        for table in (CitationRow, BatchRow):
            conn.execute(update(table).prefix_with("OR IGNORE").where(table.work_id == drop).values(work_id=keep))
        for table in (CitationRow, BatchRow, SectionRow, EmbeddingRow, SimilarRow):
            conn.execute(delete(table).where(table.work_id == drop))
        conn.execute(delete(SimilarRow).where(SimilarRow.other_id == drop))
        conn.execute(delete(WorkRow).where(WorkRow.work_id == drop))
        old, new = work_dir(engine, drop) / ORIGINAL_PDF, work_dir(engine, keep) / ORIGINAL_PDF
        if old.is_file() and not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(old, new)
    return keep


def _create(conn: Connection, record: Record, key: str | None) -> int:
    now = now_jst()
    work_id = conn.execute(insert(WorkRow).values(
        title=record.title, authors=json.dumps(record.authors, ensure_ascii=False), abstract=record.abstract,
        published=record.published, venue=record.venue, landing_url=record.landing_url, pdf_url=record.pdf_url,
        title_key=key, arxiv_version=record.arxiv_version, arxiv_updated_at=record.arxiv_updated_at,
        withdrawn=record.withdrawn, state=State.FOUND.value, created_at=now, updated_at=now,
    )).inserted_primary_key[0]
    _abstract_section(conn, work_id, record.title, record.abstract)
    return work_id


def _renew(conn: Connection, work_id: int, record: Record) -> bool:
    row = _row(conn, work_id)
    changes = Changes()
    leads = venues.rank(record.venue) <= venues.rank(row.venue)
    if leads:
        changes.set(row, "title", record.title)
        changes.set(row, "authors", json.dumps(record.authors, ensure_ascii=False))
        changes.set(row, "published", record.published)
        changes.set(row, "venue", record.venue)
        changes.set(row, "title_key", title_key(record.title, record.authors))
    if record.abstract and (leads or not row.abstract):
        changes.set(row, "abstract", record.abstract)
    for name in ("landing_url", "pdf_url"):
        value = getattr(record, name)
        if value and (leads or not getattr(row, name)):
            changes.set(row, name, value)
    state = State(row.state)
    reworded = bool({"title", "abstract"} & set(changes.values))
    if reworded and state in JUDGED_AGAIN:
        changes.values |= {"state": State.FOUND.value, "fail_count": 0, "fail_reason": None}
    renewed = False
    if record.arxiv_version is not None and record.arxiv_version >= (row.arxiv_version or 0):
        renewed = changes.set(row, "arxiv_version", record.arxiv_version)
        changes.set(row, "arxiv_updated_at", record.arxiv_updated_at)
        changes.set(row, "withdrawn", record.withdrawn)
        replaceable = REFETCHED if row.arxiv_version is not None else WITHOUT_TEXT
        if renewed and not record.withdrawn and state in replaceable:
            changes.values |= {"state": State.WANTED.value, "fail_count": 0, "fail_reason": None}
    no_source = (row.fail_reason or "").startswith((NOTHING_TO_FETCH, JSTAGE_FAILED))
    if record.text_available and state is State.NO_TEXT and no_source:
        changes.values |= {"state": State.WANTED.value, "fail_count": 0, "fail_reason": None}
    if changes.values:
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(**changes.values, updated_at=now_jst()))
    if reworded:
        conn.execute(delete(EmbeddingRow).where(EmbeddingRow.work_id == work_id))
        _abstract_section(conn, work_id, str(changes.values.get("title", row.title)),
                          str(changes.values.get("abstract", row.abstract)))
    return renewed


def _list(conn: Connection, work_id: int) -> State:
    state = State(_row(conn, work_id).state)
    if state in UNLISTED:
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(
            state=State.WANTED.value, fail_count=0, fail_reason=None, updated_at=now_jst()))
    return state


def put_record(engine: Engine, record: Record, *, asked: bool = False) -> Added:
    ids = normal_ids(record.ids)
    if not ids or not record.title.strip():
        raise ValueError(f"番号か題名が無い: {record.ids} {record.title!r}")
    key = title_key(record.title, record.authors)
    with writing(engine) as conn:
        same = _matching(conn, ids, key)
        if same:
            work_id = same[0] if len(same) == 1 else _join(conn, engine, same)
            added = Added(work_id, renewed=_renew(conn, work_id, record))
        else:
            added = Added(_create(conn, record, key), created=True)
        for kind, value in ids.items():
            conn.execute(sqlite_insert(WorkIdRow).values(kind=kind.value, value=value, work_id=added.work_id)
                         .on_conflict_do_nothing())
        if asked:
            _list(conn, added.work_id)
    return added


def list_anyway(engine: Engine, kind: IdKind, value: str) -> tuple[int, State] | None:
    with writing(engine) as conn:
        work_id = _work_id_of(conn, kind, value)
        return None if work_id is None else (work_id, _list(conn, work_id))


def last_arxiv_update(engine: Engine) -> datetime | None:
    with engine.connect() as conn:
        return conn.scalar(select(func.max(WorkRow.arxiv_updated_at)))


def awaiting_judgement(engine: Engine, question_set: str, model: str, limit: int = 0) -> list[Pending]:
    judged = exists().where(JudgementRow.work_id == WorkRow.work_id, JudgementRow.question_set == question_set,
                            JudgementRow.model == model)
    ever_judged = exists().where(JudgementRow.work_id == WorkRow.work_id)
    listed = WorkRow.state.in_([s.value for s in LISTED])
    q = (select(WorkRow.work_id, WorkRow.title, WorkRow.abstract, WorkRow.updated_at, listed.label("listed"))
         .where(or_(WorkRow.state == State.FOUND.value, and_(listed, ~ever_judged),
                    and_(WorkRow.state.in_([s.value for s in JUDGED_AGAIN]), ~judged,
                         WorkRow.fail_count < MAX_FAILURES)))
         .order_by(WorkRow.state != State.FOUND.value, WorkRow.fail_count, WorkRow.published.desc(), WorkRow.work_id.desc()))
    with engine.connect() as conn:
        return [Pending(r.work_id, r.title, r.abstract, r.updated_at, listed=bool(r.listed)) for r in conn.execute(q.limit(limit) if limit else q)]


def _may_be_tried():
    return or_(WorkRow.fail_count == 0, WorkRow.updated_at < now_jst() - RETRY_AFTER)


def awaiting_text(engine: Engine, limit: int = 0, *, on_arxiv: bool = True) -> list[Pending]:
    has_number = exists().where(WorkIdRow.work_id == WorkRow.work_id, WorkIdRow.kind == IdKind.ARXIV.value)
    q = (select(WorkRow.work_id, WorkRow.title, WorkRow.abstract, WorkRow.updated_at, WorkRow.arxiv_version, WorkRow.withdrawn)
         .where(WorkRow.state == State.WANTED.value, has_number if on_arxiv else ~has_number, _may_be_tried())
         .order_by(WorkRow.fail_count, WorkRow.published.desc(), WorkRow.work_id.desc()))
    with engine.connect() as conn:
        rows = conn.execute(q.limit(limit) if limit else q).all()
        numbers = _numbers(conn, State.WANTED)
    return [Pending(r.work_id, r.title, r.abstract, r.updated_at, max(numbers[r.work_id].get(IdKind.ARXIV, ()), default=None),
                    r.arxiv_version, r.withdrawn, numbers[r.work_id].get(IdKind.OPENALEX, ())) for r in rows]


def _numbers(conn: Connection, *states: State) -> dict[int, dict[IdKind, tuple[str, ...]]]:
    q = (select(WorkIdRow.work_id, WorkIdRow.kind, WorkIdRow.value).join(WorkRow, WorkRow.work_id == WorkIdRow.work_id)
         .where(WorkRow.state.in_([s.value for s in states])).order_by(WorkIdRow.work_id, WorkIdRow.kind, WorkIdRow.value))
    out: dict[int, dict[IdKind, tuple[str, ...]]] = {}
    for r in conn.execute(q):
        ids = out.setdefault(r.work_id, {})
        ids[IdKind(r.kind)] = (*ids.get(IdKind(r.kind), ()), r.value)
    return out


def relevant_numbers(engine: Engine) -> dict[int, dict[IdKind, tuple[str, ...]]]:
    with engine.connect() as conn:
        return _numbers(conn, *RELEVANT)


def save_citations(engine: Engine, work_id: int, cited: Iterable[str]) -> None:
    rows = [{"work_id": work_id, "cited_openalex": c} for c in sorted(set(cited))]
    with writing(engine) as conn:
        conn.execute(delete(CitationRow).where(CitationRow.work_id == work_id))
        if rows and _current(conn, work_id, None) is not None:
            conn.execute(insert(CitationRow), rows)


def often_cited(engine: Engine, citing_from: str, *, share: float, at_least: int) -> list[str]:
    citing = and_(WorkRow.work_id == CitationRow.work_id, WorkRow.state.in_([s.value for s in RELEVANT]), WorkRow.published >= citing_from)
    known = select(WorkIdRow.value).where(WorkIdRow.kind == IdKind.OPENALEX.value)
    with engine.connect() as conn:
        papers = conn.scalar(select(func.count(CitationRow.work_id.distinct())).join(WorkRow, citing))
        return list(conn.scalars(
            select(CitationRow.cited_openalex).join(WorkRow, citing).where(CitationRow.cited_openalex.not_in(known))
            .group_by(CitationRow.cited_openalex).having(func.count() >= max(at_least, papers * share))
            .order_by(CitationRow.cited_openalex)))


def awaiting_conversion(engine: Engine, limit: int = 0) -> list[Pending]:
    sent = exists().where(BatchRow.work_id == WorkRow.work_id, BatchRow.status == "sent")
    q = (select(WorkRow.work_id, WorkRow.title, WorkRow.abstract, WorkRow.updated_at, WorkRow.published)
         .where(WorkRow.state == State.HAS_PDF.value, WorkRow.fail_count < MAX_FAILURES, ~sent)
         .order_by(WorkRow.fail_count, WorkRow.published.desc(), WorkRow.work_id.desc()))
    with engine.connect() as conn:
        return [Pending(r.work_id, r.title, r.abstract, r.updated_at, published=r.published)
                for r in conn.execute(q.limit(limit) if limit else q)]


def waiting_pdf(engine: Engine, work_id: int) -> WaitingPdf | None:
    with engine.connect() as conn:
        updated_at = conn.scalar(select(WorkRow.updated_at).where(
            WorkRow.work_id == work_id, WorkRow.state == State.HAS_PDF.value))
    path = work_dir(engine, work_id) / ORIGINAL_PDF
    return WaitingPdf(path.read_bytes(), updated_at) if updated_at is not None and path.is_file() else None


def batch_sent(engine: Engine, batch_id: str, work_ids: Sequence[int]) -> None:
    now = now_jst()
    with writing(engine) as conn:
        conn.execute(insert(BatchRow), [
            {"batch_id": batch_id, "work_id": i, "sent_at": now, "status": "sent"} for i in work_ids])


def batch_unsent(engine: Engine, batch_id: str) -> None:
    with writing(engine) as conn:
        conn.execute(delete(BatchRow).where(BatchRow.batch_id == batch_id))


def batch_named(engine: Engine, intent: str, batch_id: str) -> None:
    with writing(engine) as conn:
        conn.execute(update(BatchRow).where(BatchRow.batch_id == intent).values(batch_id=batch_id))


def batch_received(engine: Engine, batch_id: str, work_id: int, *, saved: bool) -> None:
    with writing(engine) as conn:
        conn.execute(update(BatchRow).where(BatchRow.batch_id == batch_id, BatchRow.work_id == work_id).values(
            status="done" if saved else "failed"))


def batch_ids(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.scalars(select(BatchRow.batch_id).distinct()))


def open_batches(engine: Engine) -> list[OpenBatch]:
    q = select(BatchRow.batch_id, BatchRow.work_id, BatchRow.sent_at).where(BatchRow.status == "sent").order_by(
        BatchRow.sent_at, BatchRow.batch_id, BatchRow.work_id)
    found: dict[str, list[Row]] = {}
    with engine.connect() as conn:
        for r in conn.execute(q):
            found.setdefault(r.batch_id, []).append(r)
    return [OpenBatch(name, rows[0].sent_at, tuple(r.work_id for r in rows)) for name, rows in found.items()]


def judged_state(relevance: float, abstract: str) -> State:
    if relevance < BORDERLINE_FROM:
        return State.REJECTED
    return State.WANTED if relevance >= (WANTED_FROM if abstract.strip() else WANTED_BY_TITLE_FROM) else State.BORDERLINE


def settle_borderline(engine: Engine) -> int:
    with writing(engine) as conn:
        rows = conn.execute(select(WorkRow.work_id, WorkRow.relevance, WorkRow.abstract).where(
            WorkRow.state == State.BORDERLINE.value, WorkRow.relevance.is_not(None))).all()
        wanted = [r.work_id for r in rows if judged_state(r.relevance, r.abstract) is State.WANTED]
        for some in batched(wanted, 500):
            conn.execute(update(WorkRow).where(WorkRow.work_id.in_(some)).values(
                state=State.WANTED.value, fail_count=0, fail_reason=None, updated_at=now_jst()))
    return len(wanted)


def save_judgement(engine: Engine, work_id: int, relevance: float, tags: Mapping[str, Tag], *,
                   question_set: str, model: str, asked: tuple[str, str] | None = None) -> State | None:
    body = json.dumps({k: {"value": t.value, "confidence": t.confidence} for k, t in tags.items()},
                      ensure_ascii=False, sort_keys=True)
    with writing(engine) as conn:
        row = _current(conn, work_id, None)
        if row is None or asked not in (None, (row.title, row.abstract)):
            return None
        conn.execute(insert(JudgementRow).values(
            work_id=work_id, relevance=relevance, tags=body, question_set=question_set, model=model, created_at=now_jst()))
        values: dict[str, object] = {"relevance": relevance, "updated_at": now_jst()}
        state = State(row.state)
        if state is State.FOUND or state in JUDGED_AGAIN:
            state = judged_state(relevance, row.abstract)
            values |= {"state": state.value, "fail_count": 0, "fail_reason": None}
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(**values))
    return state


def judgements_since(engine: Engine, since: datetime) -> int:
    with engine.connect() as conn:
        return conn.scalar(select(func.count()).select_from(JudgementRow).where(JudgementRow.created_at >= since))


def record_failure(engine: Engine, work_id: int, reason: str, *, give_up: State,
                   unchanged_since: datetime | None = None) -> State | None:
    with writing(engine) as conn:
        row = _current(conn, work_id, unchanged_since)
        if row is None:
            return None
        count = row.fail_count + 1
        state = give_up if count >= MAX_FAILURES else State(row.state)
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(
            fail_count=count, fail_reason=reason[:500], state=state.value, updated_at=now_jst()))
    return state


def mark_no_text(engine: Engine, work_id: int, reason: str, *, unchanged_since: datetime | None = None) -> State | None:
    with writing(engine) as conn:
        row = _current(conn, work_id, unchanged_since)
        if row is None or State(row.state) not in (State.WANTED, State.NO_TEXT):
            return None
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(
            state=State.NO_TEXT.value, fail_reason=reason[:500], updated_at=now_jst()))
    return State.NO_TEXT


def write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def attach_pdf(engine: Engine, work_id: int, data: bytes, *, unchanged_since: datetime | None = None) -> State | None:
    handle, name = tempfile.mkstemp(prefix=".pdf-", suffix=".part", dir=work_dir(engine, work_id).parent)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        return place_pdf(engine, work_id, Path(name), unchanged_since=unchanged_since)
    finally:
        Path(name).unlink(missing_ok=True)


def place_pdf(engine: Engine, work_id: int, path: Path, *, unchanged_since: datetime | None = None) -> State | None:
    with path.open("rb") as f:
        if f.read(5) != b"%PDF-":
            raise ValueError("PDF ではない")
    original = work_dir(engine, work_id) / ORIGINAL_PDF
    with writing(engine) as conn:
        row = _current(conn, work_id, unchanged_since)
        if row is None:
            return None
        state = State(row.state)
        if state not in PDF_TAKEN:
            raise ValueError(f"{state.value} の論文には PDF を付けられない")
        made_from_pdf = state is State.HAS_PDF or state is State.READY and row.text_source == TextSource.PDF_AI.value
        if made_from_pdf and original.is_file() and filecmp.cmp(path, original, shallow=False):
            return state
        original.parent.mkdir(parents=True, exist_ok=True)
        path.chmod(0o644)
        os.replace(path, original)
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(
            state=State.HAS_PDF.value, fail_count=0, fail_reason=None, updated_at=now_jst()))
    return State.HAS_PDF


def _put_sections(conn: Connection, work_id: int, sections: Mapping[int, Section]) -> None:
    conn.execute(delete(SectionRow).where(SectionRow.work_id == work_id, SectionRow.seq.in_(sections)))
    conn.execute(insert(SectionRow), [
        {"work_id": work_id, "seq": seq, "title": s.title, "kind": s.kind, "text": s.text, "chars": len(s.text)}
        for seq, s in sections.items()
    ])


def save_text(engine: Engine, work_id: int, sections: Sequence[Section], source: TextSource, *, needs_review: bool = False,
              unchanged_since: datetime | None = None, source_html: bytes | None = None) -> bool:
    if not any(s.kind == Kind.BODY.value and s.text for s in sections):
        raise ValueError("本文が無い")
    with writing(engine) as conn:
        if _current(conn, work_id, unchanged_since) is None:
            return False
        conn.execute(update(WorkRow).where(WorkRow.work_id == work_id).values(
            state=State.READY.value, text_source=source.value, needs_review=needs_review, fail_count=0,
            fail_reason=None, updated_at=now_jst()))
        conn.execute(delete(SectionRow).where(SectionRow.work_id == work_id, SectionRow.seq > 0))
        _put_sections(conn, work_id, dict(enumerate(sections, start=1)))
        if source_html is not None:
            folder = work_dir(engine, work_id)
            write_file(folder / SOURCE_HTML, gzip.compress(source_html, mtime=0))
            for old in (folder / FIGURES, *folder.glob(f"{FIGURE_BOX}*")):
                shutil.rmtree(old, ignore_errors=True)
    return True


def _awaits_figures():
    return SectionRow.text.contains(FIGURE_AWAITED, autoescape=True)


def awaiting_figures(engine: Engine, limit: int = 0) -> list[int]:
    q = (select(WorkRow.work_id).where(WorkRow.state == State.READY.value, _may_be_tried(), WorkRow.work_id.in_(
            select(SectionRow.work_id).where(_awaits_figures())))
         .order_by(WorkRow.fail_count, WorkRow.published.desc(), WorkRow.work_id.desc()))
    with engine.connect() as conn:
        return list(conn.scalars(q.limit(limit) if limit else q))


def _awaiting_sections(conn: Connection, work_id: int) -> dict[int, Section]:
    q = (select(SectionRow.seq, SectionRow.title, SectionRow.kind, SectionRow.text)
         .where(SectionRow.work_id == work_id, SectionRow.seq > 0, _awaits_figures()).order_by(SectionRow.seq))
    return {r.seq: Section(r.title, r.kind, r.text) for r in conn.execute(q)}


def awaited(engine: Engine, work_id: int) -> AwaitedFigures | None:
    with engine.connect() as conn:
        row = _current(conn, work_id, None)
        urls = awaited_figures(_awaiting_sections(conn, work_id).values())
    if row is None or row.state != State.READY.value or not urls:
        return None
    box = work_dir(engine, work_id) / f"{FIGURE_BOX}{hashlib.sha256(chr(10).join(urls).encode()).hexdigest()[:16]}"
    return AwaitedFigures(work_id, urls, row.fail_count, row.updated_at, box)


def got_figures(wanted: AwaitedFigures) -> dict[int, Path]:
    files = wanted.box.iterdir() if wanted.box.is_dir() else ()
    return {int(p.stem[1:]): p for p in files if FIGURE_NAME.fullmatch(p.name)}


def keep_figure(wanted: AwaitedFigures, number: int, kind: str, data: bytes) -> None:
    write_file(wanted.box / f"f{number:02d}.{kind}", data)


def finish_figures(engine: Engine, wanted: AwaitedFigures) -> bool:
    got = got_figures(wanted)
    folder = wanted.box.parent / FIGURES
    with writing(engine) as conn:
        sections = _awaiting_sections(conn, wanted.work_id)
        same = awaited_figures(sections.values()) == wanted.urls
        if same:
            shutil.rmtree(folder, ignore_errors=True)
            if got:
                shutil.copytree(wanted.box, folder, copy_function=os.link, ignore=shutil.ignore_patterns(".*"))
            links = {wanted.urls[n - 1]: f"{FIGURES}/{path.name}" for n, path in got.items()}
            _put_sections(conn, wanted.work_id, {seq: settle_figures(s, links) for seq, s in sections.items()})
            conn.execute(update(WorkRow).where(WorkRow.work_id == wanted.work_id, WorkRow.state == State.READY.value)
                         .values(fail_count=0, fail_reason=None))
    for box in wanted.box.parent.glob(f"{FIGURE_BOX}*"):
        shutil.rmtree(box, ignore_errors=True)
    return same


def _latest_judgement():
    any_judgement = aliased(JudgementRow)
    return (select(func.max(any_judgement.id)).where(any_judgement.work_id == WorkRow.work_id)
            .correlate(WorkRow).scalar_subquery())


def _works():
    return (select(*(c for c in WorkRow.__table__.columns), JudgementRow.tags).select_from(WorkRow)
            .outerjoin(JudgementRow, JudgementRow.id == _latest_judgement()))


def _sure_tags(raw: str | None) -> dict[str, str]:
    return {k: t["value"] for k, t in json.loads(raw or "{}").items() if t["confidence"] >= TAG_CONFIDENCE}


def _work(row: Row) -> Work:
    venue = venues.venues().get(row.venue)
    return Work(
        row.work_id, row.title, tuple(json.loads(row.authors)), row.abstract, row.published, row.venue,
        venue.name if venue else row.venue, row.landing_url, row.pdf_url, row.arxiv_version, row.withdrawn,
        State(row.state), TextSource(row.text_source) if row.text_source else None, row.needs_review, row.relevance,
        row.fail_reason, row.created_at, _sure_tags(row.tags),
    )


def works(conn: Connection, work_ids: Sequence[int]) -> dict[int, Work]:
    return {r.work_id: _work(r) for r in conn.execute(_works().where(WorkRow.work_id.in_(work_ids)))}


def work(engine: Engine, work_id: int) -> WorkDetail | None:
    with engine.connect() as conn:
        row = conn.execute(_works().where(WorkRow.work_id == work_id)).one_or_none()
        if row is None:
            return None
        ids: dict[IdKind, tuple[str, ...]] = {}
        for r in conn.execute(select(WorkIdRow.kind, WorkIdRow.value).where(WorkIdRow.work_id == work_id)
                              .order_by(WorkIdRow.kind, WorkIdRow.value)):
            ids[IdKind(r.kind)] = (*ids.get(IdKind(r.kind), ()), r.value)
        toc = tuple(Heading(r.seq, r.title, Kind(r.kind), r.chars) for r in conn.execute(
            select(SectionRow.seq, SectionRow.title, SectionRow.kind, SectionRow.chars)
            .where(SectionRow.work_id == work_id).order_by(SectionRow.seq)))
        awaited_count = len(awaited_figures(_awaiting_sections(conn, work_id).values()))
    return WorkDetail(_work(row), ids, toc, (work_dir(engine, work_id) / ORIGINAL_PDF).is_file(), awaited_count)


def _work_id_of(conn: Connection, kind: IdKind, value: str) -> int | None:
    for k, v in normal_ids({kind: value}).items():
        return conn.scalar(select(WorkIdRow.work_id).where(WorkIdRow.kind == k.value, WorkIdRow.value == v))
    return None


def work_id_of(engine: Engine, kind: IdKind, value: str) -> int | None:
    with engine.connect() as conn:
        return _work_id_of(conn, kind, value)


def section(engine: Engine, work_id: int, seq: int) -> Section | None:
    with engine.connect() as conn:
        row = conn.execute(select(SectionRow.title, SectionRow.kind, SectionRow.text)
                           .where(SectionRow.work_id == work_id, SectionRow.seq == seq)).one_or_none()
    return Section(row.title, row.kind, row.text) if row else None


def figure_path(engine: Engine, work_id: int, name: str) -> Path | None:
    if not FIGURE_NAME.fullmatch(name):
        return None
    path = work_dir(engine, work_id) / FIGURES / name
    return path if path.is_file() else None


def _snippet(body: str, terms: Sequence[str]) -> str:
    folded = body.lower()
    at = min((i for i in (folded.find(t.lower()) for t in terms) if i >= 0), default=0)
    start, end = max(0, at - SNIPPET_CHARS), at + SNIPPET_CHARS * 2
    return ("…" if start else "") + body[start:end].replace("\n", " ") + ("…" if end < len(body) else "")


def _word_conditions(query: str, *, abstract_only: bool = False) -> list:
    S = SectionRow
    conds: list = []
    match, short_terms = split_query(query)
    if match:
        conds.append(text("+sections.id IN (SELECT rowid FROM sections_fts WHERE sections_fts MATCH :match)")
                     .bindparams(match=match))
    elif short_terms:
        conds.append(S.kind != Kind.REFERENCES.value)
    if short_terms:
        conds += [or_(S.title.contains(t, autoescape=True), S.text.contains(t, autoescape=True)) for t in short_terms]
    if abstract_only or not (match or short_terms):
        conds.append(S.seq == 0)
    return conds


def found(engine: Engine, query: str, states: Sequence[State], *, abstract_only: bool = False) -> list[Found]:
    S, W = SectionRow, WorkRow
    q = (select(S.work_id, func.min(S.seq).label("seq"), func.count().label("matches"), W.published, W.venue,
                W.text_source.is_not(None).label("has_text"), W.relevance, W.created_at, JudgementRow.tags)
         .select_from(S).join(W, W.work_id == S.work_id).outerjoin(JudgementRow, JudgementRow.id == _latest_judgement())
         .where(W.state.in_([s.value for s in states]), *_word_conditions(query, abstract_only=abstract_only))
         .group_by(S.work_id))
    with engine.connect() as conn:
        return [Found(r.work_id, r.seq, r.matches, r.published, r.venue, bool(r.has_text), r.relevance, r.created_at,
                      _sure_tags(r.tags)) for r in conn.execute(q)]


def hits(engine: Engine, page: Sequence[Found], query: str) -> tuple[Hit, ...]:
    S = SectionRow
    q = (_works().add_columns(S.title.label("section"), S.text).join(S, S.work_id == WorkRow.work_id)
         .where(tuple_(S.work_id, S.seq).in_([(f.work_id, f.seq) for f in page])))
    with engine.connect() as conn:
        rows = {r.work_id: r for r in conn.execute(q)}
    terms = query.split()
    return tuple(Hit(_work(r), f.seq, r.section, _snippet(r.text, terms), f.matches)
                 for f in page if (r := rows.get(f.work_id)) is not None)


def search(engine: Engine, query: str = "", *, states: Sequence[State] = LISTED,
           venue: str | None = None, year: int | None = None, tags: Mapping[str, str] | None = None,
           limit: int = 50, offset: int = 0) -> Page:
    S, W = SectionRow, WorkRow
    conds = [S.work_id == W.work_id, W.state.in_([s.value for s in states]), *_word_conditions(query)]
    if venue is not None:
        conds.append(W.venue == venue)
    if year is not None:
        conds.append(W.published.like(f"{year:04d}%"))
    if tags:
        latest = (select(JudgementRow.tags).where(JudgementRow.id == _latest_judgement())
                  .correlate(WorkRow).scalar_subquery())
        for name, value in tags.items():
            if not name.isidentifier():
                raise ValueError(f"札の名前が正しくない: {name!r}")
            conds += [func.json_extract(latest, f"$.{name}.value") == value,
                      func.json_extract(latest, f"$.{name}.confidence") >= TAG_CONFIDENCE]
    hits = (select(S.work_id, func.min(S.seq).label("seq"), func.count().label("matches"))
            .select_from(S).join(W, W.work_id == S.work_id).where(and_(*conds)).group_by(S.work_id).subquery())
    q = (_works().add_columns(hits.c.seq, hits.c.matches, S.title.label("section"), S.text)
         .join(hits, hits.c.work_id == W.work_id)
         .join(S, and_(S.work_id == hits.c.work_id, S.seq == hits.c.seq))
         .order_by(W.published.desc(), W.work_id.desc()).limit(limit).offset(offset))
    with engine.connect() as conn:
        total = conn.scalar(select(func.count()).select_from(hits))
        rows = conn.execute(q).all()
    return Page(tuple(Hit(_work(r), r.seq, r.section, _snippet(r.text, query.split()), r.matches) for r in rows), total)


def counts(engine: Engine) -> dict[State, int]:
    with engine.connect() as conn:
        found = {r.state: r.n for r in conn.execute(select(WorkRow.state, func.count().label("n")).group_by(WorkRow.state))}
    return {s: found.get(s.value, 0) for s in State}
