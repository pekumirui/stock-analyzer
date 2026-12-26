from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import date

import httpx

from app.literature.db import IdKind
from app.literature.store import Record
from app.literature.venues import Venue
from app.literature.web import FetchError, Site, plain

API = "https://api.japanlinkcenter.org/search"
PAGE = 1000
NO_RESULTS = "There were 0 search results."


def _complete(response: httpx.Response) -> bool:
    try:
        body = response.json()
    except ValueError:
        return False
    return "data" in body or NO_RESULTS in body["message"].get("errors", {}).get("message", ())


def _items(site: Site, query: str) -> Iterator[dict]:
    page, pages = 1, 1
    while page <= pages:
        response = site.get(API, {"free": query, "rows": PAGE, "page": page, "sort": "updated", "order": "asc"}, _complete)
        if response.status_code != httpx.codes.OK:
            raise FetchError(f"JaLC の一覧が {response.status_code}")
        body = response.json()
        yield from body.get("data", ())
        page, pages = page + 1, body["message"].get("totalPages", 0)


def _japanese(rows: list[dict]) -> dict:
    return next((r for r in rows if r.get("lang") == "ja"), rows[0])


def _name(creator: dict) -> str:
    name = _japanese(creator["names"])
    return " ".join(part for part in (name.get("last_name"), name.get("first_name")) if part)


def _published(when: Mapping[str, str]) -> str:
    return "-".join(p for p in (when.get(f"publication_{part}") for part in ("year", "month", "day")) if p)


def record(item: dict, venue: str) -> Record | None:
    authors = tuple(n for n in (_name(c) for c in item.get("creator_list", ()) if c.get("names")) if n)
    title = plain(_japanese(item["title_list"])["title"])
    published = _published(item.get("publication_date", {}))
    if not title or not authors or not published:
        return None
    pdf = next((r["content"] for r in item.get("relation_list", ()) if r.get("relation") == "fullTextPdf"), None)
    return Record(ids={IdKind.DOI: item["doi"]}, title=title, authors=authors, abstract="", published=published, venue=venue,
                  landing_url=item["url"], pdf_url=pdf)


def collect(site: Site, venue: Venue, since: date) -> list[Record]:
    window = f"publication_date.publication_date:[{venue.since} TO *] AND updated_date:[{since} TO *]"
    found = (record(item, venue.key) for query in venue.ids for item in _items(site, f"({query}) AND {window}"))
    return [r for r in found if r is not None]
