from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache

from app.config import LITERATURE_VENUES_PATH

CITED = "citations"
ASKED = "asked"
ROUTES = ("arxiv", "openalex", "jalc", CITED, ASKED)


@dataclass(frozen=True)
class Venue:
    key: str
    name: str
    via: str
    since: str
    ids: tuple[str, ...]


@cache
def venues() -> dict[str, Venue]:
    out: dict[str, Venue] = {}
    for row in json.loads(LITERATURE_VENUES_PATH.read_text(encoding="utf-8")):
        venue = Venue(row["key"], row["name"], row["via"], row["since"], tuple(row["ids"]))
        if venue.via not in ROUTES or bool(venue.ids) is (venue.via in (CITED, ASKED)) or venue.key in out:
            raise ValueError(f"venues.json の行が正しくない: {row['key']}")
        out[venue.key] = venue
    return out


def chosen(names: Sequence[str]) -> tuple[Venue, ...]:
    known = {name for v in venues().values() for name in (v.key, v.via)}
    if unknown := set(names) - known:
        raise ValueError(f"venues.json に無い場所: {', '.join(sorted(unknown))}")
    return tuple(v for v in venues().values() if not names or {v.key, v.via} & set(names))


def rank(key: str) -> int:
    keys = list(venues())
    return keys.index(key) if key in keys else len(keys)
