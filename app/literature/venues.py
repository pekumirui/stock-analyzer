from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache

from app.config import LITERATURE_VENUES_PATH

ROUTES = ("arxiv", "openalex", "jalc")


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
        if venue.via not in ROUTES or not venue.ids or venue.key in out:
            raise ValueError(f"venues.json の行が正しくない: {row['key']}")
        out[venue.key] = venue
    return out


def rank(key: str) -> int:
    keys = list(venues())
    return keys.index(key) if key in keys else len(keys)
