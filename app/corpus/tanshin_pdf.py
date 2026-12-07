from __future__ import annotations

import gzip
from collections import Counter
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.corpus import JST, Document, Source
from app.corpus.plain import FOOTNOTE, squash
from app.corpus.tanshin import PART
from app.corpus.tanshin_sections import split
from app.models import TdnetPdfDocument, XbrlDocument, XbrlFiling
from app.xbrl.pdf import Page, garbled_page_indexes, read_pages

EXTRACTOR = "tanshin-pdf-2"
DOC_TYPES = ("annual", "quarterly")
DISCLOSURE_NO = 14
ATTACHMENT = re.compile(r"[○◯〇●■□◆◇・]?[【〔\[(（<＜]?(添付資料の?)?目次[】〕\])）>＞]?")
TOC_ENTRY = re.compile(r"[…‥・.･·⋯]{3,}\s*(?:[PpＰｐ][.．]?)?[\d\-－―‐−—\s]*$")
UNIT = re.compile(r"^[(（]\s*単位\s*[:：]?[^)）]*[)）]$")
PARAGRAPH_HEAD = re.compile(
    r"^[①-⑳⑴-⒇❶-❿■□●○◆◇・※【〔\[＜<]"
    r"|^[(（]\s*[0-9０-９a-zA-Zａ-ｚア-ンｱ-ﾝ一二三四五六七八九十イロハニホヘト]{1,3}\s*[)）]"
    r"|^[0-9０-９一二三四五六七八九十]{1,2}[.．、](?![0-9０-９])"
    r"|^[(（][^)）]*[)）]$"
)
PAGE_NUMBER = re.compile(r"[-－―‐−—ー]*[(（]?[PpＰｐ]?[.．]?\d{1,4}[)）]?[-－―‐−—ー]*")
HEADER_BAND = 60.0
FOOTER_BAND = 780.0
CELL_GAP = 2.0
SPACE_GAP = 0.25
FULL_LINE = 2.0
INDENT = 0.5
LONG_ROW = 20
NARROW_BLOCK = 0.92
SAME_EDGE = 0.3
SUPERSCRIPT = 0.6
BOX_JOIN = 6.0
BOX_MAX_HEIGHT = 500.0
TABLE_BOX_CELL_SHARE = 0.3
LABEL_PITCH = 2.5
LABEL_MAX_CHARS = 40
NUMBERS = re.compile(r"[\d,.\-－―‐−—△▲%％()（）]+")
HEADING = re.compile(r"^[(（]\s*[0-9０-９]{1,2}\s*[)）]|^[0-9０-９]{1,2}\s*[.．]|^[【〔]")
_SVG = re.compile(r"<svg\b.*?</svg>", re.S)
_PATH = re.compile(r'<path d="([^"]*)"')
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class _Row:
    text: str
    x0: float
    x1: float
    base: float
    size: float
    table: bool
    head: bool


@dataclass(frozen=True)
class _Box:
    x0: float
    top: float
    x1: float
    bottom: float

    def holds(self, row: _Row) -> bool:
        return (self.top <= row.base <= self.bottom + row.size
                and row.x0 >= self.x0 - row.size and row.x1 <= self.x1 + row.size)


def _rows(page: Page) -> list[_Row]:
    return [r for r in map(_row, page.lines) if r is not None]


def _row(line) -> _Row | None:
    words = [w for w in line.words if w.text.strip()]
    if not words:
        return None
    parts = [words[0].text]
    widest = 0.0
    for prev, word in zip(words, words[1:]):
        gap = word.x0 - prev.x1
        widest = max(widest, gap)
        parts.append((" " if gap > SPACE_GAP * word.size else "") + word.text)
    size = max(w.size for w in words)
    text = "".join(parts).strip()
    table = widest > CELL_GAP * size or bool(TOC_ENTRY.search(text) or UNIT.match(text) or NUMBERS.fullmatch(_compact(text)))
    first = words[0].text
    lead = first[:len(first) - len(first.lstrip())]
    x0 = words[0].x0 + sum(1.0 if ch == "　" else 0.5 for ch in lead) * words[0].size
    return _Row(text, x0, words[-1].x1, line.base, size, table, bool(PARAGRAPH_HEAD.match(text)))


def _boxes(svg: str) -> list[_Box]:
    shapes = []
    for d in _PATH.findall(svg):
        nums = [float(n) for n in _NUMBER.findall(d)]
        xs, ys = nums[0::2], nums[1::2]
        if xs and ys and max(ys) - min(ys) <= BOX_MAX_HEIGHT:
            shapes.append(_Box(min(xs), min(ys), max(xs), max(ys)))
    merged: list[_Box] = []
    for s in sorted(shapes, key=lambda b: b.top):
        last = merged[-1] if merged else None
        if last and s.top <= last.bottom + BOX_JOIN and s.x0 < last.x1 and s.x1 > last.x0:
            merged[-1] = _Box(min(last.x0, s.x0), last.top, max(last.x1, s.x1), max(last.bottom, s.bottom))
        else:
            merged.append(s)
    return merged


def _mark_tables(rows: list[_Row], boxes: list[_Box]) -> list[_Row]:
    tables = []
    for box in boxes:
        inside = [r for r in rows if box.holds(r)]
        if inside and sum(r.table for r in inside) >= TABLE_BOX_CELL_SHARE * len(inside):
            tables.append(box)
    return [replace(r, table=True) if any(b.holds(r) for b in tables) else r for r in rows]


def _mark_labels(rows: list[_Row]) -> list[_Row]:
    out = list(rows)
    i = 0
    while i < len(rows):
        if rows[i].table:
            i += 1
            continue
        j = i
        while j < len(rows) and not rows[j].table:
            j += 1
        chain = rows[max(i - 1, 0):j + 1]
        tight = all(0 < b.base - a.base <= LABEL_PITCH * b.size for a, b in zip(chain, chain[1:]))
        labels = all(len(r.text) < LABEL_MAX_CHARS and not HEADING.match(r.text) for r in rows[i:j])
        if 0 < i and j < len(rows) and tight and labels:
            out[i:j] = [replace(r, table=True) for r in rows[i:j]]
        i = j
    return out


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _strip_bands(pages: list[list[_Row]]) -> list[_Row]:
    def band(r: _Row) -> bool:
        return r.base < HEADER_BAND or r.base > FOOTER_BAND

    seen: dict[str, int] = {}
    for rows in pages:
        for key in {_compact(r.text) for r in rows if band(r)}:
            seen[key] = seen.get(key, 0) + 1
    return [r for rows in pages for r in rows
            if not (band(r) and (seen[_compact(r.text)] > 1 or PAGE_NUMBER.fullmatch(_compact(r.text))))]


def _drop_superscripts(rows: list[_Row]) -> list[_Row]:
    return [r for r, below in zip(rows, [*rows[1:], None])
            if not (below and r.size <= SUPERSCRIPT * below.size and 0 < below.base - r.base < below.size)]


def _right_edge(rows: list[_Row]) -> float:
    ends = Counter(round(r.x1) for r in rows if not r.table and len(r.text) >= LONG_ROW)
    return float(ends.most_common(1)[0][0]) if ends else 0.0


def _paragraphs(rows: list[_Row]) -> list[str]:
    right = _right_edge(rows)
    out: list[str] = []
    para: list[_Row] = []

    def flush() -> None:
        if para:
            out.append(squash("".join(r.text for r in para)))
            para.clear()

    for row in rows:
        if row.table:
            flush()
            continue
        if para:
            prev = para[-1]
            same = SAME_EDGE * prev.size
            neighbour = para[-2] if len(para) > 1 else row
            full = (prev.x1 >= right - FULL_LINE * prev.size
                    or prev.x1 >= NARROW_BLOCK * right and abs(prev.x1 - neighbour.x1) <= same)
            moved = len(para) > 1 and abs(row.x0 - para[1].x0) > INDENT * row.size
            if not full or moved or row.head:
                flush()
        para.append(row)
    flush()
    return out


def _attachment(rows: list[_Row]) -> list[_Row]:
    for i, row in enumerate(rows):
        if ATTACHMENT.fullmatch(_compact(row.text)):
            return [replace(row, table=False), *rows[i + 1:]]
    for i, row in enumerate(rows):
        if TOC_ENTRY.search(row.text):
            return rows[i:]
    return []


def text(raw_html: str) -> str:
    read = read_pages(raw_html)
    garbled = set(garbled_page_indexes(read))
    pages = [_mark_tables(_rows(page), _boxes(svg))
             for page, svg in zip(read, _SVG.findall(raw_html)) if page.index not in garbled]
    paras = _paragraphs(_mark_labels(_drop_superscripts(_attachment(_strip_bands(pages)))))
    return "\n".join(p for p in paras if p and not FOOTNOTE.match(p))


def _zip_disclosures(db: Session) -> set[str]:
    q = select(XbrlFiling.doc_id).where(
        XbrlFiling.source == Source.TDNET.value,
        XbrlFiling.id.in_(select(XbrlDocument.filing_id).where(XbrlDocument.part == PART)),
    )
    return {doc_id[-DISCLOSURE_NO:] for doc_id in db.scalars(q)}


def pending(db: Session, done: set[str], *, since: date | None, limit: int) -> list[XbrlFiling]:
    q = (
        select(XbrlFiling)
        .join(TdnetPdfDocument, TdnetPdfDocument.disclosure_no == XbrlFiling.doc_id)
        .where(XbrlFiling.source == "tdnet_pdf", XbrlFiling.doc_type.in_(DOC_TYPES), TdnetPdfDocument.status == "ok")
        .order_by(XbrlFiling.submitted_at.desc(), XbrlFiling.id.desc())
    )
    if since is not None:
        q = q.where(XbrlFiling.submitted_at >= datetime.combine(since, datetime.min.time()))
    skip = done | _zip_disclosures(db)
    out = [f for f in db.scalars(q) if f.doc_id not in skip]
    return out[:limit] if limit else out


def document(db: Session, filing: XbrlFiling) -> Document:
    blob = db.scalar(select(TdnetPdfDocument.html_gz).where(TdnetPdfDocument.disclosure_no == filing.doc_id))
    body = text(gzip.decompress(blob).decode("utf-8", "replace"))
    return Document(
        Source.TDNET, filing.doc_id, filing.code, filing.doc_type,
        filing.submitted_at.replace(tzinfo=JST), EXTRACTOR, split(body),
        period_type=filing.period_type, period_end=filing.fiscal_year_end,
        is_amendment=bool(filing.is_amendment),
    )
