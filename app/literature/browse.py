from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.engine import Engine

from app.fts import split_query
from app.literature import store
from app.literature.db import State
from app.literature.labels import TAGS, TagKind, tag_name
from app.literature.store import Found, Hit
from app.literature.venues import venues


class View(StrEnum):
    LISTED = "listed"
    BORDERLINE = "borderline"


class Sort(StrEnum):
    PUBLISHED = "published"
    ADDED = "added"
    RELEVANCE = "relevance"


STATES: Mapping[View, tuple[State, ...]] = {View.LISTED: store.LISTED, View.BORDERLINE: (State.BORDERLINE,)}
ORDERS: Mapping[Sort, Callable[[Found], tuple]] = {
    Sort.PUBLISHED: lambda f: (f.published, f.work_id),
    Sort.ADDED: lambda f: (f.created_at, f.published, f.work_id),
    Sort.RELEVANCE: lambda f: (f.relevance or 0.0, f.published, f.work_id),
}
TEXT = {"yes": "本文あり", "no": "本文なし"}


@dataclass(frozen=True)
class Option:
    value: str
    name: str
    count: int


@dataclass(frozen=True)
class Facet:
    key: str
    name: str
    options: tuple[Option, ...]


@dataclass(frozen=True)
class Listing:
    hits: tuple[Hit, ...]
    total: int
    facets: tuple[Facet, ...]
    abstract_only: bool


@dataclass(frozen=True)
class Axis:
    name: str
    value: Callable[[Found], str | None]
    label: Callable[[str], str]
    order: Callable[[str], object]


def _tag_axis(key: str, kind: TagKind) -> Axis:
    known = list(kind.values)
    return Axis(kind.name, lambda f: f.tags.get(key), lambda v: tag_name(key, v),
                lambda v: known.index(v) if v in known else len(known))


def _venue_name(key: str) -> str:
    venue = venues().get(key)
    return venue.name if venue else key


AXES: Mapping[str, Axis] = {
    **{key: _tag_axis(key, kind) for key, kind in TAGS.items()},
    "venue": Axis("場所", lambda f: f.venue, _venue_name, _venue_name),
    "year": Axis("年", lambda f: f.published[:4], lambda v: f"{v}年", lambda v: -int(v)),
    "text": Axis("本文", lambda f: "yes" if f.has_text else "no", TEXT.__getitem__, list(TEXT).index),
}


def _facet(key: str, axis: Axis, found: Sequence[Found], picked: Mapping[str, str]) -> Facet:
    others = {k: v for k, v in picked.items() if k != key}
    counts = Counter(axis.value(f) for f in _narrow(found, others))
    counts.pop(None, None)
    if key in picked:
        counts.setdefault(picked[key], 0)
    return Facet(key, axis.name, tuple(Option(v, axis.label(v), counts[v]) for v in sorted(counts, key=axis.order)))


def _narrow(found: Sequence[Found], picked: Mapping[str, str]) -> list[Found]:
    return [f for f in found if all(AXES[k].value(f) == v for k, v in picked.items())]


def browse(engine: Engine, query: str = "", *, view: View = View.LISTED, picked: Mapping[str, str] | None = None,
           sort: Sort = Sort.PUBLISHED, limit: int = 50, offset: int = 0) -> Listing:
    picked = picked or {}
    abstract_only = bool(query.split()) and split_query(query)[0] is None
    found = store.found(engine, query, STATES[view], abstract_only=abstract_only)
    kept = sorted(_narrow(found, picked), key=ORDERS[sort], reverse=True)
    facets = tuple(_facet(key, axis, found, picked) for key, axis in AXES.items())
    return Listing(store.hits(engine, kept[offset:offset + limit], query), len(kept), facets, abstract_only)


def view_counts(engine: Engine) -> dict[View, int]:
    counts = store.counts(engine)
    return {view: sum(counts[s] for s in states) for view, states in STATES.items()}
