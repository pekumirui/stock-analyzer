from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine

from app.literature import store
from app.literature.db import IdKind, RequestRow, now_jst
from app.literature.store import Record

ARXIV_NUMBER = re.compile(r"\d{4}\.\d{4,5}|[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7}")
DOI = re.compile(r"10\.\d{4,9}/[^\s,|]+")
ARXIV_PAGE = re.compile(r"^https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/", re.I)
LookUp = Callable[[Sequence[str]], list[Record]]
Number = tuple[IdKind, str]


class NotANumber(ValueError):
    pass


class Outcome(StrEnum):
    QUEUED = "queued"
    LISTED = "listed"
    ALREADY = "already"


@dataclass(frozen=True)
class Asked:
    outcome: Outcome
    number: Number
    work_id: int | None = None
    last_failure: str | None = None


@dataclass(frozen=True)
class Tally:
    added: int
    unknown: int


def parse(raw: str) -> Number:
    value = ARXIV_PAGE.sub("", raw.strip()).removesuffix(".pdf")
    doi = re.match(r"(?:https?://(?:dx\.)?doi\.org/|doi:)?10\.\d{4,9}/", value, re.I)
    ((kind, number),) = (store.normal_ids({IdKind.DOI if doi else IdKind.ARXIV: value}) or {IdKind.ARXIV: ""}).items()
    if not (ARXIV_NUMBER if kind is IdKind.ARXIV else DOI).fullmatch(number):
        raise NotANumber("arXiv の番号（2505.15155 など）でも DOI でもない")
    return kind, number


def ask(engine: Engine, number: Number) -> Asked:
    kind, value = number
    work_id = store.work_id_of(engine, kind, value)
    if work_id is not None:
        with engine.connect() as conn:
            listed = store.works(conn, [work_id])[work_id].state not in store.UNLISTED
        store.list_anyway(engine, work_id)
        return Asked(Outcome.ALREADY if listed else Outcome.LISTED, number, work_id)
    with engine.begin() as conn:
        failure = conn.scalar(select(RequestRow.fail_reason).where(RequestRow.kind == kind.value, RequestRow.value == value))
        conn.execute(sqlite_insert(RequestRow).values(kind=kind.value, value=value, asked_at=now_jst())
                     .on_conflict_do_update(index_elements=["kind", "value"], set_={"fail_reason": None}))
    return Asked(Outcome.QUEUED, number, last_failure=failure)


def waiting(engine: Engine) -> dict[IdKind, list[str]]:
    out: dict[IdKind, list[str]] = {}
    with engine.connect() as conn:
        for r in conn.execute(select(RequestRow.kind, RequestRow.value).where(RequestRow.fail_reason.is_(None))
                              .order_by(RequestRow.asked_at, RequestRow.value)):
            out.setdefault(IdKind(r.kind), []).append(r.value)
    return out


def take(engine: Engine, kind: IdKind, asked: Sequence[str], look_up: LookUp) -> Tally:
    for record in look_up(asked):
        store.list_anyway(engine, store.put_record(engine, record).work_id)
    missing = [v for v in asked if store.work_id_of(engine, kind, v) is None]
    done = [v for v in asked if v not in missing]
    ours = RequestRow.kind == kind.value
    with engine.begin() as conn:
        conn.execute(delete(RequestRow).where(ours, RequestRow.value.in_(done)))
        conn.execute(update(RequestRow).where(ours, RequestRow.value.in_(missing)).values(fail_reason="その番号の論文が無い"))
    for value in missing:
        print(f"add unknown {kind.value}={value}", flush=True)
    return Tally(len(done), len(missing))
