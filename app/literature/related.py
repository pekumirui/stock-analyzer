from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import httpx
import numpy as np
from sqlalchemy import Select, and_, delete, exists, insert, select, tuple_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine, Row

from app.literature import embed, store
from app.literature.db import CitationRow, EmbeddingRow, IdKind, SimilarRow, State, WorkIdRow, WorkRow, writing
from app.literature.embed import Embedder
from app.literature.quota import DailyLimit
from app.literature.store import Work

SHOWN = (*store.LISTED, State.BORDERLINE)
NEAREST = 8
COSINE_FROM = 0.82
SAME_COSINE = 1e-5
ROWS_AT_ONCE = 1000
MAX_ERRORS = 3
Pair = tuple[int, int]


@dataclass
class Tally:
    embedded: int = 0
    changed: int = 0
    errors: int = 0
    stopped: str = ""


@dataclass(frozen=True)
class Group:
    works: tuple[Work, ...]
    total: int


@dataclass(frozen=True)
class Related:
    similar: Group
    cites: Group
    cited_by: Group


def _shown():
    return WorkRow.state.in_([s.value for s in SHOWN])


def _text(row: Row) -> str:
    return f"{row.title}\n\n{row.abstract}".strip()


def _without_vector(engine: Engine, limit: int) -> list[tuple[int, str]]:
    made = exists().where(EmbeddingRow.work_id == WorkRow.work_id, EmbeddingRow.model == embed.MODEL)
    q = (select(WorkRow.work_id, WorkRow.title, WorkRow.abstract).where(_shown(), ~made)
         .order_by(WorkRow.published.desc(), WorkRow.work_id.desc()))
    with engine.connect() as conn:
        return [(r.work_id, _text(r)) for r in conn.execute(q.limit(limit) if limit else q)]


def _save_vectors(engine: Engine, part: Sequence[tuple[int, str]], vectors: np.ndarray) -> int:
    with writing(engine) as conn:
        now = {r.work_id: _text(r) for r in conn.execute(
            select(WorkRow.work_id, WorkRow.title, WorkRow.abstract).where(WorkRow.work_id.in_([i for i, _ in part])))}
        rows = [{"work_id": i, "model": embed.MODEL, "vector": v.astype("<f4").tobytes()}
                for (i, text), v in zip(part, vectors, strict=True) if now.get(i) == text]
        if rows:
            conn.execute(sqlite_insert(EmbeddingRow).on_conflict_do_nothing(), rows)
    return len(rows)


def _embed(engine: Engine, embedder: Embedder, limit: int, tally: Tally) -> None:
    waiting = _without_vector(engine, limit)
    in_a_row = 0
    for start in range(0, len(waiting), embed.TEXTS_PER_REQUEST):
        part = waiting[start:start + embed.TEXTS_PER_REQUEST]
        try:
            vectors = embedder.vectors([text for _, text in part])
        except DailyLimit:
            tally.stopped = "daily_limit"
            return
        except (httpx.HTTPError, KeyError, ValueError) as e:
            print(f"relate error {type(e).__name__} {str(e)[:200]}", flush=True)
            tally.errors += 1
            in_a_row += 1
            if in_a_row >= MAX_ERRORS:
                tally.stopped = "errors"
                return
            continue
        in_a_row = 0
        tally.embedded += _save_vectors(engine, part, vectors)


def nearest(work_ids: np.ndarray, vectors: np.ndarray) -> dict[Pair, float]:
    out: dict[Pair, float] = {}
    count = min(NEAREST, len(work_ids) - 1)
    if count < 1:
        return out
    for start in range(0, len(work_ids), ROWS_AT_ONCE):
        scores = vectors[start:start + ROWS_AT_ONCE] @ vectors.T
        rows = np.arange(len(scores))
        scores[rows, start + rows] = -1.0
        top = np.argpartition(scores, -count, axis=1)[:, -count:]
        kept = np.take_along_axis(scores, top, axis=1)
        for row, column in zip(*np.nonzero(kept >= COSINE_FROM), strict=True):
            out[int(work_ids[start + row]), int(work_ids[top[row, column]])] = float(kept[row, column])
    return out


def _link(engine: Engine) -> int:
    with engine.connect() as conn:
        rows = conn.execute(select(EmbeddingRow.work_id, EmbeddingRow.vector)
                            .join(WorkRow, and_(WorkRow.work_id == EmbeddingRow.work_id, _shown()))
                            .where(EmbeddingRow.model == embed.MODEL).order_by(EmbeddingRow.work_id)).all()
        before = {(r.work_id, r.other_id): r.cosine for r in conn.execute(select(SimilarRow.__table__))}
    vectors = np.frombuffer(b"".join(r.vector for r in rows), dtype="<f4").reshape(len(rows), -1) if rows else np.empty((0, 1))
    after = nearest(np.array([r.work_id for r in rows]), vectors)
    gone = [pair for pair, cosine in before.items() if abs(after.get(pair, -1.0) - cosine) > SAME_COSINE]
    fresh = [pair for pair, cosine in after.items() if abs(before.get(pair, -1.0) - cosine) > SAME_COSINE]
    with writing(engine) as conn:
        for start in range(0, len(gone), ROWS_AT_ONCE):
            conn.execute(delete(SimilarRow).where(tuple_(SimilarRow.work_id, SimilarRow.other_id).in_(gone[start:start + ROWS_AT_ONCE])))
        if fresh:
            conn.execute(insert(SimilarRow), [{"work_id": a, "other_id": b, "cosine": after[a, b]} for a, b in fresh])
    return len({a for a, _ in (*gone, *fresh)})


def relate(engine: Engine, embedder: Embedder | None, limit: int = 0) -> Tally:
    tally = Tally()
    if embedder is not None:
        _embed(engine, embedder, limit, tally)
    tally.changed = _link(engine)
    return tally


def _group(conn: Connection, work_ids: Select, limit: int) -> Group:
    found = list(conn.scalars(work_ids))
    works = store.works(conn, found[:limit])
    return Group(tuple(works[i] for i in found[:limit]), len(found))


def related(engine: Engine, work_id: int, limit: int) -> Related:
    openalex = WorkIdRow.kind == IdKind.OPENALEX.value
    cited = select(WorkIdRow.work_id).where(openalex, WorkIdRow.value.in_(
        select(CitationRow.cited_openalex).where(CitationRow.work_id == work_id)))
    citing = select(CitationRow.work_id).where(CitationRow.cited_openalex.in_(
        select(WorkIdRow.value).where(openalex, WorkIdRow.work_id == work_id)))
    similar = (select(SimilarRow.other_id).join(WorkRow, WorkRow.work_id == SimilarRow.other_id)
               .where(SimilarRow.work_id == work_id, _shown()).order_by(SimilarRow.cosine.desc(), SimilarRow.other_id))
    cites, cited_by = (select(WorkRow.work_id).where(WorkRow.work_id.in_(ids), WorkRow.work_id != work_id, _shown())
                       .order_by(WorkRow.published.desc(), WorkRow.work_id.desc()) for ids in (cited, citing))
    with engine.connect() as conn:
        return Related(*(_group(conn, q, limit) for q in (similar, cites, cited_by)))
