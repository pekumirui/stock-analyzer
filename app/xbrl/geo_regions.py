from __future__ import annotations

import io
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser

REVENUE, PPE = "revenue", "ppe"
METRICS = (REVENUE, PPE)
PARSED, OMITTED, NO_TABLE, FAILED, MISMATCH = "parsed", "omitted_domestic_90", "no_table", "failed", "mismatch"
IN_SEGMENTS = "in_segments"
ALL_DOMESTIC = "all_domestic:"

GEO_ELEMENTS: dict[str, str | None] = {
    "RevenuesFromExternalCustomersInformationForEachRegionTextBlock": REVENUE,
    "RevenuesFromExternalCustomersInformationForEachRegionNATextBlock": REVENUE,
    "DescriptionOfFactAndReasonWhyRevenuesFromExternalCustomersForEachRegionAreNotPresented": REVENUE,
    "PropertyPlantAndEquipmentInformationForEachRegionTextBlock": PPE,
    "PropertyPlantAndEquipmentInformationForEachRegionNATextBlock": PPE,
    "DescriptionOfFactAndReasonWhyPropertyPlantAndEquipmentForEachRegionAreNotPresented": PPE,
    "InformationAboutGeographicalAreasIFRSTextBlock": None,
}
NOTES_HEADING = "NotesIFRSTextBlock/geo_heading"
NOTES_ELEMENT = re.compile(r"^Notes(?:SegmentInformation\w*|ToConsolidatedFinancialStatements)IFRSTextBlock$")
SALES_PRIORITY = (
    "RevenueIFRS",
    "SalesIFRS",
    "NetSalesIFRS",
    "OperatingRevenuesIFRS",
    "Revenue2IFRS",
    "NetSales",
    "OperatingRevenue1",
    "OperatingRevenue2",
    "OperatingRevenues",
    "GrossOperatingRevenue",
    "Revenue",
    "NetSalesOfCompletedConstructionContracts",
    "NetSalesSummaryOfBusinessResults",
    "RevenueIFRSSummaryOfBusinessResults",
    "OperatingRevenue1SummaryOfBusinessResults",
    "RevenuesUSGAAPSummaryOfBusinessResults",
    "OrdinaryIncomeBNK",
    "OrdinaryIncomeINS",
)
BS_PPE = "PropertyPlantAndEquipment"
UNIT_YEN = {"円": 1, "千円": 1_000, "百万円": 1_000_000, "千万円": 10_000_000, "億円": 100_000_000, "十億円": 1_000_000_000}
COPY = "\x00"

_GEO_HEADING = re.compile(r"地域(?:ごと|別)?(?:に関する|の)?情報")
_HEADING_STYLES = (
    re.compile(r"^[(（]\s*[0-9]+\s*[)）]"),
    re.compile(r"^[0-9]+\s*[.．]"),
    re.compile(r"^[①-⑳]"),
    re.compile(r"^[(（]\s*[a-zA-Z]\s*[)）]"),
)
_NOTE_NUMBER = re.compile(r"^([0-9]{1,2})\s+\S")
_ALWAYS_STOP = re.compile(r"主要な顧客|^【")
_BLOCK_TAGS = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "table", "tr"}
_FOOTNOTE = re.compile(r"[※＊*]\s*\d*|\(注\s*\d*\)|注\s*\d+|\*+|†")
_SPACE = re.compile(r"\s+")
_NUMBER = re.compile(r"^(?P<neg>[△▲-]?)(?P<open>\(?)(?P<body>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?(?P<close>\)?)$")
_DASH = re.compile(r"^[-‐‑–—―ー─━]+$")
_UNIT = re.compile(r"[(（]?単[位価]\s*[:：]?\s*([^\s)）]+)[)）]?|[(（]\s*((?:千|百万|億|十億)?円)\s*[)）]|^((?:千|百万|億|十億)円)$")
_PRIOR = re.compile(r"^前(?:連結)?(?:会計年度|事業年度|中間|期|年度|第)|^前連結|移行日")
_CURRENT = re.compile(r"^当(?:連結)?(?:会計年度|事業年度|中間|期|年度|第)|^当連結")
_HEADING_LEAD = re.compile(r"^[(（]?[0-9０-９a-zａ-ｚ①-⑳ⅰ-ⅹ]{1,2}[)）.．]?\s*|^[ⅰ-ⅹ①-⑳]")
_REVENUE_WORD = re.compile(r"売上|収益")
_PPE_WORD = re.compile(r"固定資産|非流動資産|有形|長期性資産")
_PCT_WORD = re.compile(r"構成比|比率|%|％")
_AXIS_WORD = re.compile(r"前|当|年度|期|\d{4}年|\d{4}/|売上|収益|資産|構成比|金額")
_YEAR = re.compile(r"(\d{4})年|(\d{4})/|(\d{4})-|令和\s*(\d+)年|平成\s*(\d+)年")
_REGION_WORD = re.compile(
    r"日本|本邦|国内|海外|アジア|米|欧|州|中国|その他|合計|計|国|地域|インド|タイ|台湾|韓国|豪|中東|アフリカ|"
    r"シンガポール|ベトナム|インドネシア|ドイツ|英|フランス|カナダ|メキシコ|ブラジル|香港|フィリピン|"
    r"マレーシア|オセアニア|ヨーロッパ|アメリカ|Japan|America|Europe|Asia|EMEA|ロシア|中南米|中近東",
    re.I,
)
_DOMESTIC = re.compile(r"日本|本邦|国内|japan", re.I)
_NOT_DOMESTIC = re.compile(r"以外|除く|海外|外国")
_TOTAL = re.compile(r"^(?:合計|総計|計|全体|連結|連結計|連結合計|連結財務諸表計上額|連結損益計算書計上額|合計額|全社計|総合計|(?:連結)?(?:外部顧客(?:へ|から)の)?(?:売上収益|売上高|営業収益|経常収益|収益)(?:合計|計)?)$")
_ADJUST = re.compile(r"調整|消去|全社")
_OVERSEAS_SUBTOTAL = re.compile(r"^海外.*(?:計|売上|収益)")
_SUBTOTAL = re.compile(r".+(?:計|小計|合計)$")
_BREAKDOWN = re.compile(r"^[(（]?(?:うち|内)|のうち")
_PAIR = re.compile(r"^(?P<a>[△▲-]?[\d,]+)\s*[(（](?P<b>[\d,]+)[)）]$")
_CELL_UNIT = re.compile(r"^([△▲-]?[\d,]+|[-‐‑–—―ー─━]+)((?:千|百万|億)?円)$")
_PAIR_LABEL = re.compile(r"^(?P<main>.+?)[(（](?P<sub>(?:うち|内).+?)[)）]$")
_SECTION_HEADING = re.compile(r"自.*至|^\S{0,12}[(（]\d{4}年")
_OMIT = re.compile(r"省略|該当事項はありません|記載していません|記載しておりません|ないため|ありません")
_OMIT_STRICT = re.compile(r"省略|該当事項はありません|記載していません|記載しておりません|ないため")
_DOMESTIC_OMIT = re.compile(r"90|９０|本邦|国内|単一|海外|日本|在外|国外")
_IN_SEGMENTS = re.compile(
    r"セグメント情報(?:の中)?(?:に|で)同様の情報|セグメント情報に記載して|報告セグメント(?:の区分)?と同一|"
    r"地域別(?:の)?セグメント|報告セグメントごとの売上高"
)
_ALL_DOMESTIC = re.compile(r"(?:すべて|全て)(?:の[^。]{0,30}?は)?(?:が)?(?:本邦|日本|国内)|本邦以外.{0,40}(?:ない|ありません|ございません|おりません)")
_INSURANCE = re.compile(r"保険料")
_SALES = re.compile(r"Sales|Revenue|OrdinaryIncome(?:BNK|INS)")
_NOT_SALES = re.compile(r"Cost|Ratio|Per|Segment|Change|Increase|Decrease|Percent|Growth|Deferred|Unearned|Receivable|Advance|TextBlock|Reportable")
_TAG_PREFIX = re.compile(r"<(/?)[A-Za-z][\w.-]*:")
_STATUS_RANK = {PARSED: 0, FAILED: 1, OMITTED: 2, IN_SEGMENTS: 3, NO_TABLE: 4}


@dataclass(frozen=True)
class GeoRegion:
    seq: int
    region_label: str
    raw_label: str
    is_domestic: bool | None
    is_total: bool
    in_sum: bool
    value: int


@dataclass(frozen=True)
class GeoTable:
    metric: str
    status: str
    reason: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    is_consolidated: bool | None = None
    unit_yen: int | None = None
    total_yen: int | None = None
    sales_yen: int | None = None
    regions: tuple[GeoRegion, ...] = ()


@dataclass(frozen=True)
class GeoReading:
    accounting_standard: str | None
    tables: tuple[GeoTable, ...]


@dataclass
class Table:
    grid: list[list[str]]


@dataclass
class _Block:
    element: str
    context: str
    start: str | None
    end: str | None
    consolidated: bool
    html: str
    items: list | None = None


@dataclass
class _Instance:
    accounting_standard: str | None = None
    blocks: list[_Block] = field(default_factory=list)
    notes: list[_Block] = field(default_factory=list)
    facts: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass
class _Row:
    label: str
    value: int
    is_total: bool
    is_domestic: bool | None
    in_sum: bool


@dataclass
class _Read:
    status: str
    reason: str | None = None
    unit_yen: int | None = None
    rows: list[_Row] = field(default_factory=list)
    tables: int = 1
    unit_guessed: bool = False
    options: list[_Read] = field(default_factory=list)


@dataclass
class Series:
    label: str
    cells: list[tuple[str, int | float]]
    kind: str | None = None


class _Flatten(HTMLParser):
    def __init__(self, nested_first: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[str | Table] = []
        self.text: list[str] = []
        self.tables: list[list[list[tuple[str, int, int]]]] = []
        self.cell: list[str] | None = None
        self.span = (1, 1)
        self.nested_first = nested_first
        self.outer: list[tuple[list[str], tuple[int, int]]] = []

    def _flush(self) -> None:
        text = _SPACE.sub(" ", "".join(self.text)).strip()
        if text:
            self.items.append(text)
        self.text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            if self.cell is None:
                self._flush()
            elif self.nested_first:
                self.outer.append((self.cell, self.span))
                self.cell = None
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables:
            if not self.tables[-1]:
                self.tables[-1].append([])
            self.cell = []
            self.span = (_int(a.get("rowspan")), _int(a.get("colspan")))
        elif tag in _BLOCK_TAGS:
            if self.cell is not None:
                self.cell.append(" ")
            else:
                self._flush()

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.tables:
            text = _SPACE.sub(" ", "".join(self.cell)).strip()
            self.tables[-1][-1].append((text, *self.span))
            self.cell = None
        elif tag == "table" and self.tables:
            rows = self.tables.pop()
            if self.outer and len(self.outer) == len(self.tables):
                self.cell, self.span = self.outer.pop()
                self.cell.append(next((text for row in rows for text, _, _ in row if text), ""))
            else:
                self.items.append(Table(_expand(rows)))
        elif tag in _BLOCK_TAGS and self.cell is None:
            self._flush()

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        elif not self.tables:
            self.text.append(data)

    def close(self):
        super().close()
        self._flush()


def _int(raw: str | None) -> int:
    try:
        return max(1, min(int(raw or 1), 50))
    except ValueError:
        return 1


def _expand(rows: list[list[tuple[str, int, int]]]) -> list[list[str]]:
    grid: dict[tuple[int, int], str] = {}
    for r, row in enumerate(rows):
        c = 0
        for text, rowspan, colspan in row:
            while (r, c) in grid:
                c += 1
            for dr in range(rowspan):
                for dc in range(colspan):
                    grid[(r + dr, c + dc)] = text if dr == dc == 0 or not text else COPY + text
            c += colspan
    if not grid:
        return []
    nrows = max(r for r, _ in grid) + 1
    ncols = max(c for _, c in grid) + 1
    out = [[grid.get((r, c), "") for c in range(ncols)] for r in range(nrows)]
    out = [row for row in out if any(cell for cell in row)]
    keep = [c for c in range(ncols) if any(row[c] for row in out)]
    return [[row[c] for c in keep] for row in out]


def flatten(html: str, nested_first: bool = False) -> list[str | Table]:
    parser = _Flatten(nested_first)
    parser.feed(html)
    parser.close()
    return parser.items


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def clean_label(text: str) -> str:
    text = _SPACE.sub("", text.replace(COPY, "").replace("　", ""))
    if find_unit(text):
        text = _UNIT.sub("", unicodedata.normalize("NFKC", text))
    text = _FOOTNOTE.sub("", text)
    text = re.sub(r"[（(]注[)）]?$|[（(]\s*[)）]", "", text)
    return text.strip()


def parse_number(text: str) -> int | float | None:
    if text.startswith(COPY):
        return None
    s = _FOOTNOTE.sub("", _norm(text)).replace(" ", "").replace("−", "-").replace("ー", "-")
    if not s:
        return None
    if _DASH.match(s):
        return 0
    m = _NUMBER.match(s)
    if not m or bool(m.group("open")) != bool(m.group("close")):
        return None
    value: int | float = int(m.group("body").replace(",", ""))
    if m.group("frac"):
        value = float(m.group("body").replace(",", "") + m.group("frac"))
    if m.group("neg") or m.group("open"):
        value = -value
    return value


def find_unit(text: str) -> str | None:
    s = _SPACE.sub("", _norm(text))
    m = _UNIT.search(s)
    if not m:
        return None
    return (m.group(1) or m.group(2) or m.group(3)).strip("()（）")


def _year_key(label: str) -> int | None:
    m = _YEAR.search(_norm(label))
    if not m:
        return None
    if m.group(4):
        return 2018 + int(m.group(4))
    if m.group(5):
        return 1988 + int(m.group(5))
    return int(next(g for g in m.groups()[:3] if g))


def _period(label: str) -> str | None:
    s = _HEADING_LEAD.sub("", _norm(label).replace(" ", ""))
    prior = bool(_PRIOR.search(s))
    current = bool(_CURRENT.search(s))
    if prior and "当" in s:
        return None
    if prior:
        return "prior"
    if current:
        return "current"
    return None


def _kind(label: str) -> str | None:
    s = _norm(label)
    ppe = bool(_PPE_WORD.search(s))
    revenue = bool(_REVENUE_WORD.search(s))
    if ppe == revenue:
        return None
    return PPE if ppe else REVENUE


def _axis_score(labels: list[str]) -> float:
    if not labels:
        return 0.0
    region = sum(1 for x in labels if _REGION_WORD.search(_norm(x)))
    axis = sum(1 for x in labels if _AXIS_WORD.search(_norm(x)))
    return (region - axis) / len(labels)


def _join(parts: list[str]) -> str:
    out: list[str] = []
    for part in parts:
        if part and part not in out:
            out.append(part)
    return "/".join(out)


def _is_pct(text: str) -> bool:
    return bool(re.search(r"\d\s*[%％]", text))


def _join_split_parens(grid: list[list[str]]) -> list[list[str]]:
    out = [list(row) for row in grid]
    for row in out:
        for j in range(len(row) - 1):
            if re.fullmatch(r"[(（]\s*[△▲-]?[\d,]+", _norm(row[j]).strip()) and _norm(row[j + 1]).strip() in (")", "）"):
                row[j] = row[j] + ")"
                row[j + 1] = ""
    return out


def _numeric_cell(cell: str) -> bool:
    return find_unit(cell) is None and (parse_number(cell) is not None or bool(_PAIR.match(_SPACE.sub("", _norm(cell)))))


def _numeric_row(row: list[str]) -> bool:
    return any(_numeric_cell(c) for c in row)


def _label_only(row: list[str]) -> bool:
    return bool(row and row[0] and not row[0].startswith(COPY)) and all(not c or c.startswith(COPY) for c in row[1:])


def _row_leaf(row: list[str]) -> str:
    labels = []
    for cell in row:
        if _numeric_cell(cell):
            break
        if cell:
            labels.append(clean_label(cell))
    return labels[-1] if labels else ""


def split_stacked(grid: list[list[str]]) -> list[list[list[str]]]:
    grid = _join_split_parens(grid)
    first = next((i for i, row in enumerate(grid) if _numeric_row(row)), None)
    if first is None:
        return [grid]
    head = [row for row in grid[:first] if not _label_only(row)]
    out: list[list[list[str]]] = []
    cur = list(grid[:first])
    data_seen = after_total = False
    for row in grid[first:]:
        if _numeric_row(row):
            cur.append(row)
            data_seen = True
            after_total = bool(_TOTAL.match(_norm(_row_leaf(row))))
        elif data_seen and _label_only(row) and (after_total or _kind(row[0])):
            out.append(cur)
            cur = head + [row]
            data_seen = after_total = False
        elif data_seen and any(c and not c.startswith(COPY) for c in row[1:]) and not any(_is_pct(c) for c in row):
            out.append(cur)
            cur = [row]
            data_seen = after_total = False
        else:
            cur.append(row)
    out.append(cur)
    return out


def _strip_cell_units(grid: list[list[str]]) -> tuple[list[list[str]], str | None]:
    units = set()
    out = []
    for row in grid:
        cells = []
        for cell in row:
            m = _CELL_UNIT.match(_SPACE.sub("", _norm(cell))) if not cell.startswith(COPY) else None
            if m:
                units.add(m.group(2))
                cell = m.group(1)
            cells.append(cell)
        out.append(cells)
    return out, (units.pop() if len(units) == 1 else None)


def _lift_inline_headers(grid: list[list[str]]) -> list[list[str]]:
    for i in range(len(grid) - 1):
        row, below = grid[i], grid[i + 1]
        labels = {j for j, c in enumerate(row) if c and not c.startswith(COPY) and not _numeric_cell(c) and find_unit(c) is None}
        if not labels or not any(_numeric_cell(c) for c in row):
            continue
        if all(_numeric_cell(below[j]) for j in labels) and all(
            not below[j] or below[j].startswith(COPY) for j in range(len(row)) if j not in labels
        ):
            head = [row[j] if j in labels else "" for j in range(len(row))]
            data = [below[j] if j in labels else row[j] for j in range(len(row))]
            return grid[:i] + [head, data] + grid[i + 2:]
    return grid


def _inherit_blank_headers(grid: list[list[str]], header_rows: range, label_cols: range, data_rows: list[int]) -> list[list[str]]:
    out = [list(row) for row in grid]
    ncols = len(grid[0]) if grid else 0
    for i in header_rows[:-1]:
        for j in range(label_cols.stop, ncols):
            if not grid[i][j] and any(grid[k][j] for k in header_rows if k > i):
                left = next((grid[i][c] for c in range(j - 1, label_cols.stop - 1, -1) if grid[i][c]), "")
                out[i][j] = left.replace(COPY, "")
    for j in label_cols[:-1]:
        for n, i in enumerate(data_rows):
            if not grid[i][j] and any(grid[i][c] for c in label_cols if c > j):
                above = next((grid[r][j] for r in data_rows[:n][::-1] if grid[r][j]), "")
                out[i][j] = above.replace(COPY, "")
    return out


def _unit_only(row: list[str]) -> bool:
    cells = [c for c in row if c and not c.startswith(COPY)]
    return bool(cells) and all(find_unit(c) and not clean_label(c) for c in cells)


def _unwrap(parts: list[list[list[str]]]) -> list[list[str]] | None:
    bodies = [[row for row in part if not _unit_only(row)] for part in parts]
    if len(parts) < 2 or any(len(b) < 2 or _numeric_row(b[0]) for b in bodies):
        return None
    height = max(len(b) for b in bodies)
    bodies = [[[COPY + c if c else "" for c in b[0]]] * (height - len(b)) + b for b in bodies]
    rows = [[c for body in bodies for c in body[r]] for r in range(height)]
    width = len(rows[0])
    return [row + [""] * (width - len(row)) for row in parts[0] if _unit_only(row)] + rows


def _with_unwrapped(items: list) -> list:
    out = list(items)
    run: list[list[list[str]]] = []
    for item in items + [""]:
        if isinstance(item, Table) and item.grid:
            run.append(item.grid)
            continue
        if wide := _unwrap(run):
            out.append(Table(wide))
        run = []
    return out


def table_series(grid: list[list[str]], fallback: bool = False) -> tuple[list[Series], str | None, str]:
    grid = _join_split_parens(grid)
    cell_unit = None
    if fallback:
        grid, cell_unit = _strip_cell_units(grid)
        grid = _lift_inline_headers(grid)
    unit = next((u for row in grid for cell in row if (u := find_unit(cell))), None) or cell_unit
    pairs = {(i, j): m for i, row in enumerate(grid) for j, cell in enumerate(row) if (m := _PAIR.match(_SPACE.sub("", _norm(cell))))}
    nums = [
        [parse_number(pairs[(i, j)].group("a")) if (i, j) in pairs else parse_number(cell) if find_unit(cell) is None else None for j, cell in enumerate(row)]
        for i, row in enumerate(grid)
    ]
    data_rows = [i for i, row in enumerate(nums) if any(v is not None for v in row)]
    if not data_rows:
        return [], unit, "no_numbers"
    for i in range(data_rows[0], data_rows[-1] + 1):
        if i not in data_rows and any(c and not c.startswith(COPY) for c in grid[i][1:]) and not any(_is_pct(c) for c in grid[i]):
            return [], unit, f"mixed_row:{' '.join(grid[i])[:30]}"
    num_cols = sorted({j for i in data_rows for j, v in enumerate(nums[i]) if v is not None})
    first_num_col = num_cols[0]
    header_rows = range(data_rows[0])
    label_cols = range(first_num_col)
    for i in data_rows:
        for j in range(first_num_col, len(grid[i])):
            cell = grid[i][j]
            if cell and not cell.startswith(COPY) and nums[i][j] is None and find_unit(cell) is None and not _is_pct(cell):
                return [], unit, f"mixed_cell:{cell[:30]}"
    if fallback:
        grid = _inherit_blank_headers(grid, header_rows, label_cols, data_rows)

    def col_label(j: int) -> str:
        return _join([clean_label(grid[i][j]) for i in header_rows])

    def row_label(i: int) -> str:
        return _join([clean_label(grid[i][j]) for j in label_cols])

    corner = " ".join(grid[i][j] for i in header_rows for j in label_cols)
    corner_kind = _kind(corner)
    row_labels = [row_label(i) for i in data_rows]
    col_labels = [col_label(j) for j in num_cols]
    vertical_score = _axis_score(row_labels)
    horizontal_score = _axis_score(col_labels)
    vertical = vertical_score > horizontal_score or (vertical_score == horizontal_score and len(data_rows) >= 2)
    series: list[Series] = []

    def with_pairs(cells_at: list[tuple[str, int, int]]) -> list[tuple[str, int | float]]:
        out: list[tuple[str, int | float]] = []
        for label, i, j in cells_at:
            if nums[i][j] is None:
                continue
            m = _PAIR_LABEL.match(label)
            if (i, j) in pairs and m:
                out.append((m.group("main"), nums[i][j]))
                out.append((m.group("sub"), int(pairs[(i, j)].group("b").replace(",", ""))))
            else:
                out.append((label, nums[i][j]))
        return out

    if vertical:
        for j, label in zip(num_cols, col_labels):
            cells = with_pairs([(row_labels[k], i, j) for k, i in enumerate(data_rows)])
            if label and _PCT_WORD.search(_norm(label)):
                continue
            series.append(Series(label, cells, _kind(label) or corner_kind))
    else:
        for k, i in enumerate(data_rows):
            if row_labels[k] and _PCT_WORD.search(_norm(row_labels[k])):
                continue
            cells = with_pairs([(col_labels[n], i, j) for n, j in enumerate(num_cols)])
            series.append(Series(row_labels[k], cells, _kind(row_labels[k]) or corner_kind))
    return series, unit, "vertical" if vertical else "horizontal"


def _pick_current(series: list[Series]) -> list[Series]:
    periods = [_period(s.label) for s in series]
    if "current" in periods or "prior" in periods:
        return [s for s, p in zip(series, periods) if p != "prior"]
    years = [_year_key(s.label) for s in series]
    if len([y for y in years if y]) >= 2:
        latest = max(y for y in years if y)
        return [s for s, y in zip(series, years) if y in (None, latest)]
    return series


def _is_total_label(label: str) -> bool:
    s = _norm(label)
    return bool(_TOTAL.match(s.rsplit("/", 1)[-1]) or _TOTAL.match(s))


def _row_role(label: str) -> tuple[bool, bool | None, bool]:
    s = _norm(label)
    leaf = s.rsplit("/", 1)[-1]
    if _is_total_label(label):
        return True, None, False
    if _BREAKDOWN.search(leaf):
        return False, bool(_DOMESTIC.search(leaf)) and not _NOT_DOMESTIC.search(leaf), False
    if _ADJUST.search(leaf):
        return False, None, True
    subtotal = bool(_SUBTOTAL.match(leaf)) or bool(_OVERSEAS_SUBTOTAL.match(leaf))
    domestic = bool(_DOMESTIC.search(leaf)) and not _NOT_DOMESTIC.search(leaf)
    return False, domestic, not subtotal


def region_label(raw: str) -> str:
    segments = raw.split("/")
    while len(segments) > 1 and _kind(segments[0]):
        segments.pop(0)
    return "/".join(segments)


def _sum_matches(rows: list[_Row], unit: int) -> bool:
    totals = [r for r in rows if r.is_total]
    parts = [r for r in rows if r.in_sum]
    return bool(totals) and abs(sum(r.value for r in parts) - totals[-1].value) <= unit * max(1, len(parts))


def _resolve_subtotals(rows: list[_Row], unit: int) -> None:
    if not any(r.is_total for r in rows) or _sum_matches(rows, unit):
        return
    labelled = [r for r in rows if not r.in_sum and not r.is_total and not _BREAKDOWN.search(_norm(r.label).rsplit("/", 1)[-1])]
    for r in labelled:
        r.in_sum = True
    if labelled and _sum_matches(rows, unit):
        return
    for r in labelled:
        r.in_sum = False
    parts = [r for r in rows if r.in_sum]
    for idx, r in enumerate(parts):
        for run in (parts[idx + 1:], parts[:idx][::-1]):
            acc = 0
            for k, other in enumerate(run):
                acc += other.value
                if k >= 1 and abs(acc - r.value) <= unit * (k + 1):
                    r.in_sum = False
                    if _sum_matches(rows, unit):
                        return
                    r.in_sum = True
                    break


def _resolve_nested(rows: list[_Row], unit: int) -> None:
    if not any(r.is_total for r in rows) or _sum_matches(rows, unit):
        return
    parts = [r for r in rows if r.in_sum]
    parents = []
    for idx, r in enumerate(parts):
        acc = 0
        for k, other in enumerate(parts[idx + 1:]):
            acc += other.value
            if k >= 1 and abs(acc - r.value) <= unit * (k + 1):
                parents.append(r)
                break
    for r in parents:
        r.in_sum = False
    if not _sum_matches(rows, unit):
        for r in parents:
            r.in_sum = True


def _domestic_preference(chosen: list[tuple[Series, str | None, int]]) -> list[tuple[Series, str | None, int]]:
    if len(chosen) <= 1:
        return chosen
    with_domestic = [c for c in chosen if any(_row_role(label)[1] for label, _ in c[0].cells)]
    if with_domestic:
        chosen = with_domestic
    with_total = [c for c in chosen if any(_row_role(label)[0] for label, _ in c[0].cells)]
    return with_total or chosen


def omission_sentence(text: str) -> str:
    s = _SPACE.sub("", _norm(text))
    m = _OMIT.search(s)
    if not m:
        return ""
    start = max(s.rfind("。", 0, m.start()) + 1, m.start() - 70)
    return s[start:m.end() + 10]


def _sentence(s: str, m: re.Match) -> str:
    start = max(s.rfind("。", 0, m.start()) + 1, m.start() - 70)
    end = s.find("。", m.end())
    return s[start:end + 1 if end >= 0 else len(s)][:120]


def _text_read(text: str) -> _Read | None:
    s = _SPACE.sub("", _norm(text))
    if _OMIT.search(s):
        sentence = omission_sentence(text)
        if _IN_SEGMENTS.search(sentence):
            return _Read(IN_SEGMENTS, sentence)
        return _Read(OMITTED if _DOMESTIC_OMIT.search(s) else NO_TABLE, sentence or None)
    if m := _IN_SEGMENTS.search(s):
        return _Read(IN_SEGMENTS, _sentence(s, m))
    if m := _ALL_DOMESTIC.search(s):
        return _Read(OMITTED, ALL_DOMESTIC + _sentence(s, m))
    return None


def _kind_omission(text: str, kind: str) -> _Read | None:
    word = _REVENUE_WORD if kind == REVENUE else _PPE_WORD
    sentences = [x for x in _SPACE.sub("", _norm(text)).split("。") if word.search(x)]
    segments = [x for x in sentences if _IN_SEGMENTS.search(x)]
    if segments:
        return _Read(IN_SEGMENTS, segments[0][-120:])
    found = [x for x in sentences if _OMIT_STRICT.search(x)]
    domestic = [x for x in found if _DOMESTIC_OMIT.search(x)]
    if domestic:
        return _Read(OMITTED, domestic[0][-120:])
    if found:
        return _Read(NO_TABLE, found[0][-120:])
    if _OMIT.search(_SPACE.sub("", _norm(text))):
        return None
    everywhere = [x for x in sentences if _ALL_DOMESTIC.search(x)]
    return _Read(OMITTED, ALL_DOMESTIC + everywhere[0][-120:]) if everywhere else None


def _series_rows(series: Series, mult: int) -> list[_Row] | None:
    rows: list[_Row] = []
    for order, (label, value) in enumerate(series.cells):
        if not label and order == len(series.cells) - 1 and order >= 2:
            is_total, domestic, in_sum = True, None, False
        elif not label:
            return None
        else:
            is_total, domestic, in_sum = _row_role(label)
        if not in_sum and not is_total:
            value = abs(value)
        rows.append(_Row(label, round(value * mult), is_total, domestic, in_sum))
    labels = {r.label for r in rows}
    for r in rows:
        if "/" in r.label and r.label.rsplit("/", 1)[0] in labels:
            r.in_sum = False
    for r in [r for r in rows if r.is_total][:-1]:
        r.is_total = False
    return rows


def _merge(per_table: list[list[_Row]]) -> list[_Row]:
    merged: dict[str, _Row] = {}
    for rows in per_table:
        for r in rows:
            if r.label in merged:
                merged[r.label].value += r.value
            else:
                merged[r.label] = _Row(r.label, r.value, r.is_total, r.is_domestic, r.in_sum)
    return list(merged.values())


def _build(kind: str, chosen: list[tuple[Series, str | None, int]]) -> _Read:
    chosen = _domestic_preference(chosen)
    if len(chosen) > 1:
        if any(_INSURANCE.search(s.label) for s, _, _ in chosen):
            return _Read(FAILED, "insurance_premiums")
        tables = {t for _, _, t in chosen}
        totals = [c for c in chosen if _is_total_label(c[0].label)]
        if len(tables) == 1 and len(totals) == 1:
            chosen = totals
        elif len(tables) < len(chosen):
            return _Read(FAILED, f"{kind}_series={len(chosen)}")
    mults = [UNIT_YEN.get(unit or "") for _, unit, _ in chosen]
    if None in mults:
        return _Read(FAILED, f"unit={next(u for (_, u, _), m in zip(chosen, mults) if m is None)}")
    per_table = [_series_rows(s, m) for (s, _, _), m in zip(chosen, mults)]
    if any(rows is None for rows in per_table):
        return _Read(FAILED, "empty_label")
    if len(per_table) > 1 and not all(any(r.is_total for r in rows) for rows in per_table):
        return _Read(FAILED, f"{kind}_series={len(chosen)}")
    rows = per_table[0] if len(per_table) == 1 else _merge(per_table)
    unit = max(mults)
    _resolve_subtotals(rows, unit)
    return _Read(PARSED, unit_yen=unit, rows=rows, tables=len(per_table))


def _group_reads(group: list[tuple[Series, str | None, int]]) -> list[_Read]:
    known = [UNIT_YEN.get(unit or "") for _, unit, _ in group]
    if any(m is None and unit for (_, unit, _), m in zip(group, known)):
        return []
    guessed = None in known
    out = []
    for guess in UNIT_YEN.values() if guessed else (None,):
        mults = [m or guess for m in known]
        per_table = [_series_rows(s, m) for (s, _, _), m in zip(group, mults)]
        if any(rows is None for rows in per_table):
            continue
        if len(per_table) > 1 and not all(any(r.is_total for r in rows) for rows in per_table):
            continue
        rows = per_table[0] if len(per_table) == 1 else _merge(per_table)
        unit = max(mults)
        _resolve_subtotals(rows, unit)
        _resolve_nested(rows, unit)
        out.append(_Read(PARSED, unit_yen=unit, rows=rows, tables=len(per_table), unit_guessed=guessed))
    return out


def _options(chosen: list[tuple[Series, str | None, int]], loose: list[tuple[Series, str | None, int]]) -> _Read:
    if any(_INSURANCE.search(s.label) for s, _, _ in chosen):
        return _Read(FAILED, "insurance_premiums")
    singles = sorted(chosen, key=lambda c: (c[2], "外部顧客" not in _norm(c[0].label)))
    groups = ([_domestic_preference(chosen)] if len(chosen) > 1 else []) + [[c] for c in singles + loose]
    return _Read(FAILED, "no_option", options=[read for group in groups for read in _group_reads(group)])


def _parse_block(block: _Block, fallback: bool = False, nested_first: bool = False) -> dict[str, _Read]:
    default_kind = GEO_ELEMENTS.get(block.element)
    kinds = (default_kind,) if default_kind else METRICS
    if not block.element.endswith("TextBlock") and block.items is None:
        read = _text_read(block.html) or _Read(NO_TABLE)
        return {k: read for k in kinds}
    if block.items is None and "<" not in block.html and re.search(r"\d,\d{3}", block.html):
        return {k: _Read(FAILED, "no_html") for k in kinds}
    items = block.items if block.items is not None else flatten(block.html, nested_first)
    if fallback:
        items = _with_unwrapped(items)
    section: str | None = None
    unit: str | None = None
    heading_kind = default_kind
    picked: dict[str, list[tuple[Series, str | None, int]]] = {}
    loose: list[tuple[Series, str | None, int]] = []
    seen_numbers = False
    mixed: list[str] = []
    texts: list[str] = []

    def read_text(text: str) -> None:
        nonlocal unit, section, heading_kind
        texts.append(text)
        unit = find_unit(text) or unit
        if len(text) <= 40 or _SECTION_HEADING.search(_norm(text)[:60]):
            section = _period(text) or section
        if len(text) <= 80:
            heading_kind = _kind(text) or heading_kind

    for index, item in enumerate(items):
        if isinstance(item, str):
            read_text(item)
            continue
        for part, grid in enumerate(split_stacked(item.grid)):
            series, table_unit, shape = table_series(grid, fallback)
            if shape.startswith("mixed"):
                seen_numbers = True
                if section != "prior":
                    mixed.append(shape)
                continue
            if shape == "no_numbers":
                for cell in (c for row in grid for c in row):
                    read_text(cell)
                continue
            seen_numbers = True
            if section == "prior":
                continue
            for s in _pick_current(series):
                kind = s.kind or heading_kind or default_kind
                if fallback and kind is None:
                    loose.append((s, table_unit or unit, index * 100 + part))
                if kind is None or (default_kind and kind != default_kind):
                    continue
                picked.setdefault(kind, []).append((s, table_unit or unit, index * 100 + part))
    text = " ".join(texts)
    if fallback:
        return {k: _options(picked.get(k, []), loose if k == REVENUE else []) for k in kinds}
    if not seen_numbers:
        whole = _text_read(text) or _Read(NO_TABLE, text[:80] or None)
        return {k: (len(kinds) > 1 and _kind_omission(text, k)) or whole for k in kinds}
    if mixed:
        return {k: _Read(FAILED, mixed[0]) for k in kinds}
    if not picked:
        return {k: _kind_omission(text, k) or _Read(FAILED, "no_current_series") for k in kinds}
    out = {}
    for k in kinds:
        if k in picked:
            out[k] = _build(k, picked[k])
        else:
            out[k] = _kind_omission(text, k) or _Read(NO_TABLE, f"no_{k}_table")
    return out


def _inner_html(el: ET.Element) -> str:
    if len(el) == 0:
        return el.text or ""
    inner = (el.text or "") + "".join(ET.tostring(child, encoding="unicode") for child in el)
    return _TAG_PREFIX.sub(r"<\1", inner)


def _context_meta(el: ET.Element) -> tuple[str | None, str | None, bool, int]:
    start = el.findtext("{*}period/{*}startDate")
    end = el.findtext("{*}period/{*}endDate") or el.findtext("{*}period/{*}instant")
    members = [m.text or "" for m in el.iter() if m.tag.endswith("explicitMember")]
    return start, end, not any("NonConsolidated" in m for m in members), len(members)


def _read_instance(zf: zipfile.ZipFile, name: str) -> _Instance:
    inst = _Instance()
    contexts: dict[str, tuple[str | None, str | None, bool, int]] = {}
    with zf.open(name) as fh:
        for _, el in ET.iterparse(fh):
            tag = el.tag if isinstance(el.tag, str) else ""
            local = tag.rsplit("}", 1)[-1]
            if local == "context":
                contexts[el.get("id", "")] = _context_meta(el)
                el.clear()
                continue
            ctx = el.get("contextRef")
            if ctx is None:
                continue
            current = not ctx.startswith("Prior")
            start, end, consolidated, members = contexts.get(ctx, (None, None, True, 0))
            if tag.startswith("{http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei"):
                if local == "AccountingStandardsDEI":
                    inst.accounting_standard = el.text
            elif local in GEO_ELEMENTS and current:
                inst.blocks.append(_Block(local, ctx, start, end, consolidated, _inner_html(el)))
            elif NOTES_ELEMENT.match(local) and current:
                inst.notes.append(_Block(local, ctx, start, end, consolidated, _inner_html(el)))
            elif el.get("decimals") is not None and current and members <= 1 and (
                (_SALES.search(local) and not _NOT_SALES.search(local)) or local == BS_PPE
            ):
                try:
                    inst.facts.setdefault(ctx, {})[local] = int(float(el.text or ""))
                except ValueError:
                    pass
            el.clear()
    return inst


def _ixbrl_blocks(zf: zipfile.ZipFile, wanted: set[tuple[str, str]]) -> dict[tuple[str, str], str]:
    found: dict[tuple[str, str], ET.Element] = {}
    continuations: dict[str, ET.Element] = {}
    for name in sorted(n for n in zf.namelist() if n.startswith("XBRL/PublicDoc/") and n.endswith(".htm")):
        try:
            root = ET.fromstring(zf.read(name))
        except ET.ParseError:
            continue
        for el in root.iter():
            tag = el.tag if isinstance(el.tag, str) else ""
            if tag.endswith("}nonNumeric"):
                key = ((el.get("name") or "").rsplit(":", 1)[-1], el.get("contextRef") or "")
                if key in wanted:
                    found[key] = el
            elif tag.endswith("}continuation") and el.get("id"):
                continuations[el.get("id")] = el
    out = {}
    for key, el in found.items():
        html = _inner_html(el)
        nxt, seen = el.get("continuedAt"), set()
        while nxt and nxt in continuations and nxt not in seen:
            seen.add(nxt)
            html += _inner_html(continuations[nxt])
            nxt = continuations[nxt].get("continuedAt")
        out[key] = html
    return out


def _restore_html(zf: zipfile.ZipFile, blocks: list[_Block]) -> None:
    bare = [b for b in blocks if "<" not in b.html and re.search(r"\d,\d{3}", b.html)]
    if not bare:
        return
    found = _ixbrl_blocks(zf, {(b.element, b.context) for b in bare})
    for b in bare:
        b.html = found.get((b.element, b.context), b.html)


def geo_section(items: list) -> list | None:
    start = next((i for i, it in enumerate(items) if isinstance(it, str) and len(it) <= 60 and _GEO_HEADING.search(it)), None)
    if start is None:
        return None
    head = _norm(items[start]).strip()
    style = next((r for r in _HEADING_STYLES if r.search(head)), None if _NOTE_NUMBER.match(head) else _HEADING_STYLES[0])
    out = [items[start]]
    expected = 1
    for it in items[start + 1:]:
        if isinstance(it, str) and len(it) <= 40:
            s = _norm(it).strip()
            if (style and style.search(s)) or _ALWAYS_STOP.search(it):
                break
            number = _NOTE_NUMBER.match(s) if style in (None, _HEADING_STYLES[0]) and not s.endswith("。") else None
            if number:
                if int(number.group(1)) not in (1, expected):
                    break
                expected = int(number.group(1)) + 1
        out.append(it)
    return out


def _notes_fallback(inst: _Instance) -> _Block | None:
    if inst.blocks or not inst.notes:
        return None
    for note in sorted(inst.notes, key=lambda b: "Segment" not in b.element):
        section = geo_section(flatten(note.html))
        if section:
            return _Block(NOTES_HEADING, note.context, note.start, note.end, note.consolidated, "", section)
    return None


def _date(raw: str | None) -> date | None:
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _sales_candidates(facts: dict[str, int], consolidated_only: bool = False) -> list[tuple[str, int]]:
    ordered = [(name, facts[name]) for name in SALES_PRIORITY if name in facts]
    others = [(k, v) for k, v in facts.items() if k not in SALES_PRIORITY and k != BS_PPE]
    if consolidated_only:
        return ordered or sorted(others, key=lambda kv: -kv[1])[:1]
    return ordered + others


def _gate(kind: str, read: _Read, block: _Block, inst: _Instance, strict: bool = False) -> tuple[str, str | None, int | None, int | None]:
    unit = read.unit_yen or 1
    parts = [r for r in read.rows if r.in_sum]
    totals = [r for r in read.rows if r.is_total]
    part_sum = sum(r.value for r in parts)
    total = totals[-1].value if totals else None
    tol_parts = unit * max(1, len(parts))
    if total is not None and abs(part_sum - total) > tol_parts:
        return MISMATCH, f"region_sum={part_sum} total={total} gap={part_sum - total}", None, None
    reference = total if total is not None else part_sum
    if kind == REVENUE:
        tol = unit * read.tables if total is not None else tol_parts
        candidates = _sales_candidates(inst.facts.get(block.context, {}), strict)
        if not candidates:
            return MISMATCH, f"total={reference} no_sales_fact", None, None
        match = next(((n, v) for n, v in candidates if abs(reference - v) <= tol), None)
        if match is None:
            name, sales = candidates[0]
            return MISMATCH, f"total={reference} sales={sales} gap={reference - sales} tag={name}", None, sales
        return PARSED, None, reference, match[1]
    if "Japan" in (inst.accounting_standard or ""):
        bs = inst.facts.get(block.context.replace("Duration", "Instant"), {}).get(BS_PPE)
        if bs is not None and abs(reference - bs) > tol_parts:
            return MISMATCH, f"total={reference} bs_ppe={bs} gap={reference - bs}", None, None
    return PARSED, None, reference, None


def _anchored(kind: str, read: _Read, block: _Block, inst: _Instance) -> bool:
    if kind == REVENUE:
        return True
    if "Japan" in (inst.accounting_standard or "") and BS_PPE in inst.facts.get(block.context.replace("Duration", "Instant"), {}):
        return True
    regions = [r for r in read.rows if not r.is_total]
    return (not read.unit_guessed and any(r.is_total for r in read.rows)
            and all(_REGION_WORD.search(_norm(region_label(r.label))) for r in regions))


def _gated(kind: str, block: _Block, read: _Read, inst: _Instance, meta: dict, strict: bool = False) -> GeoTable:
    status, reason, total, sales = _gate(kind, read, block, inst, strict)
    regions: tuple[GeoRegion, ...] = ()
    if status == PARSED:
        regions = tuple(
            GeoRegion(order, region_label(r.label), r.label, r.is_domestic, r.is_total, r.in_sum, r.value)
            for order, r in enumerate(read.rows)
        )
    return GeoTable(kind, status, reason, unit_yen=read.unit_yen, total_yen=total, sales_yen=sales, regions=regions, **meta)


def _finish(kind: str, block: _Block, read: _Read, inst: _Instance) -> GeoTable:
    meta = {"period_start": _date(block.start), "period_end": _date(block.end), "is_consolidated": block.consolidated}
    table = _gated(kind, block, read, inst, meta) if read.status == PARSED else GeoTable(kind, read.status, read.reason, **meta)
    if table.status not in (FAILED, MISMATCH, NO_TABLE):
        return table
    options = [o for nested_first in (False, True) for o in _parse_block(block, True, nested_first)[kind].options]
    for option in options:
        if _anchored(kind, option, block, inst) and (got := _gated(kind, block, option, inst, meta, strict=True)).status == PARSED:
            return got
    return table


def _choose(candidates: list[tuple[_Block, _Read]]) -> tuple[_Block, _Read]:
    return min(candidates, key=lambda c: (not c[0].consolidated, _STATUS_RANK[c[1].status]))


def _read_zip(zf: zipfile.ZipFile) -> GeoReading:
    names = sorted(n for n in zf.namelist() if n.startswith("XBRL/PublicDoc/") and n.endswith(".xbrl"))
    if not names:
        return GeoReading(None, tuple(GeoTable(k, NO_TABLE, "no_instance") for k in METRICS))
    inst = _read_instance(zf, names[0])
    _restore_html(zf, inst.blocks)
    blocks = list(inst.blocks)
    fallback = _notes_fallback(inst)
    if fallback:
        blocks.append(fallback)
    reads: dict[str, list[tuple[_Block, _Read]]] = {}
    for block in blocks:
        for kind, read in _parse_block(block).items():
            reads.setdefault(kind, []).append((block, read))
    tables = []
    for kind in METRICS:
        if kind not in reads:
            tables.append(GeoTable(kind, NO_TABLE, "no_geo_element"))
            continue
        block, read = _choose(reads[kind])
        tables.append(_finish(kind, block, read, inst))
    return GeoReading(inst.accounting_standard, tuple(tables))


def read_geo(content: bytes) -> GeoReading:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            return _read_zip(zf)
    except Exception as exc:
        reason = f"error:{type(exc).__name__}:{exc}"[:500]
        return GeoReading(None, tuple(GeoTable(k, FAILED, reason) for k in METRICS))
