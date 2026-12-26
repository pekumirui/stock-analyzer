from __future__ import annotations

import httpx
import pypdfium2
from sqlalchemy.engine import Engine

from app.literature import arxiv, markdown, store
from app.literature.db import State, TextSource
from app.literature.openalex import OpenAlex
from app.literature.pdf_file import MAX_PAGES
from app.literature.store import Pending
from app.literature.web import FetchError, Site, TooLarge

MAX_FIGURES = 100
MAX_FIGURE_BYTES = 8 * 1024 * 1024
MAX_FIGURES_BYTES = 60 * 1024 * 1024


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


def _figures(site: Site, urls: tuple[str, ...]) -> dict[int, tuple[str, bytes]]:
    out: dict[int, tuple[str, bytes]] = {}
    room = MAX_FIGURES_BYTES
    for number, url in enumerate(urls[:MAX_FIGURES], start=1):
        try:
            response = site.get(url, max_bytes=min(MAX_FIGURE_BYTES, room))
        except FetchError as e:
            print(f"figure skip {e}", flush=True)
            continue
        kind = image_type(response.content) if response.status_code == httpx.codes.OK else None
        if kind is None:
            print(f"figure skip status={response.status_code} {url}", flush=True)
            continue
        room -= len(response.content)
        out[number] = (f"f{number:02d}.{kind}", response.content)
    return out


def _from_html(engine: Engine, site: Site, work: Pending, name: str) -> bool:
    response = site.get(arxiv.HTML.format(name))
    if response.status_code != httpx.codes.OK:
        return False
    try:
        document = markdown.from_arxiv_html(response.content, arxiv.HTML.format(name))
    except markdown.ConversionError as e:
        print(f"html skip arxiv={name} {e}", flush=True)
        return False
    figures = _figures(site, document.figures)
    store.save_source_html(engine, work.work_id, response.content)
    store.save_figures(engine, work.work_id, dict(figures.values()))
    placed = markdown.place_figures(document.sections, {n: f"{store.FIGURES}/{file}" for n, (file, _) in figures.items()})
    store.save_text(engine, work.work_id, placed, TextSource.ARXIV_HTML)
    return True


def from_arxiv(engine: Engine, site: Site, work: Pending) -> State:
    if work.withdrawn:
        store.mark_no_text(engine, work.work_id, "arXiv で取り下げ")
        return State.NO_TEXT
    name = f"{work.arxiv}v{work.arxiv_version}" if work.arxiv_version else str(work.arxiv)
    if _from_html(engine, site, work, name):
        return State.READY
    response = site.get(arxiv.PDF.format(name))
    if response.status_code != httpx.codes.OK:
        store.mark_no_text(engine, work.work_id, f"arXiv の Web 版も PDF も {response.status_code}")
        return State.NO_TEXT
    if not response.content.startswith(b"%PDF-"):
        raise FetchError(f"PDF ではない {arxiv.PDF.format(name)}")
    return store.attach_pdf(engine, work.work_id, response.content)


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


def from_openalex(engine: Engine, api: OpenAlex, work: Pending, stored: str | None) -> State:
    if stored is None:
        store.mark_no_text(engine, work.work_id, store.NOTHING_TO_FETCH)
        return State.NO_TEXT
    try:
        response = api.pdf(stored)
    except TooLarge as e:
        reason: str | None = str(e)
    else:
        if response.status_code != httpx.codes.OK:
            raise FetchError(f"OpenAlex の PDF が {response.status_code} {stored}")
        reason = why_unusable(response.content)
        if reason is None:
            return store.attach_pdf(engine, work.work_id, response.content)
    store.mark_no_text(engine, work.work_id, f"OpenAlex の {reason}")
    return State.NO_TEXT
