from __future__ import annotations

import ctypes
import re
import statistics
from dataclasses import dataclass

from app.market.briefing_text import join_chars, norm_text

TOP_BAND = 0.30
LEFT_BAND = 0.60
GAP_SPLIT = 2.5
BREADCRUMB_GAP = 1.8
BREADCRUMB_GROWTH = 1.2
SAME_SIZE = 0.10
CONTINUATION_GAP = 1.6
MAX_TITLE_ROWS = 2
BOOKMARK_COVERAGE = 0.8
DEVICE_SCALE = 4

_WORD = re.compile(r"[A-Za-z぀-ヿ㐀-鿿]")
_NOISE = re.compile(r"©|copyright|all rights reserved", re.I)
_FOOTNOTE = re.compile(r"\s*(?:※\s*\d*\s*)+$")
_PRIVATE_USE = re.compile(r"[-]")
_SLIDE_NUMBER = re.compile(r"^\s*(?:スライド(?:番号)?|slide(?:\s*number)?)\s*\d+\s*[:：]?\s*", re.I)
_NOTE = re.compile(r"^[※*＊]")


@dataclass(frozen=True)
class _Line:
    text: str
    size: float
    top: float
    left: float
    weight: int


def bookmark_titles(doc) -> dict[int, str]:
    titled: dict[int, str] = {}
    marked: set[int] = set()
    for bookmark in doc.get_toc():
        dest = bookmark.get_dest()
        index = dest.get_index() if dest is not None else None
        if index is None or not 0 <= index < len(doc) or index in marked:
            continue
        marked.add(index)
        text = _SLIDE_NUMBER.sub("", norm_text(bookmark.get_title())).strip()
        if _WORD.search(text):
            titled[index] = text
    return titled if len(doc) and len(marked) >= BOOKMARK_COVERAGE * len(doc) else {}


def _lines(page, textpage, chars: list[str]) -> list[_Line]:
    import pypdfium2.raw as pdfium_c

    width, height = page.get_width(), page.get_height()
    rect = pdfium_c.FS_RECTF()
    dev_x, dev_y = ctypes.c_int(), ctypes.c_int()

    def device(x: float, y: float) -> tuple[float, float]:
        pdfium_c.FPDF_PageToDevice(
            page.raw, 0, 0, int(width * DEVICE_SCALE), int(height * DEVICE_SCALE), 0, x, y, dev_x, dev_y,
        )
        return dev_x.value / DEVICE_SCALE, dev_y.value / DEVICE_SCALE

    lines: list[_Line] = []

    def emit(start: int, end: int, sizes: list[float], tops: list[float], lefts: list[float]) -> None:
        text = _PRIVATE_USE.sub("", norm_text(join_chars(chars[start:end]))).strip()
        if text and sizes:
            lines.append(_Line(text, statistics.median(sizes), min(tops), min(lefts), len(sizes)))

    def split_row(start: int, end: int) -> None:
        seg = start
        sizes: list[float] = []
        tops: list[float] = []
        lefts: list[float] = []
        prev_right: float | None = None
        for i in range(start, end):
            if not chars[i].strip() or not pdfium_c.FPDFText_GetLooseCharBox(textpage.raw, i, rect):
                continue
            x0, y0 = device(rect.left, rect.top)
            x1, y1 = device(rect.right, rect.bottom)
            left, right = min(x0, x1), max(x0, x1)
            if prev_right is not None and sizes and left - prev_right > GAP_SPLIT * statistics.median(sizes):
                emit(seg, i, sizes, tops, lefts)
                seg, sizes, tops, lefts = i, [], [], []
            sizes.append(abs(y1 - y0))
            tops.append(min(y0, y1))
            lefts.append(left)
            prev_right = right
        emit(seg, end, sizes, tops, lefts)

    start = 0
    for i, ch in enumerate(chars):
        if ch in ("\r", "\n"):
            split_row(start, i)
            start = i + 1
    split_row(start, len(chars))
    return lines


def _row(line: _Line) -> int:
    return round(line.top / 4)


def slide_title(page, textpage, chars: list[str]) -> str | None:
    lines = _lines(page, textpage, chars)
    if not lines:
        return None
    width, height = page.get_width(), page.get_height()
    body = statistics.median([line.size for line in lines for _ in range(line.weight)])
    cands = [
        line for line in lines
        if line.top <= height * TOP_BAND and line.left < width * LEFT_BAND and line.size >= body
        and len(_WORD.findall(line.text)) >= 2 and not _NOISE.search(line.text) and not _NOTE.match(line.text)
    ]
    if not cands:
        return None
    best = min(cands, key=lambda line: (_row(line), line.left))
    larger_below = [
        line for line in cands
        if 0 < line.top - best.top <= BREADCRUMB_GAP * best.size + line.size and line.size >= BREADCRUMB_GROWTH * best.size
    ]
    if larger_below:
        best = min(larger_below, key=lambda line: (_row(line), line.left))
    group = [best]
    rows = 1
    for line in sorted(cands, key=lambda line: line.top):
        if line is best or abs(line.size - best.size) > SAME_SIZE * best.size:
            continue
        same_row = abs(line.top - best.top) <= 0.5 * best.size
        continued = (
            rows < MAX_TITLE_ROWS and abs(line.left - best.left) <= best.size
            and 0 < line.top - group[-1].top <= CONTINUATION_GAP * best.size
        )
        if same_row or continued:
            group.append(line)
            rows += continued
    group.sort(key=lambda line: (round(line.top / (0.5 * best.size)), line.left))
    return _FOOTNOTE.sub("", " ".join(line.text for line in group)).strip() or None
