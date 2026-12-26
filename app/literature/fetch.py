from __future__ import annotations

from collections.abc import Callable

import httpx
import pypdfium2
from sqlalchemy.engine import Engine

from app.literature import arxiv, markdown, store
from app.literature.db import State, TextSource
from app.literature.openalex import OpenAlex
from app.literature.pdf_file import MAX_PAGES
from app.literature.store import AwaitedFigures, Pending
from app.literature.web import FetchError, Site, TooLarge

MAX_FIGURES = 100
MAX_FIGURE_BYTES = 8 * 1024 * 1024
MAX_FIGURES_BYTES = 60 * 1024 * 1024


class OutOfTime(Exception):
    pass


def image_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith((b"<svg", b"<?xml", b"<!--", b"<!doctype svg")) and b"<svg" in head:
        return "svg"
    return None


def _figure(site: Site, wanted: AwaitedFigures, number: int, room: int) -> int:
    url = wanted.urls[number - 1]
    try:
        response = site.get(url, max_bytes=min(MAX_FIGURE_BYTES, room))
    except TooLarge as e:
        print(f"figure skip {e}", flush=True)
        return 0
    kind = image_type(response.content) if response.status_code == httpx.codes.OK else None
    if kind is None:
        print(f"figure skip status={response.status_code} {url}", flush=True)
        return 0
    store.keep_figure(wanted, number, kind, response.content)
    return len(response.content)


def figures(engine: Engine, site: Site, wanted: AwaitedFigures, out_of_time: Callable[[], bool]) -> int | None:
    got = store.got_figures(wanted)
    room = MAX_FIGURES_BYTES - sum(path.stat().st_size for path in got.values())
    last_try = wanted.fail_count + 1 >= store.MAX_FAILURES
    for number in range(1, len(wanted.urls) + 1):
        if number in got:
            continue
        if out_of_time():
            raise OutOfTime
        try:
            room -= _figure(site, wanted, number, room)
        except FetchError as e:
            if not last_try:
                raise
            print(f"figure skip {e}", flush=True)
    saved = len(store.got_figures(wanted))
    return saved if store.finish_figures(engine, wanted) else None


def _from_html(engine: Engine, site: Site, work: Pending, name: str) -> State | None:
    response = site.get(arxiv.HTML.format(name))
    if response.status_code != httpx.codes.OK:
        return State.NO_TEXT
    try:
        document = markdown.from_arxiv_html(response.content, arxiv.HTML.format(name))
    except markdown.ConversionError as e:
        print(f"html skip arxiv={name} {e}", flush=True)
        return State.NO_TEXT
    sections = markdown.await_figures(document.sections, document.figures[:MAX_FIGURES])
    saved = store.save_text(engine, work.work_id, sections, TextSource.ARXIV_HTML, unchanged_since=work.updated_at,
                            source_html=response.content)
    return State.READY if saved else None


def from_arxiv(engine: Engine, site: Site, work: Pending) -> State | None:
    if work.withdrawn:
        return store.mark_no_text(engine, work.work_id, "arXiv で取り下げ", unchanged_since=work.updated_at)
    name = f"{work.arxiv}v{work.arxiv_version}" if work.arxiv_version else str(work.arxiv)
    state = _from_html(engine, site, work, name)
    if state is not State.NO_TEXT:
        return state
    response = site.get(arxiv.PDF.format(name))
    if response.status_code != httpx.codes.OK:
        return store.mark_no_text(engine, work.work_id, f"arXiv の Web 版も PDF も {response.status_code}", unchanged_since=work.updated_at)
    if not response.content.startswith(b"%PDF-"):
        raise FetchError(f"PDF ではない {arxiv.PDF.format(name)}")
    return store.attach_pdf(engine, work.work_id, response.content, unchanged_since=work.updated_at)


def why_unusable(pdf: bytes) -> str | None:
    if not pdf.startswith(b"%PDF-"):
        return "PDF ではない"
    try:
        document = pypdfium2.PdfDocument(pdf)
        pages = len(document)
        document.close()
    except pypdfium2.PdfiumError as e:
        return f"PDF が壊れている（{e}）"
    return None if 0 < pages <= MAX_PAGES else f"PDF が {pages} ページある"


def from_openalex(engine: Engine, api: OpenAlex, work: Pending, stored: str | None) -> State | None:
    if stored is None:
        return store.mark_no_text(engine, work.work_id, store.NOTHING_TO_FETCH, unchanged_since=work.updated_at)
    try:
        response = api.pdf(stored)
    except TooLarge as e:
        reason: str | None = str(e)
    else:
        if response.status_code != httpx.codes.OK:
            raise FetchError(f"OpenAlex の PDF が {response.status_code} {stored}")
        reason = why_unusable(response.content)
        if reason is None:
            return store.attach_pdf(engine, work.work_id, response.content, unchanged_since=work.updated_at)
    return store.mark_no_text(engine, work.work_id, f"OpenAlex の {reason}", unchanged_since=work.updated_at)
