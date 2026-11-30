from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from decimal import Decimal
from html.parser import HTMLParser

ROW_TOL = 2.0
COL_TOL = 3.0
COL_MERGE = 8.0

_NUM = r"(?:\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+\.\d+)"
_YEN_SEN = rf"{_NUM}\s*円\s*\d{{2}}\s*銭"
_YEN_SEN_VALUE = re.compile(rf"^({_NUM})円(\d{{2}})銭$")
_YEN_SEN_YEN = re.compile(rf"[△▲(]*\s*{_NUM}")
_YEN_UNIT_HEADER = re.compile(r"^[（(]*円銭?[)）]*$")
_SEN_UNIT_HEADER = re.compile(r"^[（(]*銭[)）]*$")
_MONEY_UNIT_HEADER = re.compile(r"百万円|千円|億円|兆円")
_AMOUNT = re.compile(
    rf"[△▲]\s*{_NUM}(?:\s*[~～〜](?!\s*[△▲\d]))?"
    rf"|\(\s*{_NUM}\s*\)"
    rf"|{_NUM}[~～〜]{_NUM}"
    rf"|{_NUM}[%％]?\s*[~～〜]"
    rf"|[~～〜]\s*[△▲]?\s*{_NUM}[%％]?"
    rf"|{_YEN_SEN}"
    rf"|{_NUM}[%％]?"
    rf"|[―－−—-]"
    rf"|未定"
    rf"|[~～〜]"
)
_TILDE = "~～〜"
_TILDE_TOL = 30.0
_RANGE = re.compile(rf"^({_NUM})\s*[~～〜]\s*({_NUM})$")
_NIL = {"―", "－", "-", "−", "—", "未定"}
_UNIT_NOTE = re.compile(r"単位|百万円|千円|億円|兆円|円銭|百万円未満")
_TICKER_PAREN = re.compile(r"^\(\s*\d{4}\s*\)$")
_PAGE_NUMBER = re.compile(r"^[-－―‐−—]?\d{1,3}[-－―‐−—]?$")
_FURNITURE_PAGES = 3
_FURNITURE_TOL = 3.0
_FURNITURE_TOP = 60.0
_FURNITURE_BOTTOM = 780.0
_HEADER_NOTE = re.compile(r"表示は|^\(注|[＝=]")
_NOTE_LINE = re.compile(r"^(\(注|※|\(参考\)|[＝=])")
_FORMULA_LINE = re.compile(r"=|^[\-‐−—―](?=[^\d\-‐−—―])")
_NOTE_MARK = re.compile(r"※\s*\d{0,2}(?:\s*[,、]\s*※\s*\d{0,2})*(?=\s|$)|[（(]注\d{0,2}[)）](?=[△▲]?\d)")
_AMOUNT_GAP = re.compile(r"^[\s円銭]+$")
_AMOUNT_PREV = set("△▲~～〜")
_HEADER_PROSE_LEN = 40
_GARBLED_RATIO = 0.5
_GARBLED_MIN_CHARS = 30
_OUTLINE_MIN_DRAWINGS = 80
_DRAWING_TAGS = frozenset({"path", "line"})
_HEADER_REACH = 80.0
_PERCENT_UNIT = frozenset({"%", "(%)"})
_HEADER_UNIT_CHAR = frozenset({"%", "円", "銭"})
_SPAN_MIN_CHARS = 3
_SPAN_CAPTION = re.compile(r"第[123]四半期|通期|業績予想")
_SNAP_SKIP = re.compile(r"^[年月日]$|^\d{1,4}$|[~～〜]|^\d+年|月期|月末")
_CONTINUES = re.compile(r"(及び|並びに|又は|に|の|・|、|帰属する|係る|対する)$")
_TAIL = re.compile(r"^純?損失|^額|^増減額?[（(]△は|^[（(]予想")
_ROW_ROLE = re.compile(r"^(前回|今回|前期|通期|増減|第[123]四半期|(当|前|次)期)")
_HEADER_ROW_LABEL = re.compile(r"^(前回|今回|増減|前期実績)")
_UNDER_ROW = re.compile(r"^(前回|今回|実績)")
_BARE_NOTE_MARK = re.compile(r"(※\d{0,2})+")

_LABEL_BELOW_RATIO = 1.5


def _is_row_role(compact: str) -> bool:
    return bool(_ROW_ROLE.match(compact)) and not _TAIL.search(compact)


class PdfLayoutError(ValueError):
    pass


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    x1: float
    base: float
    size: float
    bold: bool


@dataclass(frozen=True)
class Line:
    base: float
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return "".join(word.text for word in self.words)


@dataclass(frozen=True)
class Page:
    index: int
    lines: tuple[Line, ...]
    drawings: int = 0


@dataclass(frozen=True)
class Amount:
    value: Decimal | None
    upper: Decimal | None
    x1: float
    x0: float = 0.0
    tilde: bool = False
    upper_mark: bool = False


@dataclass(frozen=True)
class Column:
    x0: float
    x1: float
    headers: tuple[str, ...]


@dataclass(frozen=True)
class GridRow:
    label: str
    cells: tuple[Amount | None, ...]


@dataclass(frozen=True)
class Grid:
    unit_note: str | None
    columns: tuple[Column, ...]
    rows: tuple[GridRow, ...]


class _SvgTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pages: list[list[Word]] = []
        self.drawings: list[int] = []
        self._words: list[Word] | None = None
        self._attrs: dict[str, str] | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "svg":
            self._words = []
            self.pages.append(self._words)
            self.drawings.append(0)
            return
        if tag in _DRAWING_TAGS and self.drawings:
            self.drawings[-1] += 1
            return
        if tag == "text" and self._words is not None:
            self._attrs = {key.lower(): value or "" for key, value in attrs}
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "text" and self._attrs is not None and self._words is not None:
            self._emit()
        if tag == "svg":
            self._words = None

    def handle_data(self, data: str) -> None:
        if self._attrs is not None:
            self._buf.append(data)

    def _emit(self) -> None:
        attrs = self._attrs or {}
        self._attrs = None
        text = "".join(self._buf)
        self._buf = []
        if text == "":
            return
        try:
            x0 = float(attrs.get("x", "0"))
            base = float(attrs.get("y", "0"))
            size = float(attrs.get("font-size", "10") or "10")
        except ValueError:
            return
        length = attrs.get("textlength")
        try:
            width = float(length) if length else max(len(text) * size * 0.5, 0.1)
        except ValueError:
            width = max(len(text) * size * 0.5, 0.1)
        weight = (attrs.get("font-weight") or "").lower()
        bold = weight == "bold" or (weight.isdigit() and int(weight) >= 600)
        assert self._words is not None
        self._words.append(Word(text, x0, x0 + width, base, size, bold))


def read_pages(html: str) -> list[Page]:
    parser = _SvgTextParser()
    parser.feed(html)
    parser.close()
    pages: list[Page] = []
    for index, (words, n_draw) in enumerate(zip(parser.pages, parser.drawings)):
        pages.append(Page(index, _group_lines(words), n_draw))
    return _strip_furniture(pages)


def _furniture_key(line: Line) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", line.text))


def _strip_furniture(pages: list[Page]) -> list[Page]:
    seen: dict[str, list[tuple[int, float]]] = {}
    for page in pages:
        for line in page.lines:
            seen.setdefault(_furniture_key(line), []).append((page.index, line.base))

    def repeated(line: Line) -> bool:
        hits = seen.get(_furniture_key(line), [])
        if _FURNITURE_TOP < line.base < _FURNITURE_BOTTOM:
            return False
        near = {index for index, base in hits if abs(base - line.base) <= _FURNITURE_TOL}
        return len(near) >= _FURNITURE_PAGES

    def page_number(line: Line) -> bool:
        if not _PAGE_NUMBER.fullmatch(_furniture_key(line)):
            return False
        return not (_FURNITURE_TOP < line.base < _FURNITURE_BOTTOM)

    out: list[Page] = []
    for page in pages:
        kept = tuple(
            line for line in page.lines
            if not page_number(line) and not repeated(line)
        )
        out.append(Page(page.index, kept, page.drawings))
    return out


def _is_expected_char(ch: str) -> bool:
    if ch.isascii():
        return True
    code = ord(ch)
    if 0x3000 <= code <= 0x30FF:
        return True
    if 0x4E00 <= code <= 0x9FFF:
        return True
    if 0xFF00 <= code <= 0xFFEF:
        return True
    if 0x2000 <= code <= 0x206F:
        return True
    if 0x2190 <= code <= 0x21FF:
        return True
    if 0x2460 <= code <= 0x24FF:
        return True
    if 0x2500 <= code <= 0x25FF:
        return True
    if 0x3200 <= code <= 0x33FF:
        return True
    if 0x2E80 <= code <= 0x2EFF:
        return True
    if 0x31C0 <= code <= 0x31FF:
        return True
    if 0x00A0 <= code <= 0x024F:
        return True
    return False


def _page_chars(page: Page) -> int:
    return sum(1 for line in page.lines for ch in line.text if not ch.isspace())


def garbled_ratio(page: Page) -> float:
    chars = _page_chars(page)
    if chars < _GARBLED_MIN_CHARS:
        return 0.0
    bad = sum(1 for line in page.lines for ch in line.text if not ch.isspace() and not _is_expected_char(ch))
    return bad / chars


def outlined_page(page: Page) -> bool:
    return _page_chars(page) < _GARBLED_MIN_CHARS and page.drawings >= _OUTLINE_MIN_DRAWINGS


def garbled_page_indexes(pages: list[Page]) -> list[int]:
    return [
        page.index for page in pages
        if garbled_ratio(page) >= _GARBLED_RATIO or outlined_page(page)
    ]


def _format_page_ranges(indexes: list[int]) -> str:
    if not indexes:
        return ""
    pages = [index + 1 for index in indexes]
    ranges: list[str] = []
    start = prev = pages[0]
    for number in pages[1:]:
        if number == prev + 1:
            prev = number
            continue
        ranges.append(f"{start}-{prev}" if start != prev else str(start))
        start = prev = number
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def format_garbled_pages(indexes: list[int]) -> str:
    ranges = _format_page_ranges(indexes)
    return f"garbled pages={ranges}" if ranges else ""


def textless_page_indexes(pages: list[Page], *, exclude: list[int] | None = None) -> list[int]:
    skip = set(exclude or ())
    return [
        page.index for page in pages
        if page.index >= 1 and page.index not in skip and _page_chars(page) == 0
    ]


def format_textless_pages(indexes: list[int]) -> str:
    ranges = _format_page_ranges(indexes)
    return f"textless pages={ranges}" if ranges else ""


def _group_lines(words: list[Word]) -> tuple[Line, ...]:
    ordered = sorted(words, key=lambda word: (word.base, word.x0))
    groups: list[list[Word]] = []
    for word in ordered:
        if groups and abs(groups[-1][0].base - word.base) <= ROW_TOL:
            groups[-1].append(word)
        else:
            groups.append([word])
    lines: list[Line] = []
    for group in groups:
        group.sort(key=lambda word: word.x0)
        base = sum(word.base for word in group) / len(group)
        lines.append(Line(base, tuple(group)))
    return tuple(lines)


def _line_string(line: Line) -> tuple[str, list[tuple[int, int, Word]]]:
    parts: list[str] = []
    spans: list[tuple[int, int, Word]] = []
    pos = 0
    for index, word in enumerate(line.words):
        if index:
            parts.append(" ")
            pos += 1
        text = unicodedata.normalize("NFKC", word.text)
        parts.append(text)
        spans.append((pos, pos + len(text), word))
        pos += len(text)
    return "".join(parts), spans


def _x0_at(spans: list[tuple[int, int, Word]], index: int) -> float:
    for start, end, word in spans:
        if start <= index < end:
            return word.x0
    return spans[-1][2].x0


def _x1_at(spans: list[tuple[int, int, Word]], index: int) -> float:
    for start, end, word in spans:
        if start < index <= end or (index == start == end):
            return word.x1
        if start <= index < end:
            return word.x1
    return spans[-1][2].x1


def _decimal(raw: str) -> Decimal:
    return Decimal(raw.replace(",", "").replace(" ", ""))


def _parse_amount(raw: str, x1: float, x0: float = 0.0) -> Amount:
    text = re.sub(r"\s+", "", raw).replace("％", "%").replace("%", "")
    if text in _NIL:
        return Amount(None, None, x1, x0)
    if text in _TILDE:
        return Amount(None, None, x1, x0, tilde=True)
    if text[0] in _TILDE:
        upper = _parse_amount(text[1:], x1, x0)
        return Amount(upper.value, None, x1, x0, upper_mark=True)
    if text[-1] in _TILDE:
        lower = _parse_amount(text[:-1], x1, x0)
        return Amount(lower.value, None, x1, x0, tilde=True)
    found = _RANGE.match(text)
    if found:
        return Amount(_decimal(found.group(1)), _decimal(found.group(2)), x1, x0)
    yen_sen = _YEN_SEN_VALUE.fullmatch(text)
    if yen_sen:
        value = _decimal(yen_sen.group(1)) + _decimal(yen_sen.group(2)) / Decimal(100)
        return Amount(value, None, x1, x0)
    negative = False
    body = text
    if body[:1] in "△▲":
        negative = True
        body = body[1:]
    elif body.startswith("(") and body.endswith(")"):
        negative = True
        body = body[1:-1]
    value = _decimal(body)
    if negative:
        value = -value
    return Amount(value, None, x1, x0)


def _mask_note_marks(text: str) -> str:
    return _NOTE_MARK.sub(lambda match: " " * len(match.group(0)), text)


def _amount_start_ok(text: str, start: int) -> bool:
    if start == 0:
        return True
    prev = text[start - 1]
    return prev.isspace() or prev in _AMOUNT_PREV


def _skippable_gap(text: str) -> bool:
    return not text.strip() or bool(_AMOUNT_GAP.fullmatch(text))


def split_amounts(line: Line) -> tuple[str, list[Amount]]:
    text, spans = _line_string(line)
    text = _mask_note_marks(text)
    matches = [
        match for match in _AMOUNT.finditer(text)
        if not _TICKER_PAREN.fullmatch(re.sub(r"\s+", "", match.group(0)))
        and _amount_start_ok(text, match.start())
    ]
    if not matches or not spans:
        return text.strip(), []
    chosen: list[re.Match[str]] | None = None
    for index, match in enumerate(matches):
        cursor = match.start()
        ok = True
        for later in matches[index:]:
            if not _skippable_gap(text[cursor:later.start()]):
                ok = False
                break
            cursor = later.end()
        if ok and _skippable_gap(text[cursor:]):
            chosen = matches[index:]
            break
    if not chosen:
        return text.strip(), []
    amounts = [
        _parse_amount(
            match.group(0),
            _amount_x1(match, spans),
            _x0_at(spans, match.start() + len(match.group(0)) - len(match.group(0).lstrip())),
        )
        for match in chosen
    ]
    return text[:chosen[0].start()].strip(), amounts


def _amount_x1(match: re.Match[str], spans: list[tuple[int, int, Word]]) -> float:
    yen = _YEN_SEN_YEN.match(match.group(0))
    compact = re.sub(r"\s+", "", match.group(0))
    if yen is None or not _YEN_SEN_VALUE.fullmatch(compact):
        return _x1_at(spans, match.end())
    yen_x1 = _x1_at(spans, match.start() + yen.end())
    full_x1 = _x1_at(spans, match.end())
    others = [
        _x1_at(spans, other.end())
        for other in _AMOUNT.finditer(match.string)
        if other.start() != match.start()
    ]
    if others and min(abs(yen_x1 - x) for x in others) + 1e-6 < min(abs(full_x1 - x) for x in others):
        return yen_x1
    return full_x1


def _is_snap_header_word(word: Word) -> bool:
    compact = _compact_text(word.text)
    if not compact:
        return False
    if _HEADER_NOTE.search(compact):
        return False
    if _UNIT_NOTE.search(compact) or compact in _HEADER_UNIT_CHAR or compact in _PERCENT_UNIT:
        return False
    if _SPAN_CAPTION.search(compact):
        return False
    if _HEADER_ROW_LABEL.match(compact):
        return False
    return not _SNAP_SKIP.search(compact)


def _snap_headers(
    parsed: list[tuple[Line, str, list[Amount]]],
    numeric: list[int],
) -> list[Word]:
    if not numeric:
        return []
    words: list[Word] = []
    for index in range(numeric[0]):
        line, _, amounts = parsed[index]
        if amounts:
            continue
        compact = _compact_text(line.text)
        if _NOTE_LINE.match(compact) or _FORMULA_LINE.search(compact) or "。" in compact:
            continue
        if any(len(_compact_text(word.text)) > _HEADER_PROSE_LEN for word in line.words):
            continue
        words.extend(word for word in line.words if _is_snap_header_word(word))
    return words


def _narrowest_header(headers: list[Word], x1: float) -> Word | None:
    containing = [word for word in headers if word.x0 <= x1 <= word.x1]
    if not containing:
        return None
    return min(containing, key=lambda word: (word.x1 - word.x0, word.x1))


def _snap_to_header_columns(
    parsed: list[tuple[Line, str, list[Amount]]],
    numeric: list[int],
) -> list[tuple[Line, str, list[Amount]]]:
    headers = _snap_headers(parsed, numeric)
    if not headers:
        return parsed
    chosen: list[list[Word | None]] = []
    members: dict[int, list[float]] = {}
    for _line, _label, amounts in parsed:
        row: list[Word | None] = []
        for amount in amounts:
            header = _narrowest_header(headers, amount.x1)
            if header is None:
                row.append(None)
                continue
            peers = sum(1 for other in amounts if header.x0 <= other.x1 <= header.x1)
            if peers >= 2:
                row.append(None)
                continue
            row.append(header)
            members.setdefault(id(header), []).append(amount.x1)
        chosen.append(row)
    targets = {key: max(values) for key, values in members.items()}
    out: list[tuple[Line, str, list[Amount]]] = []
    for (line, label, amounts), row in zip(parsed, chosen):
        if not amounts:
            out.append((line, label, amounts))
            continue
        snapped = [
            amount if header is None else replace(amount, x1=targets[id(header)])
            for amount, header in zip(amounts, row)
        ]
        out.append((line, label, snapped))
    return out


def _cluster(values: list[float]) -> list[float]:
    ordered = sorted(values)
    groups: list[list[float]] = [[ordered[0]]]
    for value in ordered[1:]:
        if value - groups[-1][-1] <= COL_TOL:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(group) / len(group) for group in groups]


def _unit_note(lines: list[Line]) -> str | None:
    for line in lines:
        compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line.text))
        if _UNIT_NOTE.search(compact):
            return compact
    return None


def grid(lines: list[Line], *, label_below: bool = False) -> Grid:
    parsed = [(line, *split_amounts(line)) for line in lines]
    numeric = [index for index, (_, _, amounts) in enumerate(parsed) if amounts]
    if not numeric:
        raise PdfLayoutError("no anchors")
    parsed = _snap_to_header_columns(parsed, numeric)
    anchors = _cluster([
        amount.x1
        for index in numeric
        for amount in parsed[index][2]
        if not (amount.tilde and amount.value is None)
    ] or [0.0])
    anchors = _merge_anchors(anchors, [
        [amount.x1 for amount in parsed[index][2] if not (amount.tilde and amount.value is None)]
        for index in numeric
    ])
    anchors, tolerance = anchors
    lefts = {anchor: anchor for anchor in anchors}
    has_value = {anchor: False for anchor in anchors}
    for index in numeric:
        for amount in parsed[index][2]:
            anchor = min(anchors, key=lambda x: abs(x - amount.x1))
            if abs(anchor - amount.x1) <= tolerance[anchor]:
                if amount.x0:
                    lefts[anchor] = min(lefts[anchor], amount.x0)
                if amount.value is not None:
                    has_value[anchor] = True
    if not any(has_value.values()):
        raise PdfLayoutError("no anchors")
    min_left = min(lefts.values()) if lefts else 0.0

    def is_note(index: int) -> bool:
        compact = _compact_text(parsed[index][0].text)
        if _NOTE_LINE.match(compact):
            return True
        return not parsed[index][2] and bool(_FORMULA_LINE.search(compact))

    def is_prose(index: int) -> bool:
        line = parsed[index][0]
        compact = _compact_text(line.text)
        if "。" in compact or is_note(index):
            return True
        words = line.words
        if not words:
            return len(compact) > _HEADER_PROSE_LEN
        return any(len(_compact_text(word.text)) > _HEADER_PROSE_LEN for word in words)

    def is_hanging_label(index: int) -> bool:
        _, _, amounts = parsed[index]
        if amounts:
            return False
        compact = _compact_text(parsed[index][0].text)
        if _UNIT_NOTE.search(compact) or compact in {"円", "銭"}:
            return False
        words = parsed[index][0].words
        if not words:
            return False
        edge = min_left - COL_TOL
        return max(word.x1 for word in words) < edge

    def is_header_row_label(index: int) -> bool:
        if parsed[index][2]:
            return False
        line = parsed[index][0]
        edge = min_left - COL_TOL
        left = [word for word in line.words if word.x1 < edge]
        if not left:
            return False
        if not _HEADER_ROW_LABEL.match(_compact_text("".join(word.text for word in left))):
            return False
        right = [word for word in line.words if word.x1 >= edge]
        if not right:
            return False
        compact_right = _compact_text("".join(word.text for word in right))
        return bool(_UNIT_NOTE.search(compact_right) or compact_right in {"円", "銭"})

    hanging: set[int] = set()
    cursor = numeric[0] - 1
    while cursor >= 0:
        if parsed[cursor][2] or is_prose(cursor):
            break
        if is_hanging_label(cursor) or is_header_row_label(cursor):
            hanging.add(cursor)
            cursor -= 1
            continue
        break
    header_from = 0
    for index in range(numeric[0] - 1, -1, -1):
        if index in hanging:
            continue
        if is_note(index):
            continue
        if parsed[index][2] or is_prose(index):
            header_from = index + 1
            break
    header_lines = [
        parsed[index][0]
        for index in range(header_from, numeric[0])
        if index not in hanging
        and not parsed[index][2]
        and not is_note(index)
        and not is_header_row_label(index)
    ]
    headers_of: dict[float, list[str]] = {anchor: [] for anchor in anchors}
    percent = _percent_unit_columns(header_lines, anchors, lefts)
    for line in header_lines:
        for anchor, fragment in _place_header_line(line, anchors, lefts, percent):
            headers_of[anchor].append(fragment)
    columns = [Column(lefts[anchor], anchor, tuple(headers_of[anchor])) for anchor in anchors]
    column_tol = {anchor: tolerance[anchor] for anchor in anchors}
    rows: list[GridRow] = []
    pending = ""
    last_numeric_y: float | None = None
    value_only = False
    for index, (line, label, amounts) in enumerate(parsed):
        if index < numeric[0] and index not in hanging:
            continue
        if not amounts:
            compact_line = _compact_text(line.text)
            if _BARE_NOTE_MARK.fullmatch(compact_line):
                continue
            label_text = line.text
            if _HEADER_ROW_LABEL.match(compact_line):
                left = [
                    word.text for word in line.words
                    if word.x1 < min_left - COL_TOL
                ]
                if left:
                    label_text = "".join(left)
            if (
                rows
                and last_numeric_y is not None
                and is_hanging_label(index)
                and _UNDER_ROW.match(compact_line)
            ):
                next_num = next((j for j in range(index + 1, len(parsed)) if parsed[j][2]), None)
                if next_num is None or abs(line.base - last_numeric_y) <= abs(
                    parsed[next_num][0].base - line.base
                ):
                    rows[-1] = GridRow(f"{rows[-1].label}{label_text}", rows[-1].cells)
                    value_only = False
                    continue
            if (
                label_below
                and rows
                and not pending
                and not rows[-1].label.strip()
                and last_numeric_y is not None
                and is_hanging_label(index)
            ):
                next_num = next((j for j in range(index + 1, len(parsed)) if parsed[j][2]), None)
                if next_num is not None and abs(line.base - last_numeric_y) * _LABEL_BELOW_RATIO < abs(
                    parsed[next_num][0].base - line.base
                ):
                    rows[-1] = GridRow(label_text, rows[-1].cells)
                    value_only = False
                    continue
            if rows and not pending and not _is_row_role(compact_line) and (
                value_only
                or _CONTINUES.search(_compact_text(rows[-1].label))
                or _TAIL.search(compact_line)
            ):
                rows[-1] = GridRow(f"{rows[-1].label}{label_text}", rows[-1].cells)
                value_only = False
                continue
            pending = f"{pending}{label_text}"
            continue
        compact_label = re.sub(r"\s+", "", unicodedata.normalize("NFKC", label))
        complete = bool(re.search(
            r"親会社株主に帰属する(当期|四半期|中間)純(利益|損失)$"
            r"|親会社の所有者に帰属する(当期|四半期|中間)利益$",
            compact_label,
        ))
        role_label = _is_row_role(compact_label)
        full = (
            f"{pending}{label}" if pending and not complete and not role_label
            else (label or pending)
        )
        value_only = bool(pending) and not label.strip()
        pending = ""
        cells: list[Amount | None] = []
        for column in columns:
            cell = next((amount for amount in amounts if abs(amount.x1 - column.x1) <= column_tol[column.x1]), None)
            cells.append(cell)
        for amount in amounts:
            if not (amount.tilde and amount.value is None) or not columns:
                continue
            nearest = min(range(len(columns)), key=lambda n: abs(columns[n].x1 - amount.x1))
            if cells[nearest] is None and abs(columns[nearest].x1 - amount.x1) <= _TILDE_TOL:
                cells[nearest] = amount
        if not any(cells):
            continue
        rows.append(GridRow(full, tuple(cells)))
        last_numeric_y = line.base
    return _merge_shifted_amount_columns(
        _merge_yen_sen_columns(Grid(_unit_note(lines), tuple(columns), tuple(_join_ranges(rows))))
    )


def _range_label(*labels: str) -> str:
    for label in labels:
        text = label.strip(_TILDE + " ")
        if text:
            return text
    return ""


def _join_ranges(rows: list[GridRow]) -> list[GridRow]:
    out: list[GridRow] = []
    index = 0
    while index < len(rows):
        row = rows[index]
        bare = any(cell is not None and cell.tilde and cell.value is None for cell in row.cells)
        lower_open = any(cell is not None and cell.tilde and cell.value is not None for cell in row.cells)
        if bare and out and index + 1 < len(rows):
            low, high = out.pop(), rows[index + 1]
            out.append(_merge_range(low, high, _range_label(row.label, low.label, high.label)))
            index += 2
            continue
        if any(cell is not None and cell.upper_mark for cell in row.cells) and out:
            between: list[GridRow] = []
            while out and not any(
                cell is not None and cell.value is not None for cell in out[-1].cells
            ):
                between.insert(0, out.pop())
            if out:
                low = out.pop()
                label = _range_label(*(other.label for other in between), low.label, row.label)
                out.append(_merge_range(low, row, label))
                index += 1
                continue
            out.extend(between)
        if lower_open:
            ahead = rows[index + 1:index + 3]
            high_at = next(
                (n for n, other in enumerate(ahead) if any(
                    cell is not None and cell.value is not None and not cell.tilde for cell in other.cells
                )),
                None,
            )
            if high_at is not None:
                between = [other.label for other in ahead[:high_at]]
                high = ahead[high_at]
                out.append(_merge_range(row, high, _range_label(row.label, *between, high.label)))
                index += high_at + 2
                continue
        out.append(row)
        index += 1
    return out


def _merge_range(low: GridRow, high: GridRow, label: str) -> GridRow:
    cells: list[Amount | None] = []
    for left, right in zip(low.cells, high.cells):
        if left is not None and right is not None and left.value is not None and right.value is not None:
            cells.append(Amount(left.value, right.value, right.x1, left.x0))
        else:
            cells.append(left if left is not None and left.value is not None else right)
    return GridRow(label, tuple(cells))


def _yen_sen_flags(headers: tuple[str, ...]) -> tuple[bool, bool, bool]:
    yen = sen = money = False
    for header in headers:
        compact = _compact_text(header)
        if "単位" in compact:
            continue
        if _MONEY_UNIT_HEADER.search(compact):
            money = True
            continue
        if re.fullmatch(r"[（(]*円銭[)）]*", compact):
            yen = sen = True
            continue
        if _SEN_UNIT_HEADER.fullmatch(compact):
            sen = True
        elif _YEN_UNIT_HEADER.fullmatch(compact):
            yen = True
    return yen, sen, money


def _non_unit_headers(headers: tuple[str, ...]) -> tuple[str, ...]:
    out: list[str] = []
    for header in headers:
        compact = _compact_text(header)
        if not compact or "単位" in compact:
            continue
        if _YEN_UNIT_HEADER.fullmatch(compact) or _SEN_UNIT_HEADER.fullmatch(compact):
            continue
        if _MONEY_UNIT_HEADER.search(compact):
            continue
        if compact in {"%", "％"}:
            continue
        out.append(compact)
    return tuple(out)


def _pair_yen_sen(left: Column, right: Column) -> bool:
    left_yen, left_sen, left_money = _yen_sen_flags(left.headers)
    right_yen, right_sen, right_money = _yen_sen_flags(right.headers)
    if left_money or right_money or not right_sen or left_sen or not left_yen or right_yen:
        return False
    right_items = _non_unit_headers(right.headers)
    if not right_items:
        return True
    left_items = set(_non_unit_headers(left.headers))
    return all(item in left_items for item in right_items)


def _merge_yen_sen_headers(left: Column, right: Column) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    dropped_unit = False
    for header in (*left.headers, *right.headers):
        compact = _compact_text(header)
        if not compact:
            continue
        if _YEN_UNIT_HEADER.fullmatch(compact) or _SEN_UNIT_HEADER.fullmatch(compact):
            dropped_unit = True
            continue
        if compact in seen:
            continue
        seen.add(compact)
        out.append(header)
    if dropped_unit:
        out.append("円")
    return tuple(out)


def _combine_yen_sen(yen: Amount | None, sen: Amount | None) -> Amount | None:
    if yen is None and sen is None:
        return None
    yen_val = None if yen is None else yen.value
    sen_val = None if sen is None else sen.value
    if yen_val is None and sen_val is None:
        return yen if yen is not None else sen
    if yen is None or yen_val is None:
        return sen
    sen_part = Decimal(0) if sen_val is None else abs(sen_val) / Decimal(100)
    sign = Decimal(-1) if yen_val < 0 else Decimal(1)
    return Amount(yen_val + sign * sen_part, None, yen.x1, yen.x0)


def _merge_yen_sen_columns(table: Grid) -> Grid:
    if len(table.columns) < 2:
        return table
    keep: list[int] = []
    skip: set[int] = set()
    merged_cols: dict[int, Column] = {}
    merged_cells: dict[int, tuple[Amount | None, ...]] = {}
    for index, column in enumerate(table.columns):
        if index in skip:
            continue
        nxt = index + 1
        if nxt < len(table.columns) and _pair_yen_sen(column, table.columns[nxt]):
            merged_cols[index] = Column(
                column.x0,
                max(column.x1, table.columns[nxt].x1),
                _merge_yen_sen_headers(column, table.columns[nxt]),
            )
            merged_cells[index] = tuple(
                _combine_yen_sen(row.cells[index], row.cells[nxt]) for row in table.rows
            )
            skip.add(nxt)
        keep.append(index)
    if not skip:
        return table
    columns = tuple(merged_cols.get(index, table.columns[index]) for index in keep)
    rows = tuple(
        GridRow(
            row.label,
            tuple(
                merged_cells[index][row_i] if index in merged_cells else row.cells[index]
                for index in keep
            ),
        )
        for row_i, row in enumerate(table.rows)
    )
    return Grid(table.unit_note, columns, rows)


_SHIFT_COL = 50.0


def _pick_shifted_cell(left: Amount | None, right: Amount | None) -> Amount | None:
    if left is not None and left.value is not None:
        return left
    if right is not None and right.value is not None:
        return right
    return left if left is not None else right


def _shifted_amount_pair(left: Column, right: Column, left_cells: tuple[Amount | None, ...], right_cells: tuple[Amount | None, ...]) -> bool:
    if right.x1 - left.x1 > _SHIFT_COL:
        return False
    _left_yen, _left_sen, left_money = _yen_sen_flags(left.headers)
    _right_yen, _right_sen, right_money = _yen_sen_flags(right.headers)
    if left_money or right_money:
        return False
    saw_num = False
    saw_nil = False
    for left_cell, right_cell in zip(left_cells, right_cells):
        left_val = None if left_cell is None else left_cell.value
        right_val = None if right_cell is None else right_cell.value
        if left_val is not None and right_val is not None:
            return False
        if left_val is not None and right_cell is not None and right_val is None:
            return False
        if right_val is not None and left_cell is not None and left_val is None:
            return False
        if (left_val is not None) != (right_val is not None):
            saw_num = True
        if (left_cell is not None and left_val is None) or (right_cell is not None and right_val is None):
            saw_nil = True
    if not saw_num or not saw_nil:
        return False
    right_items = tuple(item for item in _non_unit_headers(right.headers) if len(item) > 1)
    left_items = {item for item in _non_unit_headers(left.headers) if len(item) > 1}
    if not right_items or all(item in left_items for item in right_items):
        return True
    if not left_items or all(item in set(right_items) for item in left_items):
        return True
    return bool(left_items & set(right_items))


def _merge_shifted_amount_columns(table: Grid) -> Grid:
    if len(table.columns) < 2:
        return table
    keep: list[int] = []
    skip: set[int] = set()
    merged_cols: dict[int, Column] = {}
    merged_cells: dict[int, tuple[Amount | None, ...]] = {}
    for index, column in enumerate(table.columns):
        if index in skip:
            continue
        nxt = index + 1
        left_cells = tuple(row.cells[index] for row in table.rows)
        right_cells = tuple(row.cells[nxt] for row in table.rows) if nxt < len(table.columns) else ()
        if nxt < len(table.columns) and _shifted_amount_pair(
            column, table.columns[nxt], left_cells, right_cells
        ):
            merged_cols[index] = Column(
                column.x0,
                max(column.x1, table.columns[nxt].x1),
                _merge_yen_sen_headers(column, table.columns[nxt]),
            )
            merged_cells[index] = tuple(
                _pick_shifted_cell(row.cells[index], row.cells[nxt]) for row in table.rows
            )
            skip.add(nxt)
        keep.append(index)
    if not skip:
        return table
    columns = tuple(merged_cols.get(index, table.columns[index]) for index in keep)
    rows = tuple(
        GridRow(
            row.label,
            tuple(
                merged_cells[index][row_i] if index in merged_cells else row.cells[index]
                for index in keep
            ),
        )
        for row_i, row in enumerate(table.rows)
    )
    return Grid(table.unit_note, columns, rows)


def _compact_text(raw: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw or ""))


def _header_overlap(word: Word, anchor: float, left: float) -> float:
    return max(0.0, min(word.x1, anchor) - max(word.x0, left))


def _columns_under(
    word: Word,
    anchors: list[float],
    lefts: dict[float, float],
    *,
    overlap_only: bool = False,
) -> list[float]:
    overlaps = [(anchor, _header_overlap(word, anchor, lefts[anchor])) for anchor in anchors]
    positive = [anchor for anchor, width in overlaps if width > 0]
    if positive:
        return positive
    if overlap_only:
        return []
    center = (word.x0 + word.x1) / 2
    best = min(anchors, key=lambda anchor: abs((lefts[anchor] + anchor) / 2 - center))
    if abs((lefts[best] + best) / 2 - center) <= _HEADER_REACH:
        return [best]
    return []


def _percent_unit_columns(
    header_lines: list[Line],
    anchors: list[float],
    lefts: dict[float, float],
) -> set[float]:
    found: set[float] = set()
    for line in header_lines:
        for word in line.words:
            if _compact_text(word.text) not in _PERCENT_UNIT:
                continue
            found.update(_columns_under(word, anchors, lefts))
    return found


def _place_header_line(
    line: Line,
    anchors: list[float],
    lefts: dict[float, float],
    percent: set[float],
) -> list[tuple[float, str]]:
    placed: list[tuple[float, str]] = []
    for word in line.words:
        compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", word.text))
        if _HEADER_NOTE.search(compact):
            continue
        pieces = _assign_header_word(word, anchors, lefts, percent, overlap_only=True)
        if pieces:
            placed.extend(pieces)
            continue
        compact_char = _compact_text(word.text)
        if len(compact_char) == 1 and compact_char not in _HEADER_UNIT_CHAR:
            right = [anchor for anchor in anchors if lefts[anchor] > word.x1]
            amount_right = [anchor for anchor in right if anchor not in percent]
            candidates = amount_right or right
            if candidates:
                best = min(candidates, key=lambda anchor: lefts[anchor] - word.x1)
                if lefts[best] - word.x1 <= _HEADER_REACH:
                    placed.append((best, word.text))
                    continue
        placed.extend(_assign_header_word(word, anchors, lefts, percent))
    return placed


def _assign_header_word(
    word: Word,
    anchors: list[float],
    lefts: dict[float, float],
    percent: set[float],
    *,
    overlap_only: bool = False,
) -> list[tuple[float, str]]:
    overlapping = _columns_under(word, anchors, lefts, overlap_only=overlap_only)
    if not overlapping:
        return []
    targets = [anchor for anchor in overlapping if anchor not in percent]
    assign_to = targets or overlapping
    if (
        len(targets) >= 2
        and not _amount_span_contiguous(overlapping, targets)
        and not _is_spanning_caption(word, lefts)
    ):
        pieces = _split_spanning_header(word, targets, lefts)
        if sum(1 for _anchor, fragment in pieces if len(fragment) >= _SPAN_MIN_CHARS) >= 2:
            return pieces
    return [(anchor, word.text) for anchor in assign_to]


def _is_spanning_caption(word: Word, lefts: dict[float, float]) -> bool:
    if word.x0 < min(lefts.values()) - COL_TOL:
        return True
    return bool(_SPAN_CAPTION.search(_compact_text(word.text)))


def _amount_span_contiguous(overlapping: list[float], targets: list[float]) -> bool:
    start = overlapping.index(targets[0])
    end = overlapping.index(targets[-1])
    return overlapping[start:end + 1] == targets


def _split_spanning_header(
    word: Word,
    anchors: list[float],
    lefts: dict[float, float],
) -> list[tuple[float, str]]:
    text = word.text
    width = word.x1 - word.x0
    if not text or width <= 0:
        return [(anchors[0], text)]
    char_w = width / len(text)
    buckets: dict[float, list[str]] = {anchor: [] for anchor in anchors}
    for index, char in enumerate(text):
        center = word.x0 + (index + 0.5) * char_w
        best = min(anchors, key=lambda anchor: abs((lefts[anchor] + anchor) / 2 - center))
        buckets[best].append(char)
    return [(anchor, "".join(chars)) for anchor, chars in buckets.items() if chars]


def _merge_anchors(anchors: list[float], rows: list[list[float]]) -> tuple[list[float], dict[float, float]]:
    groups: list[list[float]] = [[anchor] for anchor in sorted(anchors)]

    def together(left: list[float], right: list[float]) -> bool:
        for row in rows:
            in_left = any(any(abs(x - a) <= COL_TOL for a in left) for x in row)
            in_right = any(any(abs(x - a) <= COL_TOL for a in right) for x in row)
            if in_left and in_right:
                return True
        return False

    merged: list[list[float]] = []
    for group in groups:
        if merged and group[0] - merged[-1][-1] <= COL_MERGE and not together(merged[-1], group):
            merged[-1].extend(group)
        else:
            merged.append(group)
    out = [max(group) for group in merged]
    tolerance = {max(group): COL_TOL + (max(group) - min(group)) for group in merged}
    return out, tolerance
