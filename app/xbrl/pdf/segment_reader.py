from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from itertools import combinations, groupby
from typing import Literal

from app.xbrl.pdf._layout import Grid, Line, PdfLayoutError, Word, grid, read_pages, split_amounts
from app.xbrl.pdf._tanshin import UnitKind, drop_pre_correction, scaled, unit_of

Item = Literal["external", "intersegment", "sales", "profit"]
Kind = Literal["segment", "subtotal", "other", "total", "reconciling", "consolidated"]
Side = Literal["前", "当"]
Grouping = Literal["drop", "spread", "keep"]
Status = Literal["parsed", "not_found", "no_table"]

SECTION_HEAD = re.compile(r"セグメント情報|^[(（【〔]事業セグメント[)）】〕]$")
HEAD_MAX = 40
LEADER = re.compile(r"[…‥]{2,}|\.{4,}|・{4,}|･{4,}")
NEXT_HEAD = re.compile(
    r"^[(（【〔<＜]?[^)）】〕>＞]{0,20}(後発事象|継続企業|株主資本|会計方針|キャッシュ・フロー計算書|収益認識|企業結合|会計上の見積り|追加情報|作成に特有|1株当たり|一株当たり|表示方法の変更|会計基準等の改正)"
    r"|^\d[.．]\s*(その他|補足)"
)
HEAD_EXEMPT = re.compile(r"セグメント|単位|注|円|自|至|期間|[0-9]{4}年|ご参考|参考")
BLOCK_PAGES = 3
FIRST_COL_REACH = 60.0
COL_SLACK = 3.0
PERIOD_MARK = re.compile(
    r"^(?:[IⅠⅡ]+|[0-9]+[.．]?|[(（][0-9]+[)）]|[①②])?[.．、]?(前|当)(?:第[0-9])?(?:四半期|中間)?(?:連結)?(?:累計|会計)?期間"
)
DATED_MARK = re.compile(r"^(?:[IⅠⅡ]+|[0-9]+[.．]?|[(（][0-9]+[)）]|[①②])?[.．、]?[^(（。]{0,30}期間[(（]?自.{0,20}至")
DATED_MAX = 80
MARK_END = re.compile(r"至\s*(令和)?(\d{1,4})年(\d{1,2})月(\d{1,2})日")
MARK_START = re.compile(r"自\s*(令和)?(\d{1,4})年(\d{1,2})月(\d{1,2})日")
TABLE_STOP = re.compile(r"^(\(注|注[0-9]|※|[0-9][.．]報告セグメント|[(（]?[0-9]+[)）]?[.．]?報告セグメントの(利益|変更)|[(（]?差異調整|[0-9][.．].*(差額|変更|減損|のれん))")
ITEM_RULES: tuple[tuple[Item, re.Pattern[str]], ...] = (
    ("external", re.compile(r"外部顧客|外部収益|外部売上|外部への")),
    ("intersegment", re.compile(r"セグメント間|内部売上|内部収益|振替高|内部営業収益")),
    ("profit", re.compile(r"(利益|損失|損益)")),
    ("sales", re.compile(r"^(計|合計|小計|売上高|売上収益|営業収益|収益|売上高計|売上収益計|収益計|売上収益合計|売上高合計|営業収益計|経常収益)$")),
)
SKIP_ROW = re.compile(r"資産|負債|減価償却|償却費|のれん|持分法|投資|設備|減損|金融収益|金融費用|利息|顧客との契約|移転|その他の収益")
KIND_RULES: tuple[tuple[Kind, re.Pattern[str]], ...] = (
    ("consolidated", re.compile(r"計上額|財務諸表|損益計算書|包括利益計算書|連結$|^連結|四半期連結")),
    ("reconciling", re.compile(r"調整|消去|全社|配分|振替")),
    ("other", re.compile(r"^その他")),
    ("total", re.compile(r"^(総?合計|総計|計合計)$")),
    ("subtotal", re.compile(r"^(計|小計|報告セグメント計|セグメント計)$")),
)
LABEL_NOISE = re.compile(r"[(（][)）]|[(（]単位[^)）]*[)）]|[(（]注[0-9]*[)）][0-9]*|注[0-9]+|※[0-9]*|\*[0-9]*|[(（][0-9][)）]")
CAPTION = re.compile(r"^報告セグメント")
UNIT_HINT = re.compile(r"単位|百万円|千円|億円")
NOTE_WORD = re.compile(r"^[(（]注[0-9]*[)）][0-9,、・]*$|^※[0-9]*$|^\*[0-9]*$")
NOTE_IN_WORD = re.compile(r"[(（]注[0-9]*[)）][0-9,、・]*|※[0-9]+")
MIN_COLUMNS = 2
REPEAT_MIN = 2
PLAIN_OTHER = re.compile(r"その他(の)?(事業)?")
SUBHEAD_WORD = re.compile(r"に関する|注記|変動|情報|事項|及び")
GROUPINGS: tuple[Grouping, ...] = ("drop", "spread", "keep")
TRAILING_NUMBER = re.compile(r"[0-9]{1,2}$")
GROSS_PROFIT = re.compile(r"売上総利益")
SEGMENT_PROFIT = re.compile(r"^セグメント(利益|損失|損益)")
NOTE_NUMBER = re.compile(r"[0-9]{1,2}")
NOTE_GAP = 8.0
UNIT_PART = re.compile(r"[(（](単位[:：])?(百万円|千円|億円|円)[)）]")
ROWISH = re.compile(r"利益|損失|損益|調整|売上|収益合計")
SUBHEAD = re.compile(r"[(（][^)）(（0-9]{6,40}[)）]")
NARROW = 0.5
WRAPPED_TOTAL = re.compile(r"^(又は)?振替高(?=(計|合計|小計)$)")
EMPTY_CELL = re.compile(r"^\s*[─━‐]+\s*$")
TRAILING_NOTE = re.compile(r"(.+?)[0-9][0-9・,、]{0,7}")
HEADER_WORD_MAX = 12
SENTENCE = re.compile(r"[。、はをにがで]")
MAX_TABLES = 6
SINGLE = re.compile(r"単一(の)?(報告)?セグメント|セグメントは単一")
SINGLE_REACH = 6
BRIDGE_HEAD = re.compile(r"差異調整|差額及び|合計額と.*(計上額|との差額)|(利益|損益)から.{0,30}への調整")
BRIDGE_START = re.compile(r"報告セグメント(の)?(計|合計)|^(計|合計|小計)$|セグメント(利益|損失|損益)(の)?(計|合計)|^セグメント(利益|損失)")
BRIDGE_END = re.compile(r"損益計算書|包括利益計算書|計上額|財務諸表|^(四半期連結)?(営業|経常)(利益|損失|損益)|税引前|事業利益")
BRIDGE_SALES = re.compile(r"売上|収益")
BRIDGE_NEXT = re.compile(r"報告セグメントの(利益|損失|損益).*(合計|計上額)")
BRIDGE_TABLES = 2
BRIDGE_LOOKAHEAD = 5
HEADER_NOISE = re.compile(r"ごとの|に関する情報|^[0-9][.．]|^[(（][0-9][)）]")


@dataclass(frozen=True)
class SegmentRow:
    label: str
    kind: Kind
    item: Item
    value: Decimal
    col: int = 0


@dataclass(frozen=True)
class Reading:
    status: Status
    reason: str
    unit: str | None = None
    rows: tuple[SegmentRow, ...] = ()
    page: int | None = None
    labels: tuple[str, ...] = ()
    bridge: tuple[SegmentRow, ...] = ()
    sales_bridge: tuple[SegmentRow, ...] = ()


def _compact(raw: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw or ""))


def _is_heading(text: str) -> bool:
    return bool(SECTION_HEAD.search(text)) and len(text) <= HEAD_MAX and "。" not in text and not LEADER.search(text)


def _blocks(lines: list[tuple[int, Line]]) -> list[list[tuple[int, Line]]]:
    out = []
    starts = [i for i, (_, line) in enumerate(lines) if _is_heading(_compact(line.text))]
    for nth, start in enumerate(starts):
        end = starts[nth + 1] if nth + 1 < len(starts) else len(lines)
        page0 = lines[start][0]
        body = []
        for page, line in lines[start + 1:end]:
            text = _compact(line.text)
            if page - page0 >= BLOCK_PAGES or (
                NEXT_HEAD.match(text) and len(text) <= HEAD_MAX and "。" not in text and not HEAD_EXEMPT.search(text)
            ):
                break
            body.append((page, line))
        out.append(body)
    return out


def _mark_date(rule: re.Pattern[str], text: str) -> date | None:
    found = rule.search(text)
    if not found:
        return None
    year = int(found.group(2))
    if found.group(1) or year < 100:
        year += 2018
    try:
        return date(year, int(found.group(3)), int(found.group(4)))
    except ValueError:
        return None


def _parts(body: list[tuple[int, Line]], start: date, period_end: date, side: Side) -> list[list[tuple[int, Line]]]:
    marks = []
    for i, (_, line) in enumerate(body):
        text = _compact(line.text)
        found = PERIOD_MARK.match(text)
        if text.count("期間") > 1:
            continue
        if found:
            marks.append((i, found.group(1), _mark_date(MARK_START, text), _mark_date(MARK_END, text)))
        elif len(text) <= DATED_MAX and DATED_MARK.match(text) and _mark_date(MARK_END, text):
            marks.append((i, None, _mark_date(MARK_START, text), _mark_date(MARK_END, text)))
    if not marks:
        return [body] if side == "当" else []
    ranked = []
    for nth, (i, marked, first, end) in enumerate(marks):
        stop = marks[nth + 1][0] if nth + 1 < len(marks) else len(body)
        if end == period_end and first in (start, None):
            ranked.append((0 if first == start else 1, i, body[i + 1:stop]))
        elif end is None and marked == side:
            ranked.append((2, i, body[i + 1:stop]))
    return [part for _, _, part in sorted(ranked, key=lambda x: x[:2])]


def _without_note_numbers(words: tuple[Word, ...]) -> list[Word]:
    out: list[Word] = []
    for w in words:
        if out and NOTE_NUMBER.fullmatch(_compact(w.text)) and NOTE_WORD.match(_compact(out[-1].text)) \
                and w.x0 - out[-1].x1 <= NOTE_GAP:
            continue
        out.append(w)
    return out


def _row_label(line: Line) -> str:
    amounts = split_amounts(line)[1]
    left = min((a.x0 for a in amounts), default=None)
    words = [w for w in line.words if left is None or w.x1 <= left]
    return LABEL_NOISE.sub("", _compact("".join(w.text for w in words)))


def _note_header(line: Line) -> bool:
    texts = [_compact(w.text) for w in line.words]
    notes = [bool(NOTE_WORD.match(t)) for t in texts]
    return len(texts) >= MIN_COLUMNS and any(notes) and all(
        note or len(t) <= HEADER_WORD_MAX and not SENTENCE.search(t) for note, t in zip(notes, texts))


def _repeats(label: str, seen: set[str]) -> bool:
    return (label in seen and len(label) >= REPEAT_MIN and _kind(label) == "segment"
            and _item(label) in ("sales", "external", "intersegment", "profit"))


def _table_lines(body: list[tuple[int, Line]], min_columns: int = 2) -> tuple[list[tuple[int, Line]], int]:
    seen = False
    out: list[tuple[int, Line]] = []
    end = len(body)
    labels: set[str] = set()
    gap: tuple[int, int, bool] | None = None
    columns_left = float("inf")
    for n, (page, raw) in enumerate(body):
        raw_text = _compact(raw.text)
        if all(NOTE_WORD.match(_compact(w.text)) for w in raw.words):
            continue
        if seen and TABLE_STOP.match(raw_text) and not _note_header(raw) and (
            raw_text.startswith(("(注", "注", "※")) or len(split_amounts(raw)[1]) < min_columns
        ):
            end = n
            break
        if (seen and SUBHEAD.fullmatch(raw_text) and SUBHEAD_WORD.search(raw_text) and not UNIT_HINT.search(raw_text)
                and not ROWISH.search(raw_text)):
            end = n
            break
        words = tuple(
            replace(w, text=EMPTY_CELL.sub("－", NOTE_IN_WORD.sub("", w.text)))
            for w in _without_note_numbers(raw.words) if not NOTE_WORD.match(_compact(w.text))
        )
        line = Line(raw.base, tuple(w for w in words if w.text.strip()))
        if not line.words:
            continue
        amounts = split_amounts(line)[1]
        numeric = len(amounts) >= min_columns
        label = _row_label(line)
        if seen and gap is not None and gap[2] and min_columns >= MIN_COLUMNS and _repeats(label, labels):
            return out[:gap[1]], gap[0]
        in_columns = any(w.x0 >= columns_left for w in line.words)
        if seen and not numeric:
            gap = (n, len(out), in_columns) if gap is None else (gap[0], gap[1], gap[2] or in_columns)
        elif numeric:
            gap = None
            columns_left = min(columns_left, *(a.x0 for a in amounts))
        labels.add(label)
        out.append((page, line))
        seen = seen or numeric
    return out, end


def _item(label: str) -> Item | None:
    text = TRAILING_NUMBER.sub("", LABEL_NOISE.sub("", _compact(label)))
    if SKIP_ROW.search(text):
        return None
    for item, rule in ITEM_RULES:
        if rule.search(text):
            return item
    return None


def _label(headers: tuple[str, ...]) -> str:
    texts = [UNIT_PART.sub("", _compact(h)) for h in headers]
    parts = [
        LABEL_NOISE.sub("", t) for t in texts
        if t and not UNIT_HINT.search(t) and not HEADER_NOISE.search(t)
    ]
    text = LABEL_NOISE.sub("", "".join(p for p in parts if p))
    if text.count("(") != text.count(")"):
        text = text.replace("(", "").replace(")", "")
    stripped = CAPTION.sub("", text) or text
    marked = TRAILING_NOTE.fullmatch(stripped)
    if marked and _kind(marked.group(1)) != "segment":
        return marked.group(1)
    return stripped


def _kind(label: str) -> Kind:
    for kind, rule in KIND_RULES:
        if rule.search(label):
            return kind
    return "segment"


def _unit(g: Grid, lines: list[Line]) -> UnitKind:
    for note in [g.unit_note] + [_compact(line.text) for line in lines if UNIT_HINT.search(_compact(line.text))]:
        try:
            return unit_of(note, ())
        except PdfLayoutError:
            continue
    raise PdfLayoutError("no unit")


def _overlapped(g: Grid, labels: list[str]) -> list[str]:
    out = list(labels)
    cols = g.columns
    for i in range(1, len(cols)):
        if cols[i - 1].x1 > cols[i].x0 and bool(out[i - 1]) != bool(out[i]):
            out[i - 1] = out[i] = out[i - 1] or out[i]
    return out


def _header_labels(g: Grid, lines: list[Line]) -> list[str]:
    for groups in GROUPINGS:
        labels = _overlapped(g, _placed_labels(g, lines, groups))
        named = [label for label, kind in zip(labels, _with_positions(labels)) if kind == "segment" and label]
        if len(set(named)) == len(named):
            return labels
    return labels


def _placed_labels(g: Grid, lines: list[Line], groups: Grouping) -> list[str]:
    first = next(i for i, line in enumerate(lines) if len(split_amounts(line)[1]) >= MIN_COLUMNS)
    cols = g.columns
    filled = {i for r in g.rows for i, cell in enumerate(r.cells) if cell is not None}
    ghost = {i for i, c in enumerate(cols) if i not in filled or any(
        o.x0 <= c.x0 and c.x1 <= o.x1 and o.x1 - o.x0 > c.x1 - c.x0 for o in cols)}
    live = [i for i in range(len(cols)) if i not in ghost]
    lefts = [cols[live[n - 1]].x1 + 1 if n else min(cols[i].x0, cols[i].x1 - FIRST_COL_REACH) for n, i in enumerate(live)]
    rights = lefts[1:] + [cols[-1].x1 + COL_SLACK]
    spans = dict(zip(live, zip(lefts, rights)))
    bounds = [spans.get(i, (float("inf"), float("-inf"))) for i in range(len(cols))]
    words: list[list[Word]] = [[] for _ in cols]

    def column_of(x: float) -> int | None:
        return next((i for i, (left, right) in enumerate(bounds) if left < x <= right), None)


    heads = [
        line for line in lines[:first]
        if not (PERIOD_MARK.match(_compact(line.text)) or DATED_MARK.match(_compact(line.text))
                or HEADER_NOISE.search(_compact(line.text)) and len(line.words) == 1)
    ]
    placed = [(w, column_of((w.x0 + w.x1) / 2)) for line in heads for w in line.words]

    def under(w: Word) -> list[int]:
        return [i for i, c in enumerate(cols) if w.x0 < c.x1 and w.x1 > c.x0]

    def below(w: Word, i: int) -> str:
        return "".join(_compact(v.text) for v, col in sorted(placed, key=lambda x: (x[0].base, x[0].x0))
                       if col == i and v.base > w.base)

    def grouping(w: Word) -> bool:
        spread = under(w)
        names = [below(w, i) for i in spread]
        return len(spread) >= MIN_COLUMNS and all(names) and len(set(names)) == len(names) and not any(
            v.base < w.base and col in spread and len(under(v)) < MIN_COLUMNS for v, col in placed)

    def center(i: int) -> float:
        mine = [(v.x0 + v.x1) / 2 for v, col in placed if col == i and len(under(v)) < MIN_COLUMNS]
        return sum(mine) / len(mine) if mine else (cols[i].x0 + cols[i].x1) / 2

    for line in heads:
        zone = [w for w in line.words if column_of((w.x0 + w.x1) / 2) is not None]
        for w in zone:
            if groups != "keep" and grouping(w):
                for i in under(w) if groups == "spread" else ():
                    words[i].append(w)
                continue
            spanned = [i for i, (left, right) in enumerate(bounds) if w.x0 <= (left + right) / 2 <= w.x1]
            if len(spanned) <= 1:
                words[column_of((w.x0 + w.x1) / 2)].append(w)
                continue
            if CAPTION.match(_compact(w.text)) or len(zone) == 1:
                continue
            for i, piece in _split_glued(w, [(i, center(i)) for i in spanned]):
                words[i].append(piece)
    return [_label(tuple(w.text for w in sorted(ws, key=lambda w: (w.base, w.x0)))) for ws in words]


def _glyphs(w: Word) -> list[Word]:
    widths = [NARROW if unicodedata.east_asian_width(ch) in "NaH" else 1.0 for ch in w.text]
    step = (w.x1 - w.x0) / sum(widths)
    out = []
    left = w.x0
    for ch, width in zip(w.text, widths):
        out.append(replace(w, text=ch, x0=left, x1=left + step * width))
        left += step * width
    return out


def _glued(units: list[list[Word]]) -> Word:
    chars = [c for unit in units for c in unit]
    return replace(chars[0], text="".join(c.text for c in chars), x1=chars[-1].x1)


def _split_glued(w: Word, targets: list[tuple[int, float]]) -> list[tuple[int, Word]]:
    glyphs = _glyphs(w)
    tokens = [list(g) for blank, g in groupby(glyphs, key=lambda c: c.text.isspace()) if not blank]
    units = tokens if len(tokens) >= len(targets) else [[c] for c in glyphs if not c.text.isspace()]
    if len(units) < len(targets):
        return []
    best: tuple[float, list[Word]] | None = None
    for cuts in combinations(range(1, len(units)), len(targets) - 1):
        edges = (0, *cuts, len(units))
        pieces = [_glued(units[a:b]) for a, b in zip(edges, edges[1:])]
        cost = sum(abs((p.x0 + p.x1) / 2 - center) for p, (_, center) in zip(pieces, targets))
        if best is None or cost < best[0]:
            best = (cost, pieces)
    return [(i, piece) for (i, _), piece in zip(targets, best[1])] if best else []


def _with_positions(labels: list[str]) -> list[Kind]:
    kinds = [_kind(label) for label in labels]
    for i, kind in enumerate(kinds):
        if kind == "other" and "subtotal" in kinds[i + 1:] and not PLAIN_OTHER.fullmatch(labels[i]):
            kinds[i] = kind = "segment"
        if kind in ("subtotal", "total") and "reconciling" in kinds[:i] and "consolidated" not in kinds[i:]:
            kinds[i] = "consolidated"
        elif kind == "subtotal" and "other" in kinds[:i]:
            kinds[i] = "total"
        elif kind == "total" and "other" in kinds[i + 1:] and "other" not in kinds[:i]:
            kinds[i] = "subtotal"
    return kinds


def _wide(g: Grid, unit: UnitKind, labels: list[str]) -> tuple[tuple[SegmentRow, ...], tuple[SegmentRow, ...]]:
    kinds = _with_positions(labels)
    rows: list[SegmentRow] = []
    seen: set[Item] = set()
    last: Item | None = None
    early_sales = False
    names = [WRAPPED_TOTAL.sub("", _compact(r.label)) for r in g.rows]
    wide_profit = [n for n, (name, r) in enumerate(zip(names, g.rows))
                   if _item(name) == "profit" and not GROSS_PROFIT.search(name)
                   and sum(c is not None and c.value is not None for c in r.cells) > MIN_COLUMNS]
    tail: list[SegmentRow] | None = None
    con = max((i for i, k in enumerate(kinds) if k == "consolidated"), default=len(kinds) - 1)
    for n, r in enumerate(g.rows):
        label = LABEL_NOISE.sub("", _compact(r.label))
        if tail is not None:
            cell = r.cells[con] if con < len(r.cells) else None
            value = scaled(cell.value, unit) if cell is not None and cell.value is not None else Decimal(0)
            if BRIDGE_END.search(label):
                tail.append(SegmentRow(label, "consolidated", "profit", value))
                return tuple(rows), tuple(tail)
            tail.append(SegmentRow(label, "reconciling", "profit", value))
            continue
        name = names[n]
        item = _item(name)
        if item == "profit" and GROSS_PROFIT.search(name) and not SEGMENT_PROFIT.match(name) and any(
                m > n for m in wide_profit):
            item = None
        guessed = item == "sales" and name in ("計", "合計", "小計") and last not in ("external", "intersegment")
        if guessed and (seen & {"sales", "external", "profit"}):
            item = None
        if item in ("external", "intersegment") and early_sales:
            rows = [x for x in rows if x.item != "sales"]
            seen.discard("sales")
            early_sales = False
        if item is None or item in seen:
            last = item if item else last
            continue
        seen.add(item)
        last = item
        early_sales = early_sales or guessed
        for col, (lab, kind, cell) in enumerate(zip(labels, kinds, r.cells)):
            if cell is None or cell.value is None:
                continue
            rows.append(SegmentRow(lab, kind, item, scaled(cell.value, unit), col))
        if item == "profit":
            start = next((x.value for x in reversed(rows) if x.item == "profit" and x.kind == "consolidated"), None)
            tail = [SegmentRow(label, "subtotal", "profit", start)] if start is not None else None
    return tuple(rows), ()


def _bridge_column(g: Grid) -> int:
    for i, c in enumerate(g.columns):
        if any("当" in _compact(h) for h in c.headers):
            return i
    return len(g.columns) - 1


Bridge = tuple[tuple[SegmentRow, ...], tuple[SegmentRow, ...]]


def _bridge_groups(table: list[tuple[int, Line]], unit: UnitKind) -> list[list[tuple[str, Decimal]]]:
    if not any(split_amounts(line)[1] for _, line in table):
        return []
    try:
        g = grid([line for _, line in table])
        unit = _unit(g, [line for _, line in table]) if g.unit_note else unit
    except PdfLayoutError:
        return []
    col = _bridge_column(g)
    groups: list[list[tuple[str, Decimal]]] = []
    current: list[tuple[str, Decimal]] | None = None
    for r in g.rows:
        label = LABEL_NOISE.sub("", _compact(r.label))
        cell = r.cells[col] if col < len(r.cells) else None
        value = scaled(cell.value, unit) if cell is not None and cell.value is not None else Decimal(0)
        if BRIDGE_START.search(label):
            current = [(label, value)]
            continue
        if current is None:
            continue
        current.append((label, value))
        if BRIDGE_END.search(label):
            groups.append(current)
            current = None
    return groups


def _bridge(rest: list[tuple[int, Line]], unit: UnitKind) -> Bridge:
    start = next((i for i, (_, line) in enumerate(rest) if BRIDGE_HEAD.search(_compact(line.text))), None)
    if start is None:
        return (), ()
    groups: list[list[tuple[str, Decimal]]] = []
    pos = start + 1
    for _ in range(BRIDGE_TABLES):
        table, end = _table_lines(rest[pos:], min_columns=1)
        groups += _bridge_groups(table, unit)
        pos += end
        follow = next((i for i in range(pos, min(pos + BRIDGE_LOOKAHEAD, len(rest)))
                       if BRIDGE_NEXT.search(_compact(rest[i][1].text))), None)
        if follow is None:
            break
        pos = follow + 1
    profit = [g for g in groups if not BRIDGE_SALES.search(g[-1][0])]
    sales = [g for g in groups if BRIDGE_SALES.search(g[-1][0])]
    return _bridge_rows(profit, "profit"), _bridge_rows(sales, "sales")


def _bridge_rows(groups: list[list[tuple[str, Decimal]]], item: Item) -> tuple[SegmentRow, ...]:
    if not groups:
        return ()
    chosen = groups[-1]
    out = []
    for n, (label, value) in enumerate(chosen):
        kind: Kind = "subtotal" if n == 0 else "consolidated" if n == len(chosen) - 1 else (
            "other" if "その他" in label and ("利益" in label or item == "sales") else "reconciling")
        out.append(SegmentRow(label, kind, item, value))
    return tuple(out)


def section_blocks(html: str) -> list[list[Line]]:
    return [[line for _, line in body] for body in _blocks(_lines(html))]


def _lines(html: str) -> list[tuple[int, Line]]:
    return [(p.index, line) for p in drop_pre_correction(read_pages(html)) for line in p.lines]


def read_segments(html: str, start: date, period_end: date, side: Side = "当") -> Reading:
    lines = _lines(html)
    blocks = _blocks(lines)
    if not blocks:
        return Reading("not_found", "no-heading")
    if any(SINGLE.search(_compact(line.text)) for body in blocks for _, line in body[:SINGLE_REACH]):
        return Reading("not_found", "single-segment")
    reasons = []
    for body in blocks:
        parts = _parts(body, start, period_end, side)
        if not parts:
            reasons.append("no-current-period" if side == "当" else "no-prior-period")
            continue
        for current in parts:
            found = _read_part(current, body, reasons)
            if found is not None:
                return found
    return Reading("no_table", ",".join(dict.fromkeys(reasons)) or "empty")


Parsed = tuple[tuple[SegmentRow, ...], list[str], UnitKind, tuple[SegmentRow, ...]]


def _parse(table: list[tuple[int, Line]], body: list[tuple[int, Line]]) -> Parsed | str:
    if not any(len(split_amounts(line)[1]) >= MIN_COLUMNS for _, line in table):
        return "no-numbers"
    try:
        g = grid([line for _, line in table])
        unit = _unit(g, [line for _, line in table + body])
    except PdfLayoutError as exc:
        return f"layout:{exc}"
    labels = _header_labels(g, [line for _, line in table])
    rows, tail = _wide(g, unit, labels)
    if not rows:
        return "no-item-rows"
    return rows, labels, unit, tail


def _joined(rows: tuple[SegmentRow, ...], labels: list[str], more: Parsed) -> tuple[tuple[SegmentRow, ...], list[str]]:
    return rows + tuple(replace(r, col=r.col + len(labels)) for r in more[0]), labels + more[1]


def _bottom_only(parsed: Parsed | str, unit: UnitKind) -> bool:
    return not isinstance(parsed, str) and parsed[2] == unit and all(
        r.kind in ("reconciling", "consolidated") and not PERIOD_MARK.match(r.label) for r in parsed[0])


def _read_part(current: list[tuple[int, Line]], body: list[tuple[int, Line]], reasons: list[str]) -> Reading | None:
    pos = 0
    fallback: Reading | None = None
    head: Reading | None = None
    for _ in range(MAX_TABLES):
        if pos >= len(current):
            break
        table, end = _table_lines(current[pos:])
        rest = current[pos + end:]
        pos += max(end, 1)
        parsed = _parse(table, body)
        if isinstance(parsed, str):
            reasons.append(parsed)
            continue
        rows, labels, unit, tail = parsed
        if head is not None and head.unit == unit.name and not _terminal(head.rows):
            rows, labels = _joined(head.rows, list(head.labels), parsed)
        if _complete(rows) and not any(r.kind in ("reconciling", "consolidated") for r in rows) and rest:
            follow, follow_end = _table_lines(rest)
            more = _parse(follow, body)
            if _bottom_only(more, unit) and not any(BRIDGE_HEAD.search(_compact(x.text)) for _, x in follow):
                rows, labels = _joined(rows, labels, more)
                tail = tail or more[3]
                rest = rest[follow_end:]
        bridge, sales_bridge = _bridge(rest, unit)
        reading = Reading("parsed", "", unit.name, rows, table[0][0], tuple(labels), tail or bridge, sales_bridge)
        if _complete(rows) and (_terminal(rows) or head is not None):
            return reading
        head = reading
        fallback = fallback or reading
    return fallback


def _terminal(rows: tuple[SegmentRow, ...]) -> bool:
    return any(r.kind in ("total", "reconciling", "consolidated") for r in rows)


def _complete(rows: tuple[SegmentRow, ...]) -> bool:
    items = {r.item for r in rows}
    segments = {r.label for r in rows if r.kind == "segment"}
    return "profit" in items and bool(items & {"sales", "external"}) and len(segments) >= MIN_COLUMNS
