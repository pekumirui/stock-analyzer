from __future__ import annotations

import io
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date

from app.xbrl.geo_regions import (
    _NOT_SALES,
    _SALES,
    _SECTION_HEADING,
    COPY,
    SALES_PRIORITY,
    UNIT_YEN,
    Table,
    _context_meta,
    _inner_html,
    _ixbrl_blocks,
    _period,
    _unit_only,
    _year_key,
    find_unit,
    flatten,
    parse_number,
)

PARSED, NONE, NO_TABLE, FAILED, MISMATCH = "parsed", "none", "no_table", "failed", "mismatch"
SHARE_LOW, SHARE_HIGH = 0.095, 1.0

_ELEMENT = re.compile(r"^(?:InformationForEachOfMainCustomers|InformationAboutMajorCustomers)\w*TextBlock$")
_NOTES = re.compile(
    r"^Notes(?:SegmentInformation\w*|ToConsolidatedFinancialStatements)IFRSTextBlock$|^NotesSegmentInformationEtc\w*TextBlock$"
)
_MDA = re.compile(
    r"^(?:ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlows|"
    r"ProductionOrdersReceivedAndSales|OverviewOfBusinessResults)TextBlock$"
)
_HEADING = re.compile(r"主要な?顧客(?:ごと|に関する|の)(?:の)?情報")
_MDA_HEADING = re.compile(r"主な相手先別の販売実績")
_MDA_END = re.compile(r"^[(（]?[0-9０-９①-⑳]+[)）.．]|^[0-9０-９]{1,2}[\s　]+\S|^【")
_SECTION_END = re.compile(
    r"^[(（]?[0-9０-９]+[)）.．]|^[0-9０-９]{1,2}[\s　]+\S|^【|報告セグメントごと|のれん|減損|関連当事者"
)
_NEXT_NOTE = re.compile(r"^[^。、]{2,30}(?:に関する|の)情報$")
_NAME_COL = re.compile(r"名称|氏名|相手先|顧客|取引先|販売先")
_MONEY_COL = re.compile(r"売上|収益|金額|収入|工事高")
_SEG_COL = re.compile(r"セグメント|品目|製品|事業|部門")
_PCT_COL = re.compile(r"割合|比率|構成比|%|％")
_CURRENT = re.compile(r"当(?:連結)?(?:会計|事業)?(?:年度|期)")
_PRIOR = re.compile(r"前(?:連結)?(?:会計|事業)?(?:年度|期)")
_NAME_IN_TEXT = re.compile(r"主要な顧客は(.{2,40}?)(?:であり|です)")
_TOTAL = re.compile(r"^(?:合計|計|総計|小計|その他|その他計)$")
_CELL_UNIT = re.compile(r"^(?P<num>[△▲-]?[\d,]+)(?P<unit>(?:千|百万|億)?円)$")
_PCT_TAIL = re.compile(r"[(（][^()（）]*[%％][)）]$")
_FOOTNOTE_TAIL = re.compile(r"\s*(?:※\s*\d*|[(（]注\s*\d*[)）])$")
_YEN = re.compile(r"(?:十億|千万|百万|千|億)?円")
_SPACE = re.compile(r"\s+")
_NONE_TEXT = re.compile(
    r"該当(?:事項)?(?:は|が)?(?:ありません|ございません|ない|なし)|ありません|ございません|おりません|"
    r"(?:は|が)ない|ないため|いない|存在しな|省略|控え"
)
_NOT_NONE = re.compile(
    r"同様の情報を開示|単一セグメントであるため|秘密保持|守秘義務|公表(?:は|を)?控え"
)
_STATUS_RANK = {PARSED: 0, MISMATCH: 1, FAILED: 2, NONE: 3, NO_TABLE: 4}


@dataclass(frozen=True)
class MajorCustomer:
    seq: int
    name: str
    segment: str | None
    value_yen: int


@dataclass(frozen=True)
class CustomerReading:
    status: str
    reason: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    is_consolidated: bool | None = None
    unit_yen: int | None = None
    unit_guessed: bool = False
    sales_yen: int | None = None
    rows: tuple[MajorCustomer, ...] = ()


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
    blocks: list[_Block] = field(default_factory=list)
    notes: list[_Block] = field(default_factory=list)
    mda: list[_Block] = field(default_factory=list)
    contexts: dict[str, tuple[str | None, str | None, bool, int]] = field(default_factory=dict)
    facts: dict[str, dict[str, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class _Columns:
    width: int
    name: int
    amounts: tuple[int, ...]
    segment: int | None
    unit: str | None


@dataclass
class _Rows:
    rows: list[tuple[str, int, str | None, str | None]] = field(default_factory=list)
    dashes: int = 0
    numbers: int = 0
    text: list[str] = field(default_factory=list)
    unit: str | None = None
    tables: int = 0


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _plain(cell: str) -> str:
    return _SPACE.sub(" ", cell.replace(COPY, "")).strip()


def _name(cell: str) -> str:
    return _FOOTNOTE_TAIL.sub("", _plain(cell)).strip()


def _yen(unit: str | None) -> str | None:
    if unit is None:
        return None
    m = _YEN.search(unit)
    return m.group(0) if m and m.group(0) in UNIT_YEN else None


def _amount(cell: str) -> tuple[int | float | None, str | None]:
    if not cell or cell.startswith(COPY):
        return None, None
    s = _SPACE.sub("", _norm(cell))
    unit = None
    if m := _CELL_UNIT.match(s):
        s, unit = m.group("num"), m.group("unit")
    return parse_number(_PCT_TAIL.sub("", s)), unit


def _labels(grid: list[list[str]], header: int) -> list[str]:
    width = len(grid[0])
    out = []
    for j in range(width):
        parts: list[str] = []
        for row in grid[:header]:
            text = _SPACE.sub("", _plain(row[j]))
            if text and text not in parts:
                parts.append(text)
        out.append("/".join(parts))
    return out


def _is_amount(label: str) -> bool:
    s = _norm(label)
    return bool(_MONEY_COL.search(s) or ("販売" in s and not _SEG_COL.search(s)) or _CURRENT.search(s) or _PRIOR.search(s))


def _pick_current(labels: list[str], amounts: list[int]) -> list[int]:
    current = [j for j in amounts if _CURRENT.search(_norm(labels[j]))]
    if current:
        return current
    prior = [j for j in amounts if _PRIOR.search(_norm(labels[j]))]
    if prior:
        return [j for j in amounts if j not in prior]
    years = {j: _year_key(labels[j]) for j in amounts}
    known = [y for y in years.values() if y]
    if len(set(known)) >= 2:
        return [j for j in amounts if years[j] in (None, max(known))]
    return amounts


def _numeric(cell: str) -> bool:
    return _amount(cell)[0] is not None or all(_amount(part)[0] is not None for part in _plain(cell).split(" "))


def _columns(grid: list[list[str]]) -> tuple[_Columns | None, int]:
    first = next((i for i, row in enumerate(grid) if any(c and _numeric(c) for c in row)), len(grid))
    if first == 0 or first > 3:
        return None, 0
    return _header(grid, first), first


def _header(grid: list[list[str]], first: int) -> _Columns | None:
    labels = _labels(grid, first)
    name = next((j for j, lab in enumerate(labels) if _NAME_COL.search(lab) and not _MONEY_COL.search(lab)), None)
    if name is None and not labels[0] and any(_CURRENT.search(_norm(lab)) for lab in labels):
        name = 0
    if name is None:
        return None
    amounts = [j for j, lab in enumerate(labels) if j != name and lab and _is_amount(lab)]
    amounts = _pick_current(labels, amounts)
    plain = [j for j in amounts if not _PCT_COL.search(_norm(labels[j]))]
    amounts = plain or amounts
    if not amounts:
        return None
    segment = next((j for j, lab in enumerate(labels)
                    if j != name and j not in amounts and _SEG_COL.search(lab) and not _is_amount(lab)), None)
    unit = next((u for j in amounts if (u := find_unit(labels[j]))), None)
    return _Columns(len(labels), name, tuple(amounts), segment, unit)


def _row_value(row: list[str], cols: _Columns) -> tuple[int | float | None, str | None]:
    value, unit = None, None
    for j in cols.amounts:
        got, cell_unit = _amount(row[j])
        unit = unit or cell_unit or (find_unit(row[j]) if row[j] and not row[j].startswith(COPY) else None)
        if value is None and got is not None:
            value = got
    return value, unit


def _unstack(row: list[str], cols: _Columns) -> list[list[str]]:
    names = _plain(row[cols.name]).split(" ")
    cells = {j: _plain(row[j]).split(" ") for j in (*cols.amounts, *([cols.segment] if cols.segment is not None else []))}
    if len(names) < 2 or any(len(parts) != len(names) for parts in cells.values()):
        return [row]
    if any(_amount(part)[0] is None for j in cols.amounts for part in cells[j]):
        return [row]
    return [[cells[j][k] if j in cells else (names[k] if j == cols.name else c) for j, c in enumerate(row)]
            for k in range(len(names))]


def _read_rows(grid: list[list[str]], cols: _Columns, unit: str | None, out: _Rows) -> None:
    for row in (r for raw in grid for r in _unstack(raw, cols)):
        name_cell = row[cols.name]
        if not name_cell or name_cell.startswith(COPY):
            continue
        name = _name(name_cell)
        value, cell_unit = _row_value(row, cols)
        if value is None:
            continue
        if not name or _TOTAL.match(_norm(name)):
            continue
        if value <= 0:
            out.dashes += value == 0
            continue
        out.numbers += 1
        segment = _plain(row[cols.segment]) if cols.segment is not None else ""
        out.rows.append((name, value, segment or None, cell_unit or unit))


def _named_in_text(grid: list[list[str]], texts: list[str], unit: str | None, out: _Rows) -> bool:
    if len(grid) != 2 or len(grid[1]) != len(grid[0]):
        return False
    labels = [_norm(c) for c in grid[0]]
    current = [j for j, lab in enumerate(labels) if _CURRENT.search(lab)]
    if len(current) != 1 or not all(_CURRENT.search(lab) or _PRIOR.search(lab) for lab in labels):
        return False
    names = {m.group(1) for t in texts if (m := _NAME_IN_TEXT.search(_plain(t)))}
    value, cell_unit = _amount(grid[1][current[0]])
    if len(names) != 1 or not value or value <= 0:
        return False
    out.rows.append((names.pop(), value, None, cell_unit or unit))
    return True


def _headless(grid: list[list[str]], unit: str | None, out: _Rows) -> None:
    for row in grid:
        cells = [c for c in row if c and not c.startswith(COPY)]
        numbers = [(v, u) for c in cells for v, u in [_amount(c)] if v is not None]
        texts = [c for c in cells if _amount(c)[0] is None and not find_unit(c)]
        if len(cells) == 2 and len(numbers) == 1 and len(texts) == 1 and numbers[0][0] > 0:
            name = _name(texts[0])
            if name and not _TOTAL.match(_norm(name)):
                out.rows.append((name, numbers[0][0], None, numbers[0][1] or unit))


def _captions(grid: list[list[str]]) -> tuple[list[str | None], list[list[str]]]:
    units: list[str | None] = []
    out = []
    for row in grid:
        if any(_amount(c)[0] is not None for c in row):
            out.append(row)
            continue
        unit_cells = [c for c in row if c and not c.startswith(COPY) and _unit_only([c])]
        units += [find_unit(c) for c in unit_cells]
        rest = [c for c in row if c and not c.startswith(COPY) and c not in unit_cells]
        if rest and not all(len(c) <= 60 and _HEADING.search(c) for c in rest):
            out.append(row)
    return units, out


def _heading(item: str | Table) -> bool:
    if isinstance(item, str):
        return len(item) <= 60 and bool(_HEADING.search(item))
    return bool(item.grid) and any(len(c) <= 60 and _HEADING.search(c) for c in item.grid[0])


def _read_items(items: list) -> _Rows:
    out = _Rows()
    text_unit: str | None = None
    section: str | None = None
    last: _Columns | None = None
    head_only = False
    for item in items:
        if isinstance(item, str):
            if len(item) <= 40 or _SECTION_HEADING.search(_norm(item)[:60]):
                section = _period(item) or section
            if section != "prior":
                out.text.append(item)
                text_unit = find_unit(item) or text_unit
            continue
        if section == "prior":
            continue
        grid = [row for row in item.grid if row]
        units, grid = _captions(grid)
        unit = next((u for u in units if u), None) or text_unit
        if not grid:
            text_unit = unit
            continue
        out.tables += 1
        out.text += [_plain(c) for row in grid for c in row if c and not c.startswith(COPY)]
        cols, header = _columns(grid)
        if cols is not None:
            last, head_only = cols, header == len(grid)
            _read_rows(grid[header:], cols, cols.unit or unit, out)
        elif last is not None and (out.rows or head_only) and len(grid[0]) == last.width:
            _read_rows(grid, last, last.unit or unit, out)
        elif not out.rows and not _named_in_text(grid, out.text, unit, out):
            _headless(grid, unit, out)
            out.numbers += sum(1 for row in grid for c in row if (_amount(c)[0] or 0) != 0)
    out.unit = text_unit
    return out


def _sentences(texts: list[str]) -> list[str]:
    merged: list[str] = []
    for raw in texts:
        text = _SPACE.sub("", _norm(raw))
        if not text or _heading(raw) or _unit_only([raw]):
            continue
        if merged and not merged[-1].endswith("。") and len(merged[-1]) > 20 and not _SECTION_HEADING.search(merged[-1][:60]):
            merged[-1] += text
        else:
            merged.append(text)
    return [part for text in merged for part in text.split("。") if part]


def _sentence(texts: list[str]) -> str | None:
    for part in _sentences(texts):
        if not _NONE_TEXT.search(part):
            continue
        if _PRIOR.search(part) and not _CURRENT.search(part):
            continue
        if _NOT_NONE.search(part):
            continue
        return (part + "。")[-120:]
    return None


def _sales(inst: _Instance, block: _Block) -> int | None:
    pools: dict[bool, dict[str, int]] = {True: {}, False: {}}
    for ctx, facts in inst.facts.items():
        start, end, consolidated, members = inst.contexts.get(ctx, (None, None, True, 0))
        if start is None or (block.end and end != block.end):
            continue
        if members == 0 or (members == 1 and not consolidated):
            for name, value in facts.items():
                pools[consolidated].setdefault(name, value)
    for pool in (pools[block.consolidated], pools[not block.consolidated]):
        named = [pool[n] for n in SALES_PRIORITY if pool.get(n)]
        if named:
            return named[0]
        others = [v for v in pool.values() if v > 0]
        if others:
            return max(others)
    return None


def _guess(values: list[int | float], sales: int | None) -> list[tuple[str, int]]:
    if not sales:
        return []
    return [(u, m) for u, m in UNIT_YEN.items() if all(SHARE_LOW <= v * m / sales <= SHARE_HIGH for v in values)]


def _date(raw: str | None) -> date | None:
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _reading(block: _Block, inst: _Instance) -> CustomerReading:
    meta = {"period_start": _date(block.start), "period_end": _date(block.end), "is_consolidated": block.consolidated}
    got = _read_items(block.items if block.items is not None else _until_next_note(flatten(block.html)))
    text = " ".join(got.text)
    if not got.rows:
        if got.numbers:
            return CustomerReading(FAILED, "table_unread", **meta)
        sentence = _sentence(got.text)
        if sentence or got.dashes:
            return CustomerReading(NONE, sentence or "dash_only", **meta)
        if got.tables:
            return CustomerReading(FAILED, "table_unread", **meta)
        return CustomerReading(FAILED, "text_only:" + _SPACE.sub("", text)[:80] if text else "empty", **meta)
    units = {u for _, _, _, u in got.rows if u}
    if len(units) > 1:
        return CustomerReading(FAILED, "units=" + ",".join(sorted(units)), **meta)
    raw_unit = next(iter(units), None) or got.unit
    sales = _sales(inst, block)
    values = [v for _, v, _, _ in got.rows]
    guessed = raw_unit is None
    if guessed:
        fits = _guess(values, sales)
        if len(fits) != 1:
            return CustomerReading(FAILED, f"unit_unknown fits={len(fits)} sales={sales}", sales_yen=sales, **meta)
        mult = fits[0][1]
    else:
        unit = _yen(raw_unit)
        if unit is None:
            return CustomerReading(FAILED, f"unit={raw_unit}", sales_yen=sales, **meta)
        mult = UNIT_YEN[unit]
    rows = tuple(MajorCustomer(seq, name, segment, round(value * mult))
                 for seq, (name, value, segment, _) in enumerate(got.rows))
    over = [r for r in rows if sales and r.value_yen > sales + mult]
    if over:
        return CustomerReading(MISMATCH, f"{over[0].name}={over[0].value_yen} sales={sales}", unit_yen=mult,
                               unit_guessed=guessed, sales_yen=sales, **meta)
    return CustomerReading(PARSED, unit_yen=mult, unit_guessed=guessed, sales_yen=sales, rows=rows, **meta)


def _next_note(item: str | Table) -> bool:
    return isinstance(item, str) and not _heading(item) and bool(_NEXT_NOTE.match(_norm(item).strip()))


def _until_next_note(items: list) -> list:
    start = next((i for i, it in enumerate(items) if _heading(it)), 0)
    end = next((i for i, it in enumerate(items) if i > start and _next_note(it)), len(items))
    return items[start:end]


def _section(items: list) -> list | None:
    section: str | None = None
    start = None
    for i, it in enumerate(items):
        if isinstance(it, str) and (len(it) <= 40 or _SECTION_HEADING.search(_norm(it)[:60])):
            section = _period(it) or section
        if _heading(it) and section != "prior":
            start = i
            break
    if start is None:
        return None
    out = [items[start]]
    for it in items[start + 1:]:
        if isinstance(it, str) and len(it) <= 60 and _SECTION_END.search(_norm(it).strip()) or _next_note(it):
            break
        out.append(it)
    return out


def _read_instance(zf: zipfile.ZipFile, name: str) -> _Instance:
    inst = _Instance()
    with zf.open(name) as fh:
        for _, el in ET.iterparse(fh):
            tag = el.tag if isinstance(el.tag, str) else ""
            local = tag.rsplit("}", 1)[-1]
            if local == "context":
                inst.contexts[el.get("id", "")] = _context_meta(el)
                el.clear()
                continue
            ctx = el.get("contextRef")
            if ctx is None:
                continue
            if ctx.startswith("Prior"):
                el.clear()
                continue
            if _ELEMENT.match(local) or _NOTES.match(local) or _MDA.match(local):
                start, end, consolidated, _ = inst.contexts.get(ctx, (None, None, True, 0))
                block = _Block(local, ctx, start, end, consolidated, _inner_html(el))
                target = inst.blocks if _ELEMENT.match(local) else inst.notes if _NOTES.match(local) else inst.mda
                target.append(block)
            elif el.get("decimals") is not None and _SALES.search(local) and not _NOT_SALES.search(local):
                try:
                    inst.facts.setdefault(ctx, {})[local] = int(float(el.text or ""))
                except ValueError:
                    pass
            el.clear()
    return inst


def _restore_html(zf: zipfile.ZipFile, blocks: list[_Block]) -> None:
    bare = [b for b in blocks if "<" not in b.html and re.search(r"\d", b.html)]
    if not bare:
        return
    found = _ixbrl_blocks(zf, {(b.element, b.context) for b in bare})
    for b in bare:
        b.html = found.get((b.element, b.context), b.html)


def _notes_section(inst: _Instance) -> _Block | None:
    for note in sorted(inst.notes, key=lambda b: (not b.consolidated, "Segment" not in b.element)):
        section = _section(flatten(note.html))
        if section:
            return _Block(note.element + "/heading", note.context, note.start, note.end, note.consolidated, "", section)
    return None


def _mda_items(items: list) -> list | None:
    start = next((i for i, it in enumerate(items) if isinstance(it, str) and _MDA_HEADING.search(_norm(it))), None)
    if start is None:
        return None
    out = [items[start]]
    seen_data_table = False
    for it in items[start + 1:]:
        if isinstance(it, str):
            text = _norm(it).strip()
            if not text:
                continue
            if _MDA_END.search(text) or (seen_data_table and not _unit_only([it])):
                break
            out.append(it)
            continue
        out.append(it)
        if any(_amount(c)[0] is not None for row in it.grid for c in row):
            seen_data_table = True
    return out if seen_data_table else None


def _mda_reading(zf: zipfile.ZipFile, inst: _Instance, best: CustomerReading) -> CustomerReading | None:
    if not inst.mda:
        return None
    _restore_html(zf, inst.mda)
    for block in sorted(inst.mda, key=lambda b: (not b.consolidated, "ManagementAnalysis" not in b.element)):
        section = _mda_items(flatten(block.html))
        if not section:
            continue
        start = (best.period_start.isoformat() if best.period_start else None) or block.start
        end = (best.period_end.isoformat() if best.period_end else None) or (block.end if block.start else None)
        consolidated = block.consolidated if best.is_consolidated is None else best.is_consolidated
        candidate = _Block(block.element + "/mda_sales", block.context, start, end, consolidated, "", section)
        reading = _reading(candidate, inst)
        if reading.status == PARSED and reading.rows:
            return reading
    return None


def _read_zip(zf: zipfile.ZipFile) -> CustomerReading:
    names = sorted(n for n in zf.namelist() if n.startswith("XBRL/PublicDoc/") and n.endswith(".xbrl"))
    if not names:
        return CustomerReading(NO_TABLE, "no_instance")
    inst = _read_instance(zf, names[0])
    if inst.blocks:
        _restore_html(zf, inst.blocks)
        readings = [_reading(b, inst) for b in inst.blocks]
        best = min(zip(inst.blocks, readings), key=lambda br: (not br[0].consolidated, _STATUS_RANK[br[1].status]))[1]
    else:
        _restore_html(zf, inst.notes)
        section = _notes_section(inst)
        best = CustomerReading(NO_TABLE, "no_element") if section is None else _reading(section, inst)
    if best.status == FAILED and (best.reason or "").startswith("text_only:"):
        fallback = _mda_reading(zf, inst, best)
        if fallback is not None:
            return fallback
    return best


def read_customers(content: bytes) -> CustomerReading:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            return _read_zip(zf)
    except Exception as exc:
        return CustomerReading(FAILED, f"error:{type(exc).__name__}:{exc}"[:500])
