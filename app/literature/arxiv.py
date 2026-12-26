from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Sequence
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy.engine import Engine

from app.literature import store
from app.literature.db import JST, IdKind
from app.literature.store import Record
from app.literature.venues import Venue, venues
from app.literature.web import Site

API = "https://export.arxiv.org/api/query"
HTML = "https://arxiv.org/html/{}"
PDF = "https://arxiv.org/pdf/{}"
PAGE = 500
NUMBERS_AT_ONCE = 50
MAX_DEPTH = 10_000
OVERLAP_DAYS = 3
FIRST_DAYS = 7
NS = {"a": "http://www.w3.org/2005/Atom", "o": "http://a9.com/-/spec/opensearch/1.1/", "x": "http://arxiv.org/schemas/atom"}
WITHDRAWN = re.compile(
    r"^\W*withdrawn\b"
    r"|\b(?:paper|article|preprint|submission|manuscript|work)\b(?:\s+\w+){0,3}\s+withdrawn\b"
    r"|\bwithdrawn\s+(?:this|the)\s+(?:paper|article|preprint|submission|manuscript)\b",
    re.I,
)


class TooDeep(Exception):
    pass


def _text(entry: ET.Element, path: str) -> str:
    return " ".join((entry.findtext(path, "", NS) or "").split())


def _jst(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(JST).replace(tzinfo=None)


def is_withdrawn(comment: str) -> bool:
    return bool(WITHDRAWN.search(comment))


def record(entry: ET.Element, venue: str) -> Record:
    number, version = re.fullmatch(r"(.+?)v(\d+)", _text(entry, "a:id").split("/abs/", 1)[1]).groups()
    ids = {IdKind.ARXIV: number}
    if doi := _text(entry, "x:doi").split(" ")[0]:
        ids[IdKind.DOI] = doi
    return Record(
        ids=ids, title=_text(entry, "a:title"),
        authors=tuple(_text(a, "a:name") for a in entry.findall("a:author", NS)), abstract=_text(entry, "a:summary"),
        published=_text(entry, "a:published")[:10], venue=venue, landing_url=f"https://arxiv.org/abs/{number}",
        pdf_url=PDF.format(number), arxiv_version=int(version), arxiv_updated_at=_jst(_text(entry, "a:updated")),
        withdrawn=is_withdrawn(_text(entry, "x:comment")),
    )


def _feed(response: httpx.Response) -> tuple[int, int, list[ET.Element]]:
    root = ET.fromstring(response.content)
    total = int(root.findtext("o:totalResults", "0", NS))
    start = int(root.findtext("o:startIndex", "0", NS))
    return total, start, root.findall("a:entry", NS)


def _complete(response: httpx.Response) -> bool:
    try:
        total, start, entries = _feed(response)
    except ET.ParseError:
        return False
    return len(entries) >= min(PAGE, total - start)


def _updated_since(site: Site, query: str, since: datetime, venue: str) -> Iterator[Record]:
    start = 0
    while True:
        response = site.get(API, {"search_query": query, "start": start, "max_results": PAGE,
                                  "sortBy": "lastUpdatedDate", "sortOrder": "descending"}, _complete)
        total, _, entries = _feed(response)
        records = [record(e, venue) for e in entries]
        yield from (r for r in records if r.arxiv_updated_at >= since)
        start += PAGE
        if start >= total or records[-1].arxiv_updated_at < since:
            return
        if start >= MAX_DEPTH:
            raise TooDeep(f"{total} 件のうち {MAX_DEPTH} 件までしか取れない: {query[:80]}")


def by_numbers(site: Site, numbers: Sequence[str]) -> list[Record]:
    venue = next(v.key for v in venues().values() if v.via == "arxiv")
    out: list[Record] = []
    for start in range(0, len(numbers), NUMBERS_AT_ONCE):
        part = numbers[start:start + NUMBERS_AT_ONCE]
        response = site.get(API, {"id_list": ",".join(part), "max_results": len(part)}, _complete)
        out += [record(e, venue) for e in _feed(response)[2]]
    return out


def _years(first: str, today: date) -> Iterator[str]:
    begin = date.fromisoformat(first)
    for year in range(begin.year, today.year + 1):
        start = max(begin, date(year, 1, 1))
        yield f"[{start:%Y%m%d}0000 TO {year}12312359]"


def default_since(engine: Engine) -> date:
    last = store.last_arxiv_update(engine)
    if last is None:
        return datetime.now(JST).date() - timedelta(days=FIRST_DAYS)
    return last.date() - timedelta(days=OVERLAP_DAYS)


def collect(site: Site, venue: Venue, since: date) -> list[Record]:
    after = datetime.combine(since, datetime.min.time())
    newest: dict[str, Record] = {}
    for query in venue.ids:
        for window in _years(venue.since, datetime.now(JST).date()):
            for found in _updated_since(site, f"({query}) AND submittedDate:{window}", after, venue.key):
                number = found.ids[IdKind.ARXIV]
                if number not in newest or found.arxiv_version > newest[number].arxiv_version:
                    newest[number] = found
    return sorted(newest.values(), key=lambda r: r.arxiv_updated_at)
