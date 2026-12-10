from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..market import briefing_index as bi
from ..market.briefing_files import BriefingFileError, briefing_dir, local_file, read_briefing
from ..market.briefing_store import STORAGE_LOCAL, STORAGE_ONEDRIVE, request_key, source_rank
from ..models import BriefingDocument, Stock
from ..point_in_time import SQL_STAMP, parse_as_of
from .monthly._common import ApiError, _parse_as_of, _parse_code
from .shape import Shape

router = APIRouter()
DECKS_LIMIT = 200
SEARCH_DEFAULT_LIMIT = 50
SEARCH_MAX_LIMIT = 200
_SAFE_FILENAME = re.compile(r"[^0-9A-Za-z._-]+")

TextStatus = Literal[
    "mostly_native_text",
    "text_ok_with_image_charts",
    "partial_no_text",
    "all_no_text_scan_or_image",
    "all_no_text_outlined",
]
PageKind = Literal[
    "text_only",
    "text_with_image",
    "short_divider",
    "title_only_with_image",
    "no_text",
]


class Deck(Shape):
    key: str
    document_id: str
    pubdate: str
    title: str
    url: str | None
    pdf_url: str
    indexed: bool
    pages: int | None
    text_status: TextStatus | None
    has_no_text: bool
    no_text_pages: int | None


class Decks(Shape):
    code: str
    decks: list[Deck]


class DeckHead(Shape):
    key: str
    document_id: str
    pubdate: str
    title: str
    url: str | None
    pdf_url: str
    indexed: bool
    pages: int | None
    text_status: TextStatus | None
    has_no_text: bool
    no_text_pages: int | None
    image_pages: int | None


class DeckPage(Shape):
    page: int
    heading: str
    chars: int
    page_kind: PageKind
    has_large_image: bool
    no_text: bool
    excerpt: str


class DeckDetail(Shape):
    document: DeckHead
    pages: list[DeckPage]


class DeckPageText(Shape):
    document_id: str
    key: str
    page: int
    total_pages: int
    heading: str
    text: str
    chars: int
    page_kind: PageKind
    has_large_image: bool
    no_text: bool


class DeckSearchHit(Shape):
    key: str
    document_id: str
    pubdate: str
    title: str
    page: int
    heading: str
    snippet: str
    page_kind: PageKind
    has_large_image: bool
    no_text: bool
    pdf_url: str


class NoTextDeck(Shape):
    key: str
    document_id: str
    pubdate: str
    title: str
    text_status: TextStatus


class DeckSearchResult(Shape):
    code: str
    query: str
    total_decks: int
    indexed_decks: int
    no_text_decks: list[NoTextDeck]
    hits: list[DeckSearchHit]


def _documents(db: Session, code5: str, as_of: datetime | None = None) -> list[BriefingDocument]:
    rows = db.execute(
        select(BriefingDocument).where(
            BriefingDocument.code == code5,
            BriefingDocument.status == "saved",
            BriefingDocument.rel_path != "",
        )
    ).scalars().all()
    best: dict[str, BriefingDocument] = {}
    for r in rows:
        cur = best.get(r.document_id)
        if cur is None or source_rank(r.source) < source_rank(cur.source):
            best[r.document_id] = r
    docs = sorted(best.values(), key=lambda r: (r.pubdate, r.document_id), reverse=True)
    if as_of is not None:
        cut = as_of.strftime(SQL_STAMP)
        docs = [d for d in docs if bi.available_at(d.visible_at or d.pubdate) <= cut]
    return docs[:DECKS_LIMIT]


def _find_document(db: Session, code5: str, key: str, as_of: datetime | None = None) -> BriefingDocument:
    doc = next((d for d in _documents(db, code5, as_of) if request_key(d.document_id) == key), None)
    if doc is None:
        raise ApiError(404, "NOT_FOUND", "説明資料がありません。")
    return doc


def _pdf_url(code5: str, key: str, page: int | None = None) -> str:
    base = f"/api/stock/{code5}/decks/{key}/pdf"
    return f"{base}#page={page}" if page else base


def _safe_pdf_filename(document_id: str) -> str:
    cleaned = _SAFE_FILENAME.sub("_", document_id).strip("._") or "briefing"
    return f"{cleaned}.pdf"


@router.get("/stock/{code}/decks", response_model=Decks, response_model_exclude_unset=True)
def stock_decks(code: str, as_of: str | None = None, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)
    if db.get(Stock, code5) is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    docs = _documents(db, code5, cut)
    eng = bi.try_read_engine()
    idx_map = bi.get_documents_map([d.document_id for d in docs], engine=eng) if eng is not None else {}
    out = []
    for d in docs:
        key = request_key(d.document_id)
        idx = idx_map.get(d.document_id)
        out.append({
            "key": key,
            "document_id": d.document_id,
            "pubdate": d.pubdate,
            "title": d.title,
            "url": d.url,
            "pdf_url": _pdf_url(code5, key),
            "indexed": idx is not None,
            "pages": idx.pages if idx else None,
            "text_status": idx.text_status if idx else None,
            "has_no_text": idx.has_no_text if idx else False,
            "no_text_pages": idx.no_text_pages if idx else None,
        })
    return {"code": code5, "decks": out}


@router.get("/stock/{code}/decks/search", response_model=DeckSearchResult, response_model_exclude_unset=True)
def stock_decks_search(
    code: str,
    q: str = Query(..., min_length=1),
    limit: int = Query(SEARCH_DEFAULT_LIMIT, ge=1, le=SEARCH_MAX_LIMIT),
    as_of: str | None = Query(None),
    db: Session = Depends(get_session),
):
    code5 = _parse_code(code)
    if db.get(Stock, code5) is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    query = q.strip()
    if not query:
        raise ApiError(400, "INVALID_PARAM", "検索語を入力してください。")
    as_of_str: str | None = None
    if as_of is not None and as_of.strip():
        try:
            as_of_str = bi.format_as_of(as_of)
        except ValueError as exc:
            raise ApiError(400, "INVALID_PARAM", str(exc)) from exc
    docs = _documents(db, code5, parse_as_of(as_of_str) if as_of_str is not None else None)
    eng = bi.try_read_engine()
    if eng is None:
        return {
            "code": code5,
            "query": query,
            "total_decks": len(docs),
            "indexed_decks": 0,
            "no_text_decks": [],
            "hits": [],
        }
    indexed_docs = bi.list_documents(eng, code=code5, as_of=as_of_str, limit=DECKS_LIMIT)
    no_text_decks = [
        {
            "key": request_key(d.document_id),
            "document_id": d.document_id,
            "pubdate": d.pubdate,
            "title": d.title,
            "text_status": d.text_status,
        }
        for d in indexed_docs
        if d.has_no_text
    ]
    hits = bi.search(query, code=code5, as_of=as_of_str, limit=limit, engine=eng)
    return {
        "code": code5,
        "query": query,
        "total_decks": len(docs),
        "indexed_decks": len(indexed_docs),
        "no_text_decks": no_text_decks,
        "hits": [
            {
                "key": request_key(h.document_id),
                "document_id": h.document_id,
                "pubdate": h.pubdate,
                "title": h.title,
                "page": h.page,
                "heading": h.heading,
                "snippet": h.snippet,
                "page_kind": h.page_kind,
                "has_large_image": h.has_large_image,
                "no_text": h.no_text,
                "pdf_url": _pdf_url(code5, request_key(h.document_id), h.page),
            }
            for h in hits
        ],
    }


@router.get("/stock/{code}/decks/{key}", response_model=DeckDetail, response_model_exclude_unset=True)
def stock_deck(code: str, key: str, as_of: str | None = None, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)
    doc = _find_document(db, code5, key, cut)
    eng = bi.try_read_engine()
    idx = bi.get_document(doc.document_id, engine=eng) if eng is not None else None
    toc = bi.get_toc(doc.document_id, engine=eng) if eng is not None and idx is not None else []
    head = {
        "key": key,
        "document_id": doc.document_id,
        "pubdate": doc.pubdate,
        "title": doc.title,
        "url": doc.url,
        "pdf_url": _pdf_url(code5, key),
        "indexed": idx is not None,
        "pages": idx.pages if idx else None,
        "text_status": idx.text_status if idx else None,
        "has_no_text": idx.has_no_text if idx else False,
        "no_text_pages": idx.no_text_pages if idx else None,
        "image_pages": idx.image_pages if idx else None,
    }
    pages = [
        {
            "page": p.page,
            "heading": p.heading,
            "chars": p.chars,
            "page_kind": p.page_kind,
            "has_large_image": p.has_large_image,
            "no_text": p.no_text,
            "excerpt": p.excerpt,
        }
        for p in toc
    ]
    return {"document": head, "pages": pages}


@router.get("/stock/{code}/decks/{key}/pages/{page}", response_model=DeckPageText, response_model_exclude_unset=True)
def stock_deck_page_text(code: str, key: str, page: int, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    if page < 1:
        raise ApiError(400, "INVALID_PARAM", "ページ番号は 1 以上にしてください。")
    doc = _find_document(db, code5, key)
    eng = bi.try_read_engine()
    if eng is None:
        raise ApiError(404, "NOT_FOUND", "索引がありません。")
    content = bi.get_page(doc.document_id, page, engine=eng)
    if content is None:
        raise ApiError(404, "NOT_FOUND", "ページがありません。")
    return {
        "document_id": content.document_id,
        "key": key,
        "page": content.page,
        "total_pages": content.total_pages,
        "heading": content.heading,
        "text": content.text,
        "chars": content.chars,
        "page_kind": content.page_kind,
        "has_large_image": content.has_large_image,
        "no_text": content.no_text,
    }


@router.get("/stock/{code}/decks/{key}/pdf", response_class=Response)
def stock_deck_pdf(code: str, key: str, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    doc = _find_document(db, code5, key)
    headers = {
        "Content-Disposition": f'inline; filename="{_safe_pdf_filename(doc.document_id)}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=3600",
    }
    where = doc.storage or STORAGE_LOCAL
    if where != STORAGE_ONEDRIVE:
        try:
            path = local_file(doc.rel_path, briefing_dir())
        except ValueError as exc:
            raise ApiError(404, "NOT_FOUND", "説明資料のファイルが見つかりません。") from exc
        if not path.is_file():
            raise ApiError(404, "NOT_FOUND", "説明資料のファイルが見つかりません。")
        return FileResponse(path, media_type="application/pdf", headers=headers)
    try:
        data = read_briefing(doc.rel_path, storage=where)
    except (FileNotFoundError, BriefingFileError, ValueError) as exc:
        raise ApiError(404, "NOT_FOUND", "説明資料のファイルが見つかりません。") from exc
    return Response(content=data, media_type="application/pdf", headers=headers)


@router.get("/stock/{code}/decks/{key}/pages/{page}/image", response_class=Response)
def stock_deck_page_image(
    code: str,
    key: str,
    page: int,
    dpi: int = Query(bi.DEFAULT_RENDER_DPI, ge=bi.MIN_RENDER_DPI, le=bi.MAX_RENDER_DPI),
    db: Session = Depends(get_session),
):
    code5 = _parse_code(code)
    if page < 1:
        raise ApiError(400, "INVALID_PARAM", "ページ番号は 1 以上にしてください。")
    doc = _find_document(db, code5, key)
    try:
        pdf_bytes = read_briefing(doc.rel_path, storage=doc.storage)
    except (FileNotFoundError, BriefingFileError, ValueError) as exc:
        raise ApiError(404, "NOT_FOUND", "説明資料のファイルが見つかりません。") from exc
    try:
        png = bi.render_page_png(pdf_bytes, page, dpi=dpi)
    except (ValueError, IndexError) as exc:
        raise ApiError(404, "NOT_FOUND", "ページがありません。") from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )
