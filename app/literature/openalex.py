from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import date
from itertools import batched

import httpx

from app.literature.db import IdKind
from app.literature.store import Record
from app.literature.venues import ASKED, Venue, venues
from app.literature.web import FetchError, Site, plain

API = "https://api.openalex.org"
PDF = "https://content.openalex.org/works/{}.pdf"
PAGE = 200
IDS_PER_CALL = 50
LIST_USD = 0.0001
SEARCH_USD = 0.001
PDF_USD = 0.01
KEPT_FOR_LISTS_USD = 0.1
MIN_ABSTRACT_CHARS = 150
MAX_PDF_BYTES = 60 * 1024 * 1024
PAPERS = "type:article|report|conference-paper|review,authors_count:>0"
SOURCE = "primary_location.source.id:"
FIELDS = ("id,doi,title,authorships,abstract_inverted_index,publication_date,publication_date_precision,"
          "primary_location,best_oa_location,locations,has_content,referenced_works")
PRECISION = {"year": 4, "month": 7, "day": 10}
ARXIV_URL = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?$|10\.48550/arxiv\.(\d{4}\.\d{4,5})$", re.I)


class Spent(Exception):
    pass


def _is_list(response: httpx.Response) -> bool:
    try:
        return "results" in response.json()
    except ValueError:
        return False


class OpenAlex:
    def __init__(self, site: Site, api_key: str) -> None:
        self.site = site
        self._key = {"api_key": api_key}
        self._left: float | None = None

    def _afford(self, cost: float, keep: float = 0.0) -> None:
        if self._left is None:
            self._left = float(self.site.get(f"{API}/rate-limit", self._key).json()["rate_limit"]["daily_remaining_usd"])
        if self._left - cost < keep:
            raise Spent(f"OpenAlex の 1 日の無料枠の残りが ${self._left:.4f}")
        self._left -= cost

    def _note(self, response: httpx.Response) -> httpx.Response:
        self._left = float(response.headers.get("x-ratelimit-remaining-usd", self._left))
        return response

    def works(self, conditions: str, fields: str = FIELDS) -> Iterator[dict]:
        cost = SEARCH_USD if ".search:" in conditions else LIST_USD
        cursor: str | None = "*"
        while cursor:
            self._afford(cost)
            params = {"filter": conditions, "select": fields, "per-page": PAGE, "cursor": cursor, **self._key}
            response = self._note(self.site.get(f"{API}/works", params, _is_list))
            if response.status_code != httpx.codes.OK:
                raise FetchError(f"OpenAlex の一覧が {response.status_code}")
            page = response.json()
            yield from page["results"]
            cursor = page["meta"].get("next_cursor") if len(page["results"]) == PAGE else None

    def works_by(self, name: str, values: Iterable[str], *, also: str = "", fields: str = FIELDS) -> Iterator[dict]:
        for some in batched(values, IDS_PER_CALL):
            yield from self.works(f"{name}:{'|'.join(some)}{also}", fields)

    def pdf(self, number: str) -> httpx.Response:
        self._afford(PDF_USD, keep=KEPT_FOR_LISTS_USD)
        return self._note(self.site.get(PDF.format(number), self._key, max_bytes=MAX_PDF_BYTES))


def short_id(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def abstract(index: Mapping[str, list[int]] | None) -> str:
    words = sorted((at, word) for word, places in (index or {}).items() for at in places)
    text = re.sub(r"^(?:Abstract|ABSTRACT)[\s:.]+(?=[A-Z])", "", plain(" ".join(word for _, word in words)))
    return text if len(text) >= MIN_ABSTRACT_CHARS else ""


def _arxiv_number(work: dict) -> str | None:
    for place in work["locations"]:
        for url in (place.get("doi"), place.get("landing_page_url"), place.get("pdf_url")):
            if found := ARXIV_URL.search(url or ""):
                return found[1] or found[2]
    return None


def record(work: dict, venue: str) -> Record | None:
    title = plain(work["title"] or "")
    authors = tuple(a["author"]["display_name"] or a["raw_author_name"] for a in work["authorships"])
    if not title or not authors:
        return None
    primary = work["primary_location"] or {}
    arxiv = _arxiv_number(work)
    ids = {IdKind.OPENALEX: work["id"], IdKind.DOI: work["doi"], IdKind.ARXIV: arxiv}
    has_pdf = bool((work["has_content"] or {}).get("pdf"))
    return Record(
        ids={kind: value for kind, value in ids.items() if value}, title=title, authors=authors,
        abstract=abstract(work["abstract_inverted_index"]),
        published=work["publication_date"][:PRECISION[work["publication_date_precision"] or "day"]], venue=venue,
        landing_url=work["doi"] or primary.get("landing_page_url"), pdf_url=(work["best_oa_location"] or {}).get("pdf_url"),
        text_available=has_pdf or arxiv is not None,
    )


def venue_of(work: dict, otherwise: str) -> str:
    source = short_id(((work["primary_location"] or {}).get("source") or {}).get("id") or "")
    listed = (v.key for v in venues().values() if source and any(q.split(",")[0] == f"{SOURCE}{source}" for q in v.ids))
    return next(listed, otherwise)


def by_dois(api: OpenAlex, dois: Sequence[str]) -> list[Record]:
    found = (record(work, venue_of(work, ASKED)) for work in api.works_by("doi", dois))
    return [r for r in found if r is not None]


def collect(api: OpenAlex, venue: Venue, since: date) -> list[Record]:
    first = max(since.isoformat(), venue.since)
    found = (record(work, venue.key) for query in venue.ids for work in api.works(f"{query},from_publication_date:{first},{PAPERS}"))
    return [r for r in found if r is not None]
