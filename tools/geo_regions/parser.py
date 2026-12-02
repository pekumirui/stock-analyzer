from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

GEO_ELEMENTS = {
    "RevenuesFromExternalCustomersInformationForEachRegionTextBlock": "revenue",
    "RevenuesFromExternalCustomersInformationForEachRegionNATextBlock": "revenue",
    "DescriptionOfFactAndReasonWhyRevenuesFromExternalCustomersForEachRegionAreNotPresented": "revenue",
    "PropertyPlantAndEquipmentInformationForEachRegionTextBlock": "ppe",
    "PropertyPlantAndEquipmentInformationForEachRegionNATextBlock": "ppe",
    "DescriptionOfFactAndReasonWhyPropertyPlantAndEquipmentForEachRegionAreNotPresented": "ppe",
    "InformationAboutGeographicalAreasIFRSTextBlock": None,
    "NotesIFRSTextBlock/geo_heading": None,
}
NOTES_ELEMENT = re.compile(r"^Notes(?:SegmentInformation\w*|ToConsolidatedFinancialStatements)IFRSTextBlock$")
_GEO_HEADING = re.compile(r"地域(?:ごと|別)?(?:に関する|の)?情報")
_HEADING_STYLES = (
    re.compile(r"^[(（]\s*[0-9]+\s*[)）]"),
    re.compile(r"^[0-9]+\s*[.．]"),
    re.compile(r"^[①-⑳]"),
    re.compile(r"^[(（]\s*[a-zA-Z]\s*[)）]"),
)
_ALWAYS_STOP = re.compile(r"主要な顧客|^【")

COPY = "\x00"
UNIT_YEN = {"円": 1, "千円": 1_000, "百万円": 1_000_000, "億円": 100_000_000, "十億円": 1_000_000_000}

_BLOCK_TAGS = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "table", "tr"}
_FOOTNOTE = re.compile(r"[※＊*]\s*\d*|\(注\s*\d*\)|注\s*\d+|\*+|†")
_SPACE = re.compile(r"\s+")
_NUMBER = re.compile(r"^(?P<neg>[△▲-]?)(?P<open>\(?)(?P<body>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?(?P<close>\)?)$")
_DASH = re.compile(r"^[-‐‑–—―ー]+$")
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
_TOTAL = re.compile(r"^(?:合計|総計|計|連結|連結計|連結合計|連結財務諸表計上額|連結損益計算書計上額|合計額|全社計|総合計|(?:連結)?(?:外部顧客(?:へ|から)の)?(?:売上収益|売上高|営業収益|経常収益|収益)(?:合計|計)?)$")
_ADJUST = re.compile(r"調整|消去|全社")
_OVERSEAS_SUBTOTAL = re.compile(r"^海外.*(?:計|売上|収益)")
_SUBTOTAL = re.compile(r".+(?:計|小計|合計)$")
_BREAKDOWN = re.compile(r"^[(（]?(?:うち|内)|のうち")
_PAIR = re.compile(r"^(?P<a>[△▲-]?[\d,]+)\s*[(（](?P<b>[\d,]+)[)）]$")
_PAIR_LABEL = re.compile(r"^(?P<main>.+?)[(（](?P<sub>(?:うち|内).+?)[)）]$")
_SECTION_HEADING = re.compile(r"自.*至|^\S{0,12}[(（]\d{4}年")
_OMIT = re.compile(r"省略|該当事項はありません|記載していません|記載しておりません|ないため|ありません")
_DOMESTIC_OMIT = re.compile(r"90|９０|本邦|国内|単一|海外|日本|在外")


@dataclass
class Table:
    grid: list[list[str]]


@dataclass
class Block:
    element: str
    context: str
    start: str | None
    end: str | None
    consolidated: bool
    html: str
    items: list | None = None


@dataclass
class Filing:
    doc_id: str
    edinet_code: str | None = None
    accounting_standard: str | None = None
    document_type: str | None = None
    blocks: list[Block] = field(default_factory=list)
    notes: list[Block] = field(default_factory=list)
    facts: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass
class BlockResult:
    doc_id: str
    element: str
    context: str
    status: str
    rows: list[dict]
    notes: list[str] = field(default_factory=list)


class _Flatten(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[str | Table] = []
        self.text: list[str] = []
        self.tables: list[list[list[tuple[str, int, int]]]] = []
        self.cell: list[str] | None = None
        self.span = (1, 1)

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


def flatten(html: str) -> list[str | Table]:
    parser = _Flatten()
    parser.feed(html)
    parser.close()
    return parser.items


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def clean_label(text: str) -> str:
    text = _SPACE.sub("", text.replace(COPY, "").replace("\u3000", ""))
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
    return "ppe" if ppe else "revenue"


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


@dataclass
class Series:
    label: str
    cells: list[tuple[str, int | float]]
    kind: str | None = None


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


def table_series(grid: list[list[str]]) -> tuple[list[Series], str | None, str]:
    grid = _join_split_parens(grid)
    unit = next((u for row in grid for cell in row if (u := find_unit(cell))), None)
    pairs = {(i, j): m for i, row in enumerate(grid) for j, cell in enumerate(row) if (m := _PAIR.match(_SPACE.sub("", _norm(cell))))}
    nums = [
        [parse_number(pairs[(i, j)].group("a")) if (i, j) in pairs else parse_number(cell) if find_unit(cell) is None else None for j, cell in enumerate(row)]
        for i, row in enumerate(grid)
    ]
    data_rows = [i for i, row in enumerate(nums) if any(v is not None for v in row) and not any(_is_pct(c) for c in grid[i])]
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


def _row_role(label: str) -> tuple[bool, bool | None, bool]:
    s = _norm(label)
    leaf = s.rsplit("/", 1)[-1]
    if _TOTAL.match(leaf) or _TOTAL.match(s):
        return True, None, False
    if _BREAKDOWN.search(leaf):
        return False, bool(_DOMESTIC.search(leaf)) and not _NOT_DOMESTIC.search(leaf), False
    if _ADJUST.search(leaf):
        return False, None, True
    subtotal = bool(_SUBTOTAL.match(leaf)) or bool(_OVERSEAS_SUBTOTAL.match(leaf))
    domestic = bool(_DOMESTIC.search(leaf)) and not _NOT_DOMESTIC.search(leaf)
    return False, domestic, not subtotal


def _sum_matches(rows: list[dict], unit: int) -> bool:
    totals = [r for r in rows if r["is_total"]]
    parts = [r for r in rows if r["in_sum"]]
    return bool(totals) and abs(sum(r["value_yen"] for r in parts) - totals[-1]["value_yen"]) <= unit * max(1, len(parts))


def _resolve_subtotals(rows: list[dict], unit: int) -> None:
    if not any(r["is_total"] for r in rows) or _sum_matches(rows, unit):
        return
    labelled = [r for r in rows if not r["in_sum"] and not r["is_total"] and not _BREAKDOWN.search(_norm(r["region_label"]).rsplit("/", 1)[-1])]
    for r in labelled:
        r["in_sum"] = True
    if labelled and _sum_matches(rows, unit):
        return
    for r in labelled:
        r["in_sum"] = False
    parts = [r for r in rows if r["in_sum"]]
    for idx, r in enumerate(parts):
        for run in (parts[idx + 1:], parts[:idx][::-1]):
            acc = 0
            for k, other in enumerate(run):
                acc += other["value_yen"]
                if k >= 1 and abs(acc - r["value_yen"]) <= unit * (k + 1):
                    r["in_sum"] = False
                    if _sum_matches(rows, unit):
                        return
                    r["in_sum"] = True
                    break


def _domestic_preference(chosen: list[tuple[Series, str | None]]) -> list[tuple[Series, str | None]]:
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


def _omitted_status(text: str) -> str | None:
    s = _norm(text)
    if _OMIT.search(s):
        return "omitted_domestic_90" if _DOMESTIC_OMIT.search(s) else "no_table"
    return None


def parse_block(filing: Filing, block: Block) -> BlockResult:
    base = BlockResult(filing.doc_id, block.element, block.context, "no_table", [])
    default_kind = GEO_ELEMENTS[block.element]
    if not block.element.endswith("TextBlock") and block.items is None:
        base.status = _omitted_status(block.html) or "no_table"
        base.notes.append(omission_sentence(block.html))
        return base
    if block.items is None and "<" not in block.html and re.search(r"\d,\d{3}", block.html):
        base.status = "failed:no_html"
        return base
    items = block.items if block.items is not None else flatten(block.html)
    section: str | None = None
    unit: str | None = None
    heading_kind = default_kind
    picked: dict[str, list[tuple[Series, str | None]]] = {}
    seen_numbers = False
    texts: list[str] = []
    for item in items:
        if isinstance(item, str):
            texts.append(item)
            unit = find_unit(item) or unit
            if len(item) <= 40 or _SECTION_HEADING.search(_norm(item)[:60]):
                section = _period(item) or section
            if len(item) <= 80:
                heading_kind = _kind(item) or heading_kind
            continue
        series, table_unit, shape = table_series(item.grid)
        if shape.startswith("mixed"):
            seen_numbers = True
            if section != "prior":
                base.notes.append(shape)
            continue
        if shape == "no_numbers":
            cells = [c for row in item.grid for c in row]
            for cell in cells:
                texts.append(cell)
                unit = find_unit(cell) or unit
                if len(cell) <= 40 or _SECTION_HEADING.search(_norm(cell)[:60]):
                    section = _period(cell) or section
                if len(cell) <= 80:
                    heading_kind = _kind(cell) or heading_kind
            continue
        seen_numbers = True
        if section == "prior":
            continue
        for s in _pick_current(series):
            kind = s.kind or heading_kind or default_kind
            if default_kind and kind != default_kind:
                continue
            if kind is None:
                base.notes.append(f"kind_unknown:{s.label}")
                continue
            picked.setdefault(kind, []).append((s, table_unit or unit))
        base.notes.append(shape)
    if not seen_numbers:
        base.status = _omitted_status(" ".join(texts)) or "no_table"
        base.notes.append(omission_sentence(" ".join(texts)) or " ".join(texts)[:80])
        return base
    mixed = [n for n in base.notes if n.startswith("mixed")]
    if mixed:
        base.status = "failed:" + mixed[0]
        return base
    if not picked:
        base.status = "failed:no_current_series"
        return base
    problems = []
    for kind, chosen in picked.items():
        chosen = _domestic_preference(chosen)
        if len(chosen) > 1:
            problems.append(f"{kind}_series={len(chosen)}")
            continue
        s, unit_text = chosen[0]
        mult = UNIT_YEN.get(unit_text or "")
        if mult is None:
            problems.append(f"unit={unit_text}")
            continue
        kind_rows = []
        for order, (label, value) in enumerate(s.cells):
            if not label and order == len(s.cells) - 1 and order >= 2:
                is_total, domestic, in_sum = True, None, False
            elif not label:
                problems.append("empty_label")
                break
            else:
                is_total, domestic, in_sum = _row_role(label)
            if not in_sum and not is_total:
                value = abs(value)
            kind_rows.append({
                "doc_id": filing.doc_id,
                "edinet_code": filing.edinet_code,
                "period_start": block.start,
                "period_end": block.end,
                "consolidated": block.consolidated,
                "table": kind,
                "region_label": label,
                "is_domestic": domestic,
                "is_total": is_total,
                "in_sum": in_sum,
                "value_yen": round(value * mult),
                "unit_yen": mult,
                "order": order,
            })
        labels = {r["region_label"] for r in kind_rows}
        for r in kind_rows:
            if "/" in r["region_label"] and r["region_label"].rsplit("/", 1)[0] in labels:
                r["in_sum"] = False
        _resolve_subtotals(kind_rows, mult)
        base.rows.extend(kind_rows)
    if problems:
        base.status = "failed:" + ",".join(problems)
        base.rows = []
    else:
        base.status = "parsed"
    return base


_SALES = re.compile(r"Sales|Revenue|OrdinaryIncome(?:BNK|INS)")
_NOT_SALES = re.compile(r"Cost|Ratio|Per|Segment|Change|Increase|Decrease|Percent|Growth|Deferred|Unearned|Receivable|Advance|TextBlock|Reportable")


def _inner_html(el: ET.Element) -> str:
    if len(el) == 0:
        return el.text or ""
    inner = (el.text or "") + "".join(ET.tostring(child, encoding="unicode") for child in el)
    return re.sub(r"<(/?)ns\d+:", r"<\1", inner)


def read_filing(path: Path) -> Filing:
    filing = Filing(doc_id=path.stem.split("_")[0])
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.startswith("XBRL/PublicDoc/") and n.endswith(".xbrl")]
        if not names:
            return filing
        contexts: dict[str, tuple[str | None, str | None, bool]] = {}
        with zf.open(names[0]) as fh:
            for _, el in ET.iterparse(fh):
                tag = el.tag if isinstance(el.tag, str) else ""
                local = tag.rsplit("}", 1)[-1]
                if local == "context":
                    start = el.findtext("{*}period/{*}startDate")
                    end = el.findtext("{*}period/{*}endDate") or el.findtext("{*}period/{*}instant")
                    members = [m.text or "" for m in el.iter() if m.tag.endswith("explicitMember")]
                    contexts[el.get("id", "")] = (start, end, not any("NonConsolidated" in m for m in members), len(members))
                    el.clear()
                    continue
                ctx = el.get("contextRef")
                if ctx is None:
                    continue
                if tag.startswith("{http://disclosure.edinet-fsa.go.jp/taxonomy/jpdei"):
                    if local == "EDINETCodeDEI":
                        filing.edinet_code = el.text
                    elif local == "AccountingStandardsDEI":
                        filing.accounting_standard = el.text
                    elif local == "DocumentTypeDEI":
                        filing.document_type = el.text
                elif local in GEO_ELEMENTS and not ctx.startswith("Prior"):
                    start, end, consolidated, _ = contexts.get(ctx, (None, None, True, 0))
                    filing.blocks.append(Block(local, ctx, start, end, consolidated, _inner_html(el)))
                elif NOTES_ELEMENT.match(local) and not ctx.startswith("Prior"):
                    start, end, consolidated, _ = contexts.get(ctx, (None, None, True, 0))
                    filing.notes.append(Block(local, ctx, start, end, consolidated, _inner_html(el)))
                elif el.get("decimals") is not None and (
                    (_SALES.search(local) and not _NOT_SALES.search(local)) or local == "PropertyPlantAndEquipment"
                ):
                    if not ctx.startswith("Prior") and contexts.get(ctx, (0, 0, 0, 0))[3] <= 1:
                        try:
                            filing.facts.setdefault(ctx, {})[local] = int(float(el.text or ""))
                        except ValueError:
                            pass
                el.clear()
    return filing


def geo_section(items: list) -> list | None:
    start = next((i for i, it in enumerate(items) if isinstance(it, str) and len(it) <= 60 and _GEO_HEADING.search(it)), None)
    if start is None:
        return None
    head = _norm(items[start]).strip()
    style = next((r for r in _HEADING_STYLES if r.search(head)), _HEADING_STYLES[0])
    out = [items[start]]
    for it in items[start + 1:]:
        if isinstance(it, str) and len(it) <= 40 and (style.search(_norm(it).strip()) or _ALWAYS_STOP.search(it)):
            break
        out.append(it)
    return out


def notes_fallback(filing: Filing) -> Block | None:
    if any(b.element in GEO_ELEMENTS for b in filing.blocks) or not filing.notes:
        return None
    ordered = sorted(filing.notes, key=lambda b: "Segment" not in b.element)
    for note in ordered:
        section = geo_section(flatten(note.html))
        if section:
            return Block("NotesIFRSTextBlock/geo_heading", note.context, note.start, note.end, note.consolidated, "", section)
    return None


def parse_filing(path: Path) -> tuple[Filing, list[BlockResult]]:
    filing = read_filing(path)
    blocks = list(filing.blocks)
    fallback = notes_fallback(filing)
    if fallback:
        blocks.append(fallback)
    return filing, [parse_block(filing, block) for block in blocks]
