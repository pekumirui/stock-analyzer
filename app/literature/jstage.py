from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx
from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine, Row

from app.literature import store
from app.literature.db import JST, IdKind, JstageRow, State, WorkIdRow, WorkRow, now_jst, work_dir, writing
from app.literature.fetch import why_unusable
from app.literature.web import Blocked, FetchError, Site, TooLarge

API = "https://api.jstage.jst.go.jp/searchapi/do"
HOME = "https://www.jstage.jst.go.jp/browse/-char/ja"
NAME = "J-STAGE"
ARTICLE = re.compile(r"https?://www\.jstage\.jst\.go\.jp/article/([^/]+)/([^/]+)/")
PAGE_URL = re.compile(r"(https://www\.jstage\.jst\.go\.jp/article/[^\s?#]+)/_article\b")
PAGE = 1000
A_DAY = 25
MAX_TIMES = 3
SAME_DAY = timedelta(hours=20)
ASK_AGAIN_AFTER = timedelta(days=7)
MAX_PDF_BYTES = 60 * 1024 * 1024
FOLDER = "jstage"
FOUND, MORE, NOTHING = "0", "WARN_002", "ERR_001"
NS = {"a": "http://www.w3.org/2005/Atom", "o": "http://a9.com/-/spec/opensearch/1.1/",
      "p": "http://prismstandard.org/namespaces/basic/2.0/"}


@dataclass(frozen=True)
class Volume:
    journal: str
    volume: str


@dataclass(frozen=True)
class Waiting:
    work_id: int
    updated_at: datetime
    volume: Volume
    dois: tuple[str, ...]
    kept: str | None = None
    given_up: str | None = None


def volume_of(url: str | None) -> Volume | None:
    hit = ARTICLE.match(url or "")
    return Volume(hit[1], hit[2]) if hit else None


def will_ask(work: store.Work) -> bool:
    return work.state is State.NO_TEXT and work.fail_reason == store.NOTHING_TO_FETCH and volume_of(work.pdf_url) is not None


def kept_pdf(engine: Engine, doi: str) -> Path:
    return work_dir(engine, 0).parent / FOLDER / f"{quote(doi, safe='')}.pdf"


def gave(engine: Engine, detail: store.WorkDetail) -> bool:
    return any(kept_pdf(engine, doi).is_file() for doi in detail.ids.get(IdKind.DOI, ()))


def _why_not_again(rows: Sequence[Row], dois: Sequence[str]) -> str | None:
    if not dois:
        return "DOI が無い"
    if any(r.received_at for r in rows):
        return "前に受け取った PDF が見つからない"
    if any(r.fail_reason is None for r in rows):
        return "前の回が、受け取る途中で落ちた"
    return next((r.fail_reason for r in rows if r.times >= MAX_TIMES), None)


def waiting(engine: Engine, limit: int = 0) -> list[Waiting]:
    def has(kind: IdKind):
        return exists().where(WorkIdRow.work_id == WorkRow.work_id, WorkIdRow.kind == kind.value)

    only_here = or_(
        and_(WorkRow.state == State.NO_TEXT.value, WorkRow.fail_reason == store.NOTHING_TO_FETCH),
        and_(WorkRow.state == State.WANTED.value, ~has(IdKind.ARXIV), ~has(IdKind.OPENALEX)))
    now = now_jst()
    with engine.connect() as conn:
        works = conn.execute(select(WorkRow.work_id, WorkRow.updated_at, WorkRow.pdf_url).where(only_here, WorkRow.pdf_url.is_not(None))
                             .order_by(WorkRow.published.desc(), WorkRow.work_id.desc())).all()
        numbers = conn.execute(select(WorkIdRow.work_id, WorkIdRow.value).where(WorkIdRow.kind == IdKind.DOI.value).order_by(WorkIdRow.value)).all()
        asked = {r.doi: r for r in conn.execute(select(JstageRow.__table__))}
    dois: dict[int, tuple[str, ...]] = {}
    for r in numbers:
        dois[r.work_id] = (*dois.get(r.work_id, ()), r.value)
    settled: list[Waiting] = []
    fresh: list[tuple[int, Waiting]] = []
    for r in works:
        volume = volume_of(r.pdf_url)
        if volume is None:
            continue
        ours = dois.get(r.work_id, ())
        rows = [asked[d] for d in ours if d in asked]
        kept = next((d for d in ours if kept_pdf(engine, d).is_file()), None)
        given_up = None if kept else _why_not_again(rows, ours)
        found = Waiting(r.work_id, r.updated_at, volume, ours, kept, given_up)
        if kept or given_up:
            settled.append(found)
        elif all(row.asked_at < now - ASK_AGAIN_AFTER for row in rows):
            fresh.append((max((row.times for row in rows), default=0), found))
    left = max(0, A_DAY - sum(row.asked_at > now - SAME_DAY for row in asked.values()))
    fresh.sort(key=lambda f: f[0])
    return settled + [found for _, found in fresh[:min(limit or left, left)]]


def _about_to_ask(engine: Engine, doi: str) -> None:
    now = now_jst()
    with writing(engine) as conn:
        conn.execute(sqlite_insert(JstageRow).values(doi=doi, asked_at=now, times=1).on_conflict_do_update(
            index_elements=["doi"], set_={"asked_at": now, "times": JstageRow.times + 1, "fail_reason": None}))


def _refused(engine: Engine, doi: str, reason: str, *, for_good: bool = False) -> None:
    with writing(engine) as conn:
        conn.execute(update(JstageRow).where(JstageRow.doi == doi).values(
            fail_reason=reason, **({"times": func.max(JstageRow.times, MAX_TIMES)} if for_good else {})))


def _received(engine: Engine, doi: str) -> None:
    at = datetime.fromtimestamp(kept_pdf(engine, doi).stat().st_mtime, JST).replace(tzinfo=None)
    with writing(engine) as conn:
        conn.execute(sqlite_insert(JstageRow).values(doi=doi, asked_at=at, times=1, received_at=at).on_conflict_do_update(
            index_elements=["doi"], set_={"received_at": func.coalesce(JstageRow.received_at, at), "fail_reason": None}))


def _pages(site: Site, volume: Volume) -> dict[str, str]:
    out: dict[str, str] = {}
    start, total = 1, 1
    while start <= total:
        params = {"service": 3, "cdjournal": volume.journal, "vol": volume.volume, "start": start, "count": PAGE}
        try:
            response = site.get(API, params)
            feed = ET.fromstring(response.content)
        except (FetchError, ET.ParseError) as e:
            raise Blocked(f"J-STAGE の検索を読めない {e}") from e
        status = feed.findtext("a:result/a:status", "", NS)
        if status == NOTHING:
            return out
        if status not in (FOUND, MORE):
            raise Blocked(f"J-STAGE の検索が {status or response.status_code}")
        entries = feed.findall("a:entry", NS)
        for entry in entries:
            link = entry.find("a:link", NS)
            page = PAGE_URL.match(link.get("href", "") if link is not None else "")
            if page:
                out[entry.findtext("p:doi", "", NS).strip().lower()] = page[1]
        total = int(feed.findtext("o:totalResults", "0", NS)) if entries else 0
        start += PAGE
    return out


class Shelf:
    def __init__(self, site: Site) -> None:
        self.site = site
        self._volumes: dict[Volume, dict[str, str]] = {}

    def find(self, work: Waiting) -> tuple[str, str] | None:
        if work.volume not in self._volumes:
            self._volumes[work.volume] = _pages(self.site, work.volume)
        pages = self._volumes[work.volume]
        return next(((doi, f"{pages[doi]}/_pdf") for doi in work.dois if doi in pages), None)


def _fetch(engine: Engine, site: Site, doi: str, url: str) -> None:
    site.ready()
    _about_to_ask(engine, doi)
    for_good = False
    try:
        response = site.get(url, max_bytes=MAX_PDF_BYTES)
    except Blocked as e:
        _refused(engine, doi, str(e))
        raise
    except FetchError as e:
        reason, for_good = str(e).removesuffix(f" {url}"), isinstance(e, TooLarge)
    else:
        if response.status_code == httpx.codes.OK and response.content.startswith(b"%PDF-"):
            store.write_file(kept_pdf(engine, doi), response.content)
            _received(engine, doi)
            return
        reason = "PDF ではない" if response.is_success else str(response.status_code)
    _refused(engine, doi, reason, for_good=for_good)
    raise FetchError(f"J-STAGE の PDF が取れない（{reason}）")


def _place(engine: Engine, work: Waiting, doi: str) -> State | None:
    pdf = kept_pdf(engine, doi).read_bytes()
    if reason := why_unusable(pdf):
        return _give_up(engine, work, reason)
    return store.attach_pdf(engine, work.work_id, pdf, unchanged_since=work.updated_at)


def _give_up(engine: Engine, work: Waiting, reason: str) -> State | None:
    return store.mark_no_text(engine, work.work_id, f"{store.JSTAGE_FAILED}（{reason}）", unchanged_since=work.updated_at)


def take(engine: Engine, shelf: Shelf, work: Waiting) -> State | None:
    if work.given_up:
        return _give_up(engine, work, work.given_up)
    if work.kept:
        _received(engine, work.kept)
        return _place(engine, work, work.kept)
    found = shelf.find(work)
    if found is None:
        _about_to_ask(engine, work.dois[0])
        _refused(engine, work.dois[0], "J-STAGE の検索に無い")
        raise FetchError("J-STAGE の検索に無い")
    doi, url = found
    _fetch(engine, shelf.site, doi, url)
    return _place(engine, work, doi)
