from __future__ import annotations

import hashlib
import json
import re
import struct
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import (
    Boolean, Column, Float, Index, Integer, String, Text, UniqueConstraint, and_, create_engine, delete, event,
    func, or_, select, text,
)
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, declarative_base

from app.db import apply_sqlite_pragmas, sqlite_engine_kwargs, sqlite_readonly_engine
from app.market.briefing_files import RemoteGet, read_briefing
from app.market.briefing_store import STORAGE_LOCAL, source_rank
from app.market.briefing_heading import bookmark_titles, slide_title
from app.market.briefing_text import HSPACE, dropped_range_fixes, join_chars, norm_text, page_chars
from app.models import BriefingDocument, UtcDateTime
from app.point_in_time import SQL_STAMP, parse_as_of, readable_on, visible_sql
from app.share_paths import share_path

JST = timezone(timedelta(hours=9))
EXTRACTOR = "pypdfium2-v4"
TRIGRAM = 3
SNIPPET_CHARS = 60
HEADING_MAX_CHARS = 100
EXCERPT_MAX_CHARS = 120
NO_TEXT_MAX_CHARS = 5
SHORT_PAGE_MAX_CHARS = 120
LARGE_IMAGE_RATIO = 0.20
PARTIAL_NO_TEXT_RATIO = 0.25
ALL_NO_TEXT_RATIO = 0.90
IMAGE_CHARTS_RATIO = 0.30
OUTLINED_AVG_PATHS = 50
DEFAULT_RENDER_DPI = 150
MAX_RENDER_DPI = 250
MIN_RENDER_DPI = 72
DEFAULT_SEARCH_LIMIT = 50
MAX_SEARCH_LIMIT = 200

TEXT_STATUS_NATIVE = "mostly_native_text"
TEXT_STATUS_IMAGE_CHARTS = "text_ok_with_image_charts"
TEXT_STATUS_PARTIAL_NO_TEXT = "partial_no_text"
TEXT_STATUS_ALL_IMAGE = "all_no_text_scan_or_image"
TEXT_STATUS_ALL_OUTLINED = "all_no_text_outlined"
NO_TEXT_STATUSES = frozenset({
    TEXT_STATUS_PARTIAL_NO_TEXT,
    TEXT_STATUS_ALL_IMAGE,
    TEXT_STATUS_ALL_OUTLINED,
})

PAGE_KIND_TEXT_ONLY = "text_only"
PAGE_KIND_TEXT_WITH_IMAGE = "text_with_image"
PAGE_KIND_SHORT_DIVIDER = "short_divider"
PAGE_KIND_TITLE_WITH_IMAGE = "title_only_with_image"
PAGE_KIND_NO_TEXT = "no_text"

_PAGE_NUM_LINE = re.compile(r"^[\s\-–—・/|()\[\]pPページ頁]*\d+(?:\s*/\s*\d+)?[\s\-–—・/|()\[\]ページ頁]*$")
_PUNCT_ONLY = re.compile(r"^[\W_]+$")

Base = declarative_base()


class IndexedDocumentRow(Base):
    __tablename__ = "documents"
    document_id = Column(String(80), primary_key=True)
    source = Column(String(16), nullable=False)
    code = Column(String(5), nullable=False)
    pubdate = Column(String(32), nullable=False)
    visible_at = Column(String(19))
    title = Column(Text, nullable=False)
    rel_path = Column(Text, nullable=False)
    storage = Column(String(16), nullable=False)
    sha256 = Column(String(64))
    pages = Column(Integer, nullable=False)
    text_pages = Column(Integer, nullable=False)
    no_text_pages = Column(Integer, nullable=False)
    image_pages = Column(Integer, nullable=False)
    text_status = Column(String(32), nullable=False)
    has_no_text = Column(Boolean, nullable=False)
    creator = Column(Text)
    producer = Column(Text)
    extractor = Column(String(32), nullable=False)
    indexed_at = Column(UtcDateTime, nullable=False)
    __table_args__ = (
        Index("ix_briefing_idx_docs_code_pubdate", "code", "pubdate"),
        Index("ix_briefing_idx_docs_pubdate", "pubdate"),
    )


class IndexedPageRow(Base):
    __tablename__ = "pages"
    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(String(80), nullable=False)
    page = Column(Integer, nullable=False)
    heading = Column(Text, nullable=False)
    text = Column(Text, nullable=False)
    chars = Column(Integer, nullable=False)
    has_large_image = Column(Boolean, nullable=False)
    max_image_ratio = Column(Float, nullable=False)
    path_count = Column(Integer, nullable=False)
    page_kind = Column(String(32), nullable=False)
    no_text = Column(Boolean, nullable=False)
    __table_args__ = (
        UniqueConstraint("document_id", "page", name="uq_briefing_idx_pages_doc_page"),
        Index("ix_briefing_idx_pages_doc", "document_id"),
    )


FTS_DDL = (
    (
        "CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5("
        "heading, text, content='pages', content_rowid='id', tokenize='trigram')"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN "
        "INSERT INTO pages_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text); "
        "END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN "
        "INSERT INTO pages_fts(pages_fts, rowid, heading, text) VALUES ('delete', old.id, old.heading, old.text); "
        "END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN "
        "INSERT INTO pages_fts(pages_fts, rowid, heading, text) VALUES ('delete', old.id, old.heading, old.text); "
        "INSERT INTO pages_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text); "
        "END"
    ),
)


@dataclass(frozen=True)
class SourceDocument:
    document_id: str
    source: str
    code: str
    pubdate: str
    title: str
    rel_path: str
    storage: str
    sha256: str | None = None
    visible_at: str | None = None


@dataclass(frozen=True)
class ExtractedPage:
    page: int
    heading: str
    text: str
    chars: int
    has_large_image: bool
    max_image_ratio: float
    path_count: int
    page_kind: str
    no_text: bool


@dataclass(frozen=True)
class ExtractedMeta:
    pages: int
    text_pages: int
    no_text_pages: int
    image_pages: int
    text_status: str
    has_no_text: bool
    creator: str | None
    producer: str | None


@dataclass(frozen=True)
class IndexedDocument:
    document_id: str
    source: str
    code: str
    pubdate: str
    title: str
    rel_path: str
    storage: str
    pages: int
    text_pages: int
    no_text_pages: int
    image_pages: int
    text_status: str
    has_no_text: bool
    extractor: str


@dataclass(frozen=True)
class TocEntry:
    page: int
    heading: str
    chars: int
    page_kind: str
    has_large_image: bool
    no_text: bool
    excerpt: str


@dataclass(frozen=True)
class PageContent:
    document_id: str
    code: str
    pubdate: str
    title: str
    page: int
    total_pages: int
    heading: str
    text: str
    chars: int
    page_kind: str
    has_large_image: bool
    no_text: bool
    path_count: int = 0


@dataclass(frozen=True)
class SearchHit:
    document_id: str
    code: str
    pubdate: str
    title: str
    page: int
    heading: str
    snippet: str
    page_kind: str
    has_large_image: bool
    no_text: bool


def default_path(
    *,
    root: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    return share_path("corpus", root=root, environ=environ) / "briefings.db"


def open_engine(path: Path | str | None = None) -> Engine:
    resolved = Path(path) if path is not None else default_path()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{resolved}"
    engine = create_engine(url, future=True, **sqlite_engine_kwargs(url))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        have = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(documents)")}
        if "visible_at" not in have:
            conn.exec_driver_sql("ALTER TABLE documents ADD COLUMN visible_at VARCHAR(19)")
        for ddl in FTS_DDL:
            conn.exec_driver_sql(ddl)
    return engine


def read_engine(path: Path | str | None = None) -> Engine:
    resolved = Path(path) if path is not None else default_path()
    if not resolved.is_file():
        raise FileNotFoundError(f"briefings.db が無い: {resolved}")
    return sqlite_readonly_engine(resolved)


def try_read_engine(path: Path | str | None = None) -> Engine | None:
    resolved = Path(path) if path is not None else default_path()
    if not resolved.is_file():
        return None
    return sqlite_readonly_engine(resolved)


def normalize_pubdate(raw: str | None) -> str:
    s = (raw or "").strip().replace("T", " ")
    if len(s) == 10:
        return f"{s} 00:00:00"
    if len(s) == 16:
        return f"{s}:00"
    return s[:19]


def available_at(raw: str | None) -> str:
    return readable_on(normalize_pubdate(raw)).strftime(SQL_STAMP)


def visible_as_of(pubdate: ColumnElement, as_of: datetime | str) -> ColumnElement:
    return visible_sql(pubdate, parse_as_of(format_as_of(as_of)))


def _seen(D: type[IndexedDocumentRow]) -> ColumnElement:
    return func.coalesce(D.visible_at, D.pubdate)


def format_as_of(value: datetime | str) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("as_of datetime needs a time zone")
        dt = value.astimezone(JST).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    raw = str(value).strip()
    if not raw:
        raise ValueError("as_of is empty")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("as_of must be YYYY-MM-DD or YYYY-MM-DDTHH:MM[+09:00]") from exc
    if dt.tzinfo is not None:
        dt = dt.astimezone(JST).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _clip_heading(text: str) -> str:
    return text[: HEADING_MAX_CHARS - 1] + "…" if len(text) > HEADING_MAX_CHARS else text


def extract_heading(body: str) -> str:
    for line in body.split("\n"):
        cleaned = line.strip()
        if not cleaned or _PAGE_NUM_LINE.fullmatch(cleaned) or _PUNCT_ONLY.fullmatch(cleaned):
            continue
        return _clip_heading(cleaned)
    return ""


def make_excerpt(body: str, heading: str) -> str:
    flat = HSPACE.sub(" ", body.replace("\n", " ")).strip()
    if heading and flat.startswith(heading):
        rest = flat[len(heading):].strip()
        if rest:
            flat = rest
    if len(flat) > EXCERPT_MAX_CHARS:
        return flat[: EXCERPT_MAX_CHARS - 1] + "…"
    return flat


def classify_page(chars: int, has_large_image: bool) -> str:
    if chars <= NO_TEXT_MAX_CHARS:
        return PAGE_KIND_NO_TEXT
    if chars <= SHORT_PAGE_MAX_CHARS:
        return PAGE_KIND_TITLE_WITH_IMAGE if has_large_image else PAGE_KIND_SHORT_DIVIDER
    return PAGE_KIND_TEXT_WITH_IMAGE if has_large_image else PAGE_KIND_TEXT_ONLY


def classify_document(pages: list[ExtractedPage]) -> str:
    total = len(pages)
    if total == 0:
        return TEXT_STATUS_ALL_IMAGE
    no_text = sum(1 for p in pages if p.no_text)
    images = sum(1 for p in pages if p.has_large_image)
    if no_text / total >= ALL_NO_TEXT_RATIO:
        avg_paths = sum(p.path_count for p in pages) / total
        if images == 0 and avg_paths >= OUTLINED_AVG_PATHS:
            return TEXT_STATUS_ALL_OUTLINED
        return TEXT_STATUS_ALL_IMAGE
    if no_text / total >= PARTIAL_NO_TEXT_RATIO:
        return TEXT_STATUS_PARTIAL_NO_TEXT
    if images / total >= IMAGE_CHARTS_RATIO:
        return TEXT_STATUS_IMAGE_CHARTS
    return TEXT_STATUS_NATIVE


def _ocr_pages(doc: SourceDocument, pdf_bytes: bytes) -> dict[str, str]:
    if not doc.sha256 or not re.fullmatch("[0-9a-f]{64}", doc.sha256):
        return {}
    path = share_path("corpus") / "briefing_ocr" / f"{doc.sha256}.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["document_id"] != doc.document_id:
        return {}
    if data["sha256"] != doc.sha256 or hashlib.sha256(pdf_bytes).hexdigest() != doc.sha256:
        raise ValueError(f"OCR source mismatch: {doc.document_id}")
    pages = data["pages"]
    if not isinstance(pages, dict) or any(
        not re.fullmatch("[1-9][0-9]*", key) or not isinstance(value, str) for key, value in pages.items()
    ):
        raise ValueError(f"Invalid OCR pages: {doc.document_id}")
    return pages


def extract_pages(pdf_bytes: bytes, *, ocr: Mapping[str, str] | None = None) -> tuple[list[ExtractedPage], ExtractedMeta]:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    fixes = dropped_range_fixes(pdf_bytes)
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        creator = (doc.get_metadata_value("Creator") or "").strip() or None
        producer = (doc.get_metadata_value("Producer") or "").strip() or None
        if ocr and any(int(number) > len(doc) for number in ocr):
            raise ValueError("OCR page out of range")
        bookmarks = bookmark_titles(doc)
        pages: list[ExtractedPage] = []
        for idx in range(len(doc)):
            page = doc[idx]
            try:
                textpage = page.get_textpage()
                try:
                    page_text = page_chars(textpage, fixes)
                    raw_text = join_chars(page_text) if page_text is not None else textpage.get_text_range()
                    title = bookmarks.get(idx) or (
                        slide_title(page, textpage, page_text) if page_text is not None else None
                    )
                finally:
                    textpage.close()
                body = norm_text(raw_text)
                chars = len(re.sub(r"\s+", "", body))
                heading = _clip_heading(title) if title else extract_heading(body)
                if chars <= NO_TEXT_MAX_CHARS and ocr:
                    supplement = norm_text(ocr.get(str(idx + 1)))
                    if len(re.sub(r"\s+", "", supplement)) > NO_TEXT_MAX_CHARS:
                        if body and body not in supplement:
                            supplement += "\n" + body
                        body = supplement
                        chars = len(re.sub(r"\s+", "", body))
                        heading = _clip_heading("[OCR] " + (title or extract_heading(body)))
                w, h = page.get_size()
                page_area = max(float(w) * float(h), 1.0)
                max_img_ratio = 0.0
                path_count = 0
                for obj in page.get_objects(max_depth=15):
                    otype = obj.type
                    if otype == pdfium_c.FPDF_PAGEOBJ_PATH:
                        path_count += 1
                    elif otype == pdfium_c.FPDF_PAGEOBJ_IMAGE:
                        try:
                            left, bottom, right, top = obj.get_bounds()
                            ratio = max(0.0, float(right - left)) * max(0.0, float(top - bottom)) / page_area
                            if ratio > max_img_ratio:
                                max_img_ratio = ratio
                        except Exception:
                            continue
                has_large = max_img_ratio >= LARGE_IMAGE_RATIO
                kind = classify_page(chars, has_large)
                pages.append(ExtractedPage(
                    page=idx + 1,
                    heading=heading,
                    text=body,
                    chars=chars,
                    has_large_image=has_large,
                    max_image_ratio=round(max_img_ratio, 4),
                    path_count=path_count,
                    page_kind=kind,
                    no_text=chars <= NO_TEXT_MAX_CHARS,
                ))
            finally:
                page.close()
        text_status = classify_document(pages)
        no_text_pages = sum(1 for p in pages if p.no_text)
        image_pages = sum(1 for p in pages if p.has_large_image)
        meta = ExtractedMeta(
            pages=len(pages),
            text_pages=len(pages) - no_text_pages,
            no_text_pages=no_text_pages,
            image_pages=image_pages,
            text_status=text_status,
            has_no_text=text_status in NO_TEXT_STATUSES,
            creator=creator,
            producer=producer,
        )
        return pages, meta
    finally:
        doc.close()


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _encode_rgb_png(rgb) -> bytes:
    import numpy as np

    h, w, _ = rgb.shape
    raw = np.empty((h, w * 3 + 1), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = rgb.reshape(h, w * 3)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw.tobytes(), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def render_page_png(pdf_bytes: bytes, page: int, *, dpi: int = DEFAULT_RENDER_DPI) -> bytes:
    import pypdfium2 as pdfium

    if page < 1:
        raise ValueError("page must be >= 1")
    clamped_dpi = max(MIN_RENDER_DPI, min(MAX_RENDER_DPI, int(dpi)))
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        if page > len(doc):
            raise IndexError(f"page {page} out of range (1..{len(doc)})")
        pdf_page = doc[page - 1]
        try:
            bitmap = pdf_page.render(scale=clamped_dpi / 72.0, rev_byteorder=True)
            try:
                arr = bitmap.to_numpy()
                if bitmap.mode == "BGR":
                    rgb = arr[:, :, ::-1]
                elif bitmap.mode == "BGRA":
                    rgb = arr[:, :, [2, 1, 0]]
                elif bitmap.mode in ("RGB", "RGBA", "RGBX"):
                    rgb = arr[:, :, :3]
                else:
                    rgb = arr[:, :, :3]
                return _encode_rgb_png(rgb)
            finally:
                bitmap.close()
        finally:
            pdf_page.close()
    finally:
        doc.close()


def store_document(
    engine: Engine,
    doc: SourceDocument,
    pages: list[ExtractedPage],
    meta: ExtractedMeta,
    *,
    extractor: str = EXTRACTOR,
) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pubdate = normalize_pubdate(doc.pubdate)
    doc_row = {
        "document_id": doc.document_id,
        "source": doc.source,
        "code": doc.code,
        "pubdate": pubdate,
        "visible_at": doc.visible_at,
        "title": doc.title,
        "rel_path": doc.rel_path,
        "storage": doc.storage or STORAGE_LOCAL,
        "sha256": doc.sha256,
        "pages": meta.pages,
        "text_pages": meta.text_pages,
        "no_text_pages": meta.no_text_pages,
        "image_pages": meta.image_pages,
        "text_status": meta.text_status,
        "has_no_text": meta.has_no_text,
        "creator": meta.creator,
        "producer": meta.producer,
        "extractor": extractor,
        "indexed_at": now,
    }
    page_rows = [
        {
            "document_id": doc.document_id,
            "page": p.page,
            "heading": p.heading,
            "text": p.text,
            "chars": p.chars,
            "has_large_image": p.has_large_image,
            "max_image_ratio": p.max_image_ratio,
            "path_count": p.path_count,
            "page_kind": p.page_kind,
            "no_text": p.no_text,
        }
        for p in pages
    ]
    with engine.begin() as conn:
        stmt = sqlite_insert(IndexedDocumentRow).values(doc_row)
        conn.execute(stmt.on_conflict_do_update(
            index_elements=[IndexedDocumentRow.document_id],
            set_={k: stmt.excluded[k] for k in doc_row if k != "document_id"},
        ))
        conn.execute(delete(IndexedPageRow).where(IndexedPageRow.document_id == doc.document_id))
        if page_rows:
            conn.execute(IndexedPageRow.__table__.insert(), page_rows)


def index_document(
    engine: Engine,
    doc: SourceDocument,
    pdf_bytes: bytes,
    *,
    extractor: str = EXTRACTOR,
) -> ExtractedMeta:
    pages, meta = extract_pages(pdf_bytes, ocr=_ocr_pages(doc, pdf_bytes))
    store_document(engine, doc, pages, meta, extractor=extractor)
    return meta


def indexed_fingerprints(engine: Engine, *, extractor: str = EXTRACTOR) -> dict[str, str | None]:
    D = IndexedDocumentRow
    q = select(D.document_id, D.sha256).where(D.extractor == extractor)
    with engine.connect() as conn:
        return {row.document_id: row.sha256 for row in conn.execute(q)}


def pending_documents(
    db: Session,
    done: Mapping[str, str | None],
    *,
    codes: Iterable[str] | None = None,
    since: date | None = None,
    limit: int = 0,
    redo: bool = False,
) -> list[SourceDocument]:
    q = select(
        BriefingDocument.document_id,
        BriefingDocument.source,
        BriefingDocument.code,
        BriefingDocument.pubdate,
        BriefingDocument.title,
        BriefingDocument.rel_path,
        BriefingDocument.storage,
        BriefingDocument.sha256,
        BriefingDocument.visible_at,
    ).where(BriefingDocument.status == "saved", BriefingDocument.rel_path != "")
    if codes:
        q = q.where(BriefingDocument.code.in_(list(codes)))
    if since is not None:
        q = q.where(BriefingDocument.pubdate >= f"{since.isoformat()} 00:00:00")
    rows = db.execute(q.order_by(BriefingDocument.pubdate.desc())).all()
    best: dict[str, SourceDocument] = {}
    for r in rows:
        cur = best.get(r.document_id)
        if cur is None or source_rank(r.source) < source_rank(cur.source):
            best[r.document_id] = SourceDocument(
                document_id=r.document_id,
                source=r.source,
                code=r.code,
                pubdate=r.pubdate,
                title=r.title,
                rel_path=r.rel_path,
                storage=r.storage or STORAGE_LOCAL,
                sha256=r.sha256,
                visible_at=r.visible_at,
            )
    out: list[SourceDocument] = []
    for doc in sorted(best.values(), key=lambda d: (d.pubdate, d.document_id), reverse=True):
        if not redo and doc.document_id in done:
            prev_sha = done[doc.document_id]
            if prev_sha is None or doc.sha256 is None or prev_sha == doc.sha256:
                continue
        out.append(doc)
        if limit and len(out) >= limit:
            break
    return out


def visible_map(db: Session) -> dict[str, str | None]:
    q = select(BriefingDocument.document_id, BriefingDocument.source, BriefingDocument.visible_at).where(
        BriefingDocument.status == "saved", BriefingDocument.rel_path != ""
    )
    best: dict[str, tuple[int, str | None]] = {}
    for r in db.execute(q):
        rank = source_rank(r.source)
        if r.document_id not in best or rank < best[r.document_id][0]:
            best[r.document_id] = (rank, r.visible_at)
    return {doc_id: at for doc_id, (_rank, at) in best.items()}


def sync_visible(engine: Engine, visible: Mapping[str, str | None]) -> int:
    D = IndexedDocumentRow
    with engine.connect() as conn:
        have = {r.document_id: r.visible_at for r in conn.execute(select(D.document_id, D.visible_at))}
    changed = [(doc_id, visible[doc_id]) for doc_id, at in have.items() if doc_id in visible and visible[doc_id] != at]
    with engine.begin() as conn:
        for doc_id, at in changed:
            conn.execute(D.__table__.update().where(D.document_id == doc_id).values(visible_at=at))
    return len(changed)


BROKEN = Path(__file__).resolve().parents[2] / "config" / "market" / "briefing_broken.json"


def load_broken(path: Path = BROKEN) -> frozenset[tuple[str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("broken") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"{path}: broken must be a list")
    out: set[tuple[str, str]] = set()
    for item in items:
        doc_id, sha256, note = (str(item.get(k) or "").strip() for k in ("document_id", "sha256", "note"))
        if not doc_id or len(sha256) != 64 or not note:
            raise ValueError(f"{path}: each entry needs document_id, sha256 (64 hex) and note")
        out.add((doc_id, sha256))
    return frozenset(out)


def _to_indexed_doc(row) -> IndexedDocument:
    return IndexedDocument(
        document_id=row.document_id,
        source=row.source,
        code=row.code,
        pubdate=row.pubdate,
        title=row.title,
        rel_path=row.rel_path,
        storage=row.storage,
        pages=row.pages,
        text_pages=row.text_pages,
        no_text_pages=row.no_text_pages,
        image_pages=row.image_pages,
        text_status=row.text_status,
        has_no_text=bool(row.has_no_text),
        extractor=row.extractor,
    )


def list_documents(
    engine: Engine | None = None,
    *,
    code: str | None = None,
    since: date | None = None,
    until: date | None = None,
    as_of: datetime | str | None = None,
    limit: int = 200,
) -> list[IndexedDocument]:
    D = IndexedDocumentRow
    conds = []
    if code is not None:
        conds.append(D.code == code)
    if since is not None:
        conds.append(D.pubdate >= f"{since.isoformat()} 00:00:00")
    if until is not None:
        conds.append(D.pubdate < f"{(until + timedelta(days=1)).isoformat()} 00:00:00")
    if as_of is not None:
        conds.append(visible_as_of(_seen(D), as_of))
    q = select(D).order_by(D.pubdate.desc(), D.document_id.desc())
    if conds:
        q = q.where(and_(*conds))
    if limit:
        q = q.limit(limit)
    eng = engine or read_engine()
    with eng.connect() as conn:
        return [_to_indexed_doc(row) for row in conn.execute(q)]


def get_document(
    document_id: str,
    *,
    as_of: datetime | str | None = None,
    engine: Engine | None = None,
) -> IndexedDocument | None:
    D = IndexedDocumentRow
    conds = [D.document_id == document_id]
    if as_of is not None:
        conds.append(visible_as_of(_seen(D), as_of))
    eng = engine or read_engine()
    with eng.connect() as conn:
        row = conn.execute(select(D).where(and_(*conds))).first()
        return _to_indexed_doc(row) if row is not None else None


def get_documents_map(
    document_ids: Iterable[str],
    *,
    engine: Engine | None = None,
) -> dict[str, IndexedDocument]:
    ids = list(dict.fromkeys(i for i in document_ids if i))
    if not ids:
        return {}
    D = IndexedDocumentRow
    eng = engine or read_engine()
    out: dict[str, IndexedDocument] = {}
    with eng.connect() as conn:
        for start in range(0, len(ids), 400):
            chunk = ids[start: start + 400]
            for row in conn.execute(select(D).where(D.document_id.in_(chunk))):
                out[row.document_id] = _to_indexed_doc(row)
    return out


def get_toc(
    document_id: str,
    *,
    as_of: datetime | str | None = None,
    engine: Engine | None = None,
) -> list[TocEntry]:
    D = IndexedDocumentRow
    P = IndexedPageRow
    conds = [P.document_id == document_id, D.document_id == P.document_id]
    if as_of is not None:
        conds.append(visible_as_of(_seen(D), as_of))
    q = (
        select(P.page, P.heading, P.text, P.chars, P.page_kind, P.has_large_image, P.no_text)
        .join(D, D.document_id == P.document_id)
        .where(and_(*conds))
        .order_by(P.page.asc())
    )
    eng = engine or read_engine()
    with eng.connect() as conn:
        return [
            TocEntry(
                page=r.page,
                heading=r.heading,
                chars=r.chars,
                page_kind=r.page_kind,
                has_large_image=bool(r.has_large_image),
                no_text=bool(r.no_text),
                excerpt=make_excerpt(r.text, r.heading),
            )
            for r in conn.execute(q)
        ]


def get_page(
    document_id: str,
    page: int,
    *,
    as_of: datetime | str | None = None,
    engine: Engine | None = None,
) -> PageContent | None:
    D = IndexedDocumentRow
    P = IndexedPageRow
    conds = [P.document_id == document_id, P.page == page, D.document_id == P.document_id]
    if as_of is not None:
        conds.append(visible_as_of(_seen(D), as_of))
    q = (
        select(
            D.document_id, D.code, D.pubdate, D.title, D.pages,
            P.page, P.heading, P.text, P.chars, P.page_kind, P.has_large_image, P.no_text, P.path_count,
        )
        .join(D, D.document_id == P.document_id)
        .where(and_(*conds))
    )
    eng = engine or read_engine()
    with eng.connect() as conn:
        r = conn.execute(q).first()
        if r is None:
            return None
        return PageContent(
            document_id=r.document_id,
            code=r.code,
            pubdate=r.pubdate,
            title=r.title,
            page=r.page,
            total_pages=r.pages,
            heading=r.heading,
            text=r.text,
            chars=r.chars,
            page_kind=r.page_kind,
            has_large_image=bool(r.has_large_image),
            no_text=bool(r.no_text),
            path_count=int(r.path_count or 0),
        )


def _snippet(body: str, terms: list[str]) -> str:
    lowered = body.lower()
    at = min((i for i in (lowered.find(t.lower()) for t in terms) if i >= 0), default=0)
    start = max(0, at - SNIPPET_CHARS)
    end = at + SNIPPET_CHARS * 2
    chunk = HSPACE.sub(" ", body[start:end].replace("\n", " ")).strip()
    return ("…" if start else "") + chunk + ("…" if end < len(body) else "")


def search(
    query: str,
    *,
    code: str | None = None,
    document_id: str | None = None,
    since: date | None = None,
    until: date | None = None,
    as_of: datetime | str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
    engine: Engine | None = None,
) -> list[SearchHit]:
    terms = norm_text(query).split()
    if not terms:
        raise ValueError("query is empty")
    D = IndexedDocumentRow
    P = IndexedPageRow
    conds = [D.document_id == P.document_id]
    long_terms = [t for t in terms if len(t) >= TRIGRAM]
    if long_terms:
        match = " ".join('"' + t.replace('"', '""') + '"' for t in long_terms)
        conds.append(
            P.id.in_(
                select(text("rowid"))
                .select_from(text("pages_fts"))
                .where(text("pages_fts MATCH :match").bindparams(match=match))
            )
        )
    for t in terms:
        if len(t) < TRIGRAM:
            lowered = t.lower()
            conds.append(
                or_(
                    func.lower(P.text).contains(lowered, autoescape=True),
                    func.lower(P.heading).contains(lowered, autoescape=True),
                )
            )
    if code is not None:
        conds.append(D.code == code)
    if document_id is not None:
        conds.append(D.document_id == document_id)
    if since is not None:
        conds.append(D.pubdate >= f"{since.isoformat()} 00:00:00")
    if until is not None:
        conds.append(D.pubdate < f"{(until + timedelta(days=1)).isoformat()} 00:00:00")
    if as_of is not None:
        conds.append(visible_as_of(_seen(D), as_of))
    q = (
        select(
            D.document_id, D.code, D.pubdate, D.title,
            P.page, P.heading, P.text, P.page_kind, P.has_large_image, P.no_text,
        )
        .join(D, D.document_id == P.document_id)
        .where(and_(*conds))
        .order_by(D.pubdate.desc(), D.document_id.desc(), P.page.asc())
        .limit(limit)
    )
    eng = engine or read_engine()
    with eng.connect() as conn:
        return [
            SearchHit(
                document_id=r.document_id,
                code=r.code,
                pubdate=r.pubdate,
                title=r.title,
                page=r.page,
                heading=r.heading,
                snippet=_snippet(r.text or r.heading, terms),
                page_kind=r.page_kind,
                has_large_image=bool(r.has_large_image),
                no_text=bool(r.no_text),
            )
            for r in conn.execute(q)
        ]


def read_pdf(
    document_id: str,
    *,
    as_of: datetime | str | None = None,
    engine: Engine | None = None,
    root: Path | None = None,
    remote_get: RemoteGet | None = None,
    environ: Mapping[str, str] | None = None,
) -> bytes:
    doc = get_document(document_id, as_of=as_of, engine=engine)
    if doc is None:
        raise FileNotFoundError(f"document_id {document_id} が見つからない")
    return read_briefing(
        doc.rel_path,
        storage=doc.storage,
        root=root,
        remote_get=remote_get,
        environ=environ,
    )


def render_page(
    document_id: str,
    page: int,
    *,
    dpi: int = DEFAULT_RENDER_DPI,
    as_of: datetime | str | None = None,
    engine: Engine | None = None,
    root: Path | None = None,
    remote_get: RemoteGet | None = None,
    environ: Mapping[str, str] | None = None,
) -> bytes:
    pdf = read_pdf(
        document_id,
        as_of=as_of,
        engine=engine,
        root=root,
        remote_get=remote_get,
        environ=environ,
    )
    return render_page_png(pdf, page, dpi=dpi)


def stats(engine: Engine) -> dict[str, int]:
    D = IndexedDocumentRow
    P = IndexedPageRow
    with engine.connect() as conn:
        docs = int(conn.scalar(select(func.count()).select_from(D)) or 0)
        pages = int(conn.scalar(select(func.count()).select_from(P)) or 0)
        no_text_docs = int(conn.scalar(select(func.count()).select_from(D).where(D.has_no_text.is_(True))) or 0)
        no_text_pages = int(conn.scalar(select(func.count()).select_from(P).where(P.no_text.is_(True))) or 0)
        by_status = {
            st: int(cnt)
            for st, cnt in conn.execute(select(D.text_status, func.count()).group_by(D.text_status))
        }
    return {
        "documents": docs,
        "pages": pages,
        "no_text_documents": no_text_docs,
        "no_text_pages": no_text_pages,
        **by_status,
    }
