from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parents[1]) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parents[1]))

from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.db import sqlite_readonly_engine
from app.models import MonthlyElement, MonthlyValue
from app.monthly.calendar import column_years
from jobs._r2common import (
    MountDisconnected,
    fail_if_mount_down,
    resolve_database_url,
    sqlite_path_from_url,
    with_mount_retry,
)
from jobs.monthly.ir_monthly_r2 import atomic_write
from jobs.monthly.publication_claim import expected_month, month_from_title, report_month
from app.monthly.text_mask import mask
from app.xbrl.codes import jq_lookup_code
from jobs.monthly.tdnet_monthly_r2 import DEFAULT_DEST, display_code

SIDECAR_SUFFIX = ".pdf-ingest.json"
PDFTOTEXT_TIMEOUT = 60
MAX_SOURCES = 3
MIN_HEADER_MONTHS = 3
GRID_GAP = 3.0
HEAD_GAP = 6.0
TOL = 0.051

_PDF_NAME_RE = re.compile(r"^(\d{8})_.*\.pdf$", re.I)
_CODE_DIR_RE = re.compile(r"^[0-9][0-9A-Z]{3}$")
_MONTH_TOKEN_RE = re.compile(r"^(?:(?:\d{2}|\d{4})[年/.])?(\d{1,2})月(?:度|分)?$|^\d{4}[/.](\d{1,2})$")
_YEAR_PREFIX_RE = re.compile(r"^(\d{2}|\d{4})[年/.]")
_EN_MONTH_RE = re.compile(
    r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)"
    r"(uary|ruary|ch|il|e|y|ust|tember|ober|ember)?\.?$",
    re.I,
)
_EN_MONTHS = {
    m: i
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}
_UNIT_SUFFIX = (
    r"(?:%|ポイント|pt|店舗|店|件|人|名|社|台|戸|室|棟|拠点|施設|ヶ所|か所|箇所|口座"
    r"|千円|百万円|億円|円|倍|日|回)"
)
_NUM_TOKEN_RE = re.compile(r"^([▲△\-−+±]?)([0-9][0-9,]*(?:\.[0-9]+)?)" + _UNIT_SUFFIX + "?$")
_PAREN_TOKEN_RE = re.compile(r"^([^()]+)\(([^()]+)\)$")
_NEGATIVE_SIGNS = frozenset("▲△-−")
_SIGN_TOKENS = frozenset("▲△-−+")
_UNIT_TOKEN_RE = re.compile("^" + _UNIT_SUFFIX + "$")
_DATED_LABEL_RE = re.compile(r"\d\s*月")
_BLANK_TOKENS = frozenset({"-", "−", "―", "—", "–", "ー", "‐", "*", "…", "n/a", "N/A"})
_SHEET_ERROR_RE = re.compile(r"^#+$|^#(?:DIV/0|N/A|VALUE|REF|NUM|NAME|NULL)[!?]?$")
_BROKEN_NUMBER_RE = re.compile(r"^[▲△\-−+±]?[0-9,]*\.[0-9]*$")


@dataclass(frozen=True)
class Tok:
    text: str
    x0: float
    x1: float


@dataclass(frozen=True)
class Line:
    page: int
    top: float
    height: float
    toks: tuple[Tok, ...]


def _month_of(token: str) -> int | None:
    m = _MONTH_TOKEN_RE.match(token)
    if m is None:
        if _EN_MONTH_RE.match(token):
            return _EN_MONTHS.get(token.rstrip(".").lower()[:3])
        return None
    month = int(m.group(1) or m.group(2))
    return month if 1 <= month <= 12 else None


def _year_of(token: str) -> int | None:
    m = _YEAR_PREFIX_RE.match(token)
    if m is None or _month_of(token) is None:
        return None
    year = int(m.group(1))
    return year + 2000 if year < 100 else year


def _unwrap_other_metric_parens(token: str) -> str:
    if len(token) > 2 and token.startswith("(") and token.endswith(")"):
        return token[1:-1]
    return token


def _parse_plain(token: str) -> tuple[bool, float | None]:
    t = token.strip()
    if t in _BLANK_TOKENS:
        return True, None
    t = _unwrap_other_metric_parens(t)
    m = _NUM_TOKEN_RE.match(t)
    if m is None:
        return False, None
    value = float(m.group(2).replace(",", ""))
    if m.group(1) == "±":
        return value == 0, 0.0 if value == 0 else None
    return True, (-value if m.group(1) in _NEGATIVE_SIGNS else value)


def _paren_part(token: str) -> tuple[bool, float | None]:
    ok, value = _parse_plain(token)
    if ok:
        return ok, value
    t = token.strip()
    return (True, None) if _SHEET_ERROR_RE.match(t) or _BROKEN_NUMBER_RE.match(t) else (False, None)


def _with_paren(token: str) -> tuple[float | None, float | None] | None:
    m = _PAREN_TOKEN_RE.match(token.strip())
    if m is None:
        return None
    ok, outer = _paren_part(m.group(1))
    ok_inner, inner = _paren_part(m.group(2))
    if not ok or not ok_inner:
        return None
    return outer, inner


def parse_number(token: str) -> tuple[bool, float | None]:
    ok, value = _parse_plain(token)
    if ok:
        return ok, value
    pair = _with_paren(token)
    return (False, None) if pair is None else (True, pair[0])


def paren_number(token: str) -> float | None:
    pair = _with_paren(token)
    return None if pair is None else pair[1]


def _merge(toks: Sequence[Tok], near: float) -> tuple[Tok, ...]:
    out: list[Tok] = []
    for t in toks:
        cur = Tok(unicodedata.normalize("NFKC", t.text), t.x0, t.x1)
        if out and cur.x0 - out[-1].x1 <= near:
            prev = out[-1]
            if (
                (re.fullmatch(r"\d{1,2}", prev.text) and re.fullmatch(r"月[度分]?", cur.text))
                or (prev.text.endswith("月") and cur.text == "度")
                or (re.fullmatch(r"\d{2}|\d{4}", prev.text) and cur.text == "年")
                or (
                    prev.text in _SIGN_TOKENS
                    and cur.text[0].isdigit()
                    and _NUM_TOKEN_RE.match(cur.text)
                    and cur.x0 - prev.x1 <= near / 2
                )
                or (_UNIT_TOKEN_RE.match(cur.text) and _NUM_TOKEN_RE.match(prev.text))
            ):
                out[-1] = Tok(prev.text + cur.text, prev.x0, cur.x1)
                continue
        out.append(cur)
    return _join_spaced_parens(out, near)


def _join_spaced_parens(toks: Sequence[Tok], near: float) -> tuple[Tok, ...]:
    out: list[Tok] = []
    i = 0
    while i < len(toks):
        group = toks[i : i + 4]
        if (
            len(group) == 4
            and group[1].text == "("
            and group[3].text == ")"
            and group[1].x0 - group[0].x1 <= near
            and group[2].x0 - group[1].x1 <= near * 2
            and group[3].x0 - group[2].x1 <= near * 2
            and _with_paren(f"{group[0].text}({group[2].text})") is not None
        ):
            out.append(Tok(f"{group[0].text}({group[2].text})", group[0].x0, group[3].x1))
            i += 4
            continue
        out.append(toks[i])
        i += 1
    return tuple(out)


def lines_from_tsv(tsv: str) -> list[Line]:
    words: dict[int, list[tuple[float, float, float, float, str]]] = {}
    for raw in tsv.splitlines()[1:]:
        cols = raw.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        try:
            page = int(cols[1])
            left, top, width, height = (float(v) for v in cols[6:10])
        except ValueError:
            continue
        text = cols[11].strip()
        if not text or height <= 0:
            continue
        words.setdefault(page, []).append((top, height, left, left + width, text))
    lines: list[Line] = []
    for page in sorted(words):
        rows: list[list[tuple[float, float, float, float, str]]] = []
        for w in sorted(words[page], key=lambda w: (w[0] + w[1] / 2, w[2])):
            mid = w[0] + w[1] / 2
            if rows:
                last = rows[-1]
                ref = sum(x[0] + x[1] / 2 for x in last) / len(last)
                if abs(mid - ref) <= max(w[1], last[0][1]) * 0.45:
                    last.append(w)
                    continue
            rows.append([w])
        for row in rows:
            row.sort(key=lambda w: w[2])
            height = max(w[1] for w in row)
            toks = [Tok(w[4], w[2], w[3]) for w in row]
            lines.append(Line(page, min(w[0] for w in row), height, _merge(toks, height * 1.2)))
    return lines


def lines_from_layout(text: str) -> list[Line]:
    lines: list[Line] = []
    for page, chunk in enumerate(text.split("\f"), 1):
        for i, raw in enumerate(chunk.split("\n")):
            toks = [Tok(m.group(0), float(m.start()), float(m.end())) for m in re.finditer(r"\S+", raw)]
            if toks:
                lines.append(Line(page, float(i), 1.0, _merge(toks, 1.0)))
    return lines


def _gap(a: Line, b: Line) -> float:
    if a.page != b.page:
        return GRID_GAP
    return (b.top - a.top) / max(a.height, 1e-6) - 1


@dataclass(frozen=True)
class Column:
    month: int | None
    x0: float
    x1: float
    label: str


@dataclass
class Series:
    label: str
    key: tuple[str, int]
    cells: dict[int, float | None]


@dataclass
class Grid:
    ordinal: int
    slots: list[int | None]
    years: list[int | None]
    skeleton: str
    series: list[Series] = field(default_factory=list)


def _header_columns(line: Line) -> list[Column] | None:
    cols: list[Column] = []
    months = 0
    for t in line.toks:
        month = _month_of(t.text)
        if month is not None:
            months += 1
            cols.append(Column(month, t.x0, t.x1, t.text))
        elif cols:
            cols.append(Column(None, t.x0, t.x1, t.text))
    if months < MIN_HEADER_MONTHS:
        return None
    return cols


def _inner_of(token: str) -> tuple[bool, float | None]:
    return True, paren_number(token)


def _align(
    columns: Sequence[tuple[float, float]],
    cells: Sequence[Tok],
    parse: Callable[[str], tuple[bool, float | None]] = parse_number,
) -> dict[int, float | None] | None:
    k, n = len(cells), len(columns)
    if k == 0 or k > n:
        return None
    values: list[float | None] = []
    for t in cells:
        ok, value = parse(t.text)
        if not ok:
            return None
        values.append(value)

    def cost(i: int, j: int) -> float:
        t = cells[i]
        c0, c1 = columns[j]
        return min(abs(t.x0 - c0), abs(t.x1 - c1), abs((t.x0 + t.x1) / 2 - (c0 + c1) / 2))

    inf = float("inf")
    dp = [[inf] * (n + 1) for _ in range(k + 1)]
    for j in range(n + 1):
        dp[0][j] = 0.0
    for i in range(1, k + 1):
        for j in range(i, n + 1):
            dp[i][j] = min(dp[i][j - 1], dp[i - 1][j - 1] + cost(i - 1, j - 1))
    out: dict[int, float | None] = {}
    i, j = k, n
    while i > 0:
        if j > i and dp[i][j] == dp[i][j - 1]:
            j -= 1
            continue
        out[j - 1] = values[i - 1]
        i -= 1
        j -= 1
    return out


def _value_start_including_blanks(toks: Sequence[Tok]) -> int | None:
    first: int | None = None
    for i, t in enumerate(toks):
        ok, _v = parse_number(t.text)
        if ok and t.text not in _BLANK_TOKENS:
            first = i
            break
    if first is None:
        return None
    while first > 0 and toks[first - 1].text in _BLANK_TOKENS:
        first -= 1
    return first


def _split_label(line: Line) -> tuple[str, list[Tok]] | None:
    toks = line.toks
    first = _value_start_including_blanks(toks)
    if first is None:
        return None
    cells = list(toks[first:])
    if not all(parse_number(t.text)[0] for t in cells):
        return None
    return "".join(t.text for t in toks[:first]), cells


def _keyed(labels: Iterable[str]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    out = []
    for label in labels:
        k = mask(label)
        n = counts.get(k, 0)
        counts[k] = n + 1
        out.append((k, n))
    return out


def _widen(header: list[Column], band: Sequence[Line]) -> list[Column]:
    cols = list(header)
    for line in band:
        phrases: list[list[Tok]] = []
        for t in line.toks:
            if phrases and t.x0 - phrases[-1][-1].x1 <= line.height * 0.6:
                phrases[-1].append(t)
            else:
                phrases.append([t])
        for ph in phrases:
            x0, x1 = ph[0].x0, ph[-1].x1
            if x0 < cols[0].x0 or any(x0 < c.x1 and c.x0 < x1 for c in cols):
                continue
            cols.append(Column(None, x0, x1, "".join(t.text for t in ph)))
    return sorted(cols, key=lambda c: c.x0)


def _row_grid(ordinal: int, header: list[Column], band: Sequence[Line], body: Sequence[Line]) -> Grid | None:
    splits = [sp for sp in map(_split_label, body) if sp is not None]
    header = _widen(header, band)
    columns = [(c.x0, c.x1) for c in header]
    labels: list[str] = []
    rows: list[dict[int, float | None]] = []
    for label, cells in splits:
        assigned = _align(columns, cells)
        if assigned is None or all(v is None for v in assigned.values()):
            continue
        labels.append(label)
        rows.append(assigned)
        inner = _align(columns, cells, _inner_of)
        if inner and any(v is not None for v in inner.values()):
            labels.append(label + "()")
            rows.append(inner)
    if not labels:
        return None
    return Grid(
        ordinal=ordinal,
        slots=[c.month for c in header],
        years=[_year_of(c.label) for c in header],
        skeleton="R|" + "|".join(mask(c.label) for c in header),
        series=[Series(label, key, cells) for label, key, cells in zip(labels, _keyed(labels), rows)],
    )


def _col_grid(ordinal: int, run: Sequence[tuple[str, list[Tok]]]) -> Grid | None:
    widest = max(run, key=lambda item: len(item[1]))[1]
    columns = [(t.x0, t.x1) for t in widest]
    slots: list[int | None] = []
    years: list[int | None] = []
    labels: list[str] = []
    per_slot: list[dict[int, float | None]] = []
    per_slot_inner: list[dict[int, float | None]] = []
    for label, cells in run:
        assigned = _align(columns, cells)
        if assigned is None:
            return None
        slots.append(_month_of(label))
        years.append(_year_of(label))
        labels.append(mask(label))
        per_slot.append(assigned)
        per_slot_inner.append(_align(columns, cells, _inner_of) or {})
    if sum(1 for m in slots if m is not None) < MIN_HEADER_MONTHS:
        return None
    series = []
    for ci in range(len(columns)):
        for name, table in ((f"col{ci}", per_slot), (f"col{ci}()", per_slot_inner)):
            cells = {si: row[ci] for si, row in enumerate(table) if ci in row}
            if any(v is not None for v in cells.values()):
                series.append(Series(name, (name, 0), cells))
    return Grid(
        ordinal=ordinal,
        slots=slots,
        years=years,
        skeleton=f"C{len(columns)}|" + "|".join(labels),
        series=series,
    )


def parse_grids(lines: Sequence[Line]) -> list[Grid]:
    grids: list[Grid] = []
    n = len(lines)
    i = 0
    while i < n:
        line = lines[i]
        header = _header_columns(line)
        if header is not None:
            j = i + 1
            while j < n and _header_columns(lines[j]) is None and _gap(lines[j - 1], lines[j]) < GRID_GAP:
                j += 1
            band = [
                lines[k]
                for k in (i - 2, i - 1, i + 1, i + 2)
                if 0 <= k < n
                and lines[k].page == line.page
                and _split_label(lines[k]) is None
                and _header_columns(lines[k]) is None
            ]
            grid = _row_grid(len(grids), header, band, lines[i + 1 : j])
            if grid is not None:
                grids.append(grid)
            i = j
            continue
        split = _split_label(line)
        if split is not None and _month_of(split[0]) is not None:
            run: list[tuple[str, list[Tok]]] = [split]
            j = i + 1
            while j < n and _gap(lines[j - 1], lines[j]) < GRID_GAP:
                nxt = _split_label(lines[j])
                if nxt is None or not nxt[0]:
                    break
                run.append(nxt)
                j += 1
            grid = _col_grid(len(grids), run)
            if grid is not None:
                grids.append(grid)
                i = j
                continue
        i += 1
    return grids


@dataclass(frozen=True, order=True)
class CellKey:
    row: tuple[str, int]
    col: int
    width: int
    head: str


Cells = dict[CellKey, float | None]


def _segments(line: Line) -> list[tuple[str, list[Tok]]]:
    out: list[tuple[str, list[Tok]]] = []
    label: list[str] = []
    nums: list[Tok] = []
    for t in line.toks:
        if parse_number(t.text)[0]:
            nums.append(t)
            continue
        if nums:
            out.append(("".join(label), nums))
            label, nums = [], []
        label.append(t.text)
    if nums:
        out.append(("".join(label), nums))
    return [(label, toks) for label, toks in out if any(parse_number(t.text)[1] is not None for t in toks)]


def _head_band(lines: Sequence[Line], rows: Sequence[list[tuple[str, list[Tok]]]], i: int) -> list[Line]:
    while i > 0 and rows[i - 1] and _gap(lines[i - 1], lines[i]) < GRID_GAP:
        i -= 1
    band: list[Line] = []
    while i > 0 and not rows[i - 1] and len(band) < 3 and _gap(lines[i - 1], lines[i]) < HEAD_GAP:
        i -= 1
        band.append(lines[i])
    return band[::-1]


def _above(head: Tok, cell: Tok) -> bool:
    half = (cell.x1 - cell.x0) / 2
    return cell.x0 - half <= (head.x0 + head.x1) / 2 <= cell.x1 + half


def parse_cells(lines: Sequence[Line]) -> Cells:
    rows = [_segments(line) for line in lines]
    counts: dict[str, int] = {}
    out: Cells = {}
    for i, row in enumerate(rows):
        band = _head_band(lines, rows, i) if row else []
        for label, toks in row:
            if _DATED_LABEL_RE.search(label):
                continue
            masked = mask(label)
            n = counts.get(masked, 0)
            counts[masked] = n + 1
            for j, t in enumerate(toks):
                head = "".join(h.text for line in band for h in line.toks if _above(h, t))
                out[CellKey((masked, n), j, len(toks), mask(head))] = parse_number(t.text)[1]
    return out


def _filled_month_slots(grid: Grid, series: Series) -> list[tuple[int, int]]:
    slots = [(i, month) for i, month in enumerate(grid.slots) if month is not None]
    nonzero = [pos for pos, (si, _month) in enumerate(slots) if any(s.cells.get(si) for s in grid.series)]
    future = max(nonzero, default=len(slots))
    last = max(
        (
            pos
            for pos, (si, _month) in enumerate(slots)
            if series.cells.get(si) is not None and (series.cells[si] != 0 or pos <= future)
        ),
        default=-1,
    )
    return slots[: last + 1]


def slot_years(grid: Grid, series: Series, as_of: date) -> dict[int, tuple[int, int]]:
    month_slots = _filled_month_slots(grid, series)
    if not month_slots:
        return {}
    labeled: dict[int, tuple[int, int]] = {}
    for si, month in month_slots:
        year = grid.years[si]
        if year is None:
            break
        labeled[si] = (year, month)
    else:
        return labeled
    months = [month for _si, month in month_slots]
    indices = [si for si, _month in month_slots]
    return dict(zip(indices, column_years(months, as_of)))


def close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL + 1e-9 * max(abs(a), abs(b))


def ym_index(ym: tuple[int, int]) -> int:
    return ym[0] * 12 + ym[1]


def pdf_date_from_name(name: str) -> date | None:
    m = _PDF_NAME_RE.match(name or "")
    if not m:
        return None
    raw = m.group(1)
    try:
        return date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError:
        return None


DbValues = dict[str, dict[tuple[int, int], float]]


@dataclass(frozen=True)
class DbIssuer:
    values: DbValues
    units: dict[str, str]

    def months(self) -> set[tuple[int, int]]:
        return {ym for cells in self.values.values() for ym in cells}


def load_db_issuer(conn: Connection, code5: str) -> DbIssuer:
    values: DbValues = {}
    v = MonthlyValue
    for element, year, month, value in conn.execute(
        select(v.element, v.year, v.month, v.value).where(v.code == code5)
    ):
        if value is None:
            continue
        values.setdefault(str(element), {})[(int(year), int(month))] = float(value)
    units: dict[str, str] = {}
    e = MonthlyElement
    for element, unit in conn.execute(
        select(e.element, e.unit).where(e.code == code5).order_by(e.year)
    ):
        units[str(element)] = str(unit or "number")
    return DbIssuer(values=values, units=units)


Place = tuple[int, tuple[str, int], float]


@dataclass(frozen=True)
class RowIdentity:
    ordinal: int
    skeleton: str
    masked: str


@dataclass(frozen=True)
class RowRule:
    element: str
    unit: str
    grid: int
    key: tuple[str, int]
    shift: float
    alts: tuple[Place, ...] = ()


@dataclass(frozen=True)
class CellRule:
    element: str
    unit: str
    key: CellKey
    shift: float
    alts: tuple[tuple[CellKey, float], ...] = ()
    shape: tuple[tuple[tuple[str, int], int], ...] = ()


@dataclass(frozen=True)
class Template:
    source: str
    as_of: date
    rules: tuple[RowRule, ...]
    fingerprint: tuple[tuple[str, tuple[tuple[str, int], ...] | None], ...]
    known: frozenset[RowIdentity] = frozenset()
    cell_rules: tuple[CellRule, ...] = ()


class NoTemplate(ValueError):
    pass


class FormatChanged(ValueError):
    pass


def _used(rules: Iterable[RowRule]) -> dict[int, list[tuple[str, int]]]:
    out: dict[int, list[tuple[str, int]]] = {}
    for r in rules:
        for grid, key, _shift in ((r.grid, r.key, r.shift), *r.alts):
            out.setdefault(grid, []).append(key)
    return out


def fingerprint(
    grids: Sequence[Grid],
    used: Mapping[int, Iterable[tuple[str, int]]],
) -> tuple[tuple[str, tuple[tuple[str, int], ...] | None], ...]:
    if not used:
        return ()
    labels = {o: {k[0] for k in keys} for o, keys in used.items()}
    out = []
    for g in grids[: max(used) + 1]:
        keys = None
        if g.ordinal in labels:
            keys = tuple(sr.key for sr in g.series if sr.key[0] in labels[g.ordinal])
        out.append((g.skeleton, keys))
    return tuple(out)


def _score(
    cells: Mapping[tuple[int, int], float],
    db: Mapping[tuple[int, int], float],
    shift: float,
    anchor: tuple[int, int],
) -> tuple[int, int, bool]:
    hit = miss = 0
    anchored = False
    for ym, v in cells.items():
        d = db.get(ym)
        if d is None:
            continue
        if close(v + shift, d):
            hit += 1
            anchored = anchored or ym == anchor
        else:
            miss += 1
    return hit, miss, anchored


def row_identity(grid: Grid, series: Series) -> RowIdentity:
    return RowIdentity(grid.ordinal, grid.skeleton, series.key[0])


def _row_names(grids: Sequence[Grid]) -> frozenset[RowIdentity]:
    return frozenset(row_identity(g, s) for g in grids for s in g.series)


def _new_rows(template: Template, grids: Sequence[Grid], as_of: date, anchor: tuple[int, int]) -> list[str]:
    by_grid: dict[int, list[str]] = {}
    for g in grids:
        for s in g.series:
            if row_identity(g, s) in template.known:
                continue
            cells = _series_cells(g, s, as_of)
            if anchor in cells or len(cells) >= 2:
                by_grid.setdefault(g.ordinal, []).append(s.label or "(無名)")
    return [f"表{ordinal + 1} {'/'.join(labels)}" for ordinal, labels in sorted(by_grid.items())]


def _series_cells(grid: Grid, series: Series, as_of: date) -> dict[tuple[int, int], float]:
    years = slot_years(grid, series, as_of)
    return {years[si]: v for si, v in series.cells.items() if v is not None and si in years}


def _sibling_support(
    place: Place,
    cells_of: Mapping[tuple[int, tuple[str, int]], Mapping[tuple[int, int], float]],
    db: Mapping[tuple[int, int], float],
) -> int:
    grid, key, shift = place
    support = 0
    for (other, other_key), cells in cells_of.items():
        if other == grid or other_key != key:
            continue
        hit, miss, _anchored = _score(cells, db, shift, (0, 0))
        if hit and miss * 5 <= hit:
            support += hit
    return support


def _best_supported(
    places: list[Place],
    cells_of: Mapping[tuple[int, tuple[str, int]], Mapping[tuple[int, int], float]],
    db: Mapping[tuple[int, int], float],
) -> list[Place]:
    if len(places) < 2:
        return places
    support = [_sibling_support(p, cells_of, db) for p in places]
    top = max(support)
    if top == 0:
        return places
    return [p for p, n in zip(places, support) if n == top]


def learn(
    grids: Sequence[Grid],
    as_of: date,
    anchor: tuple[int, int],
    db: DbIssuer,
    *,
    source: str = "",
    covered_only: bool = False,
    cell_sources: Sequence[tuple[tuple[int, int], Cells]] = (),
) -> Template:
    targets = sorted(e for e, cells in db.values.items() if anchor in cells)
    if not targets:
        raise NoTemplate(f"DB に {anchor[0]}-{anchor[1]:02d} の値が無い")
    cells_of = {(g.ordinal, s.key): _series_cells(g, s, as_of) for g in grids for s in g.series}
    rules: list[RowRule] = []
    missing: list[str] = []
    for element in targets:
        unit = db.units.get(element, "number")
        shifts = (0.0, 100.0) if unit == "yoy_index" else (0.0,)
        best: tuple[int, int] | None = None
        places: list[Place] = []
        for (grid, key), cells in cells_of.items():
            for shift in shifts:
                hit, miss, anchored = _score(cells, db.values[element], shift, anchor)
                if not anchored or miss * 5 > hit:
                    continue
                rank = (hit, -miss)
                if best is None or rank > best:
                    best, places = rank, [(grid, key, shift)]
                elif rank == best:
                    places.append((grid, key, shift))
        if not places:
            missing.append(element)
            continue
        places = _best_supported(places, cells_of, db.values[element])
        grid, key, shift = places[0]
        rules.append(RowRule(
            element=element,
            unit="yoy_pct" if shift else unit,
            grid=grid,
            key=key,
            shift=shift,
            alts=tuple(places[1:]),
        ))
    cell_rules, missing = learn_cells(missing, db, cell_sources)
    if missing and not (covered_only and rules):
        raise NoTemplate("再現できない行: " + ", ".join(missing))
    used = _used(rules)
    return Template(
        source=source,
        as_of=as_of,
        rules=tuple(rules),
        fingerprint=fingerprint(grids, used),
        known=_row_names(grids),
        cell_rules=tuple(cell_rules),
    )


def learn_cells(
    elements: Sequence[str],
    db: DbIssuer,
    sources: Sequence[tuple[tuple[int, int], Cells]],
) -> tuple[list[CellRule], list[str]]:
    rules: list[CellRule] = []
    missing: list[str] = []
    for element in elements:
        values = db.values[element]
        unit = db.units.get(element, "number")
        shifts = (0.0, 100.0) if unit == "yoy_index" else (0.0,)
        seen = [(values[month], cells) for month, cells in sources if month in values]
        found: set[tuple[CellKey, float]] | None = None
        for want, cells in seen:
            hits = {(k, sh) for k, v in cells.items() if v is not None for sh in shifts if close(v + sh, want)}
            found = hits if found is None else found & hits
        if not found or len({round(want, 6) for want, _cells in seen}) < 2:
            missing.append(element)
            continue
        (key, shift), *alts = sorted(found)
        labels = {key.row[0], *(k.row[0] for k, _shift in alts)}
        rules.append(CellRule(
            element, "yoy_pct" if shift else unit, key, shift, tuple(alts), _shape(seen[0][1], labels),
        ))
    return rules, missing


def _shape(cells: Iterable[CellKey], labels: set[str]) -> tuple[tuple[tuple[str, int], int], ...]:
    return tuple(sorted({(k.row, k.width) for k in cells if k.row[0] in labels}))


@dataclass(frozen=True)
class Extracted:
    rule: RowRule | CellRule
    cells: dict[tuple[int, int], float]


def apply(template: Template, grids: Sequence[Grid], as_of: date, anchor: tuple[int, int]) -> list[Extracted]:
    got = fingerprint(grids, _used(template.rules))
    if got != template.fingerprint:
        raise FormatChanged(_describe_change(template.fingerprint, got))
    added = _new_rows(template, grids, as_of, anchor)
    if added:
        raise FormatChanged(f"新しい行 {added}")
    series = {(g.ordinal, s.key): (g, s) for g in grids for s in g.series}

    def read(grid: int, key: tuple[str, int]) -> dict[tuple[int, int], float]:
        g, s = series[(grid, key)]
        return _series_cells(g, s, as_of)

    out: list[Extracted] = []
    for rule in template.rules:
        cells = read(rule.grid, rule.key)
        for grid, key, shift in rule.alts:
            other = read(grid, key)
            if other.keys() != cells.keys() or any(
                not close(cells[ym] + rule.shift, other[ym] + shift) for ym in cells
            ):
                raise FormatChanged(f"{rule.element}: 前回同じ値だった行が今回は違う")
        out.append(Extracted(rule=rule, cells=cells))
    return out


def apply_cells(rules: Iterable[CellRule], cells: Mapping[CellKey, float | None], anchor: tuple[int, int]) -> list[Extracted]:
    out: list[Extracted] = []
    for rule in rules:
        if _shape(cells, {row[0] for row, _width in rule.shape}) != rule.shape:
            raise FormatChanged(f"{rule.element}: 前回と表の形が違う")
        value = cells.get(rule.key)
        if value is None:
            raise FormatChanged(f"{rule.element}: 前回の表の位置に値が無い")
        for key, shift in rule.alts:
            other = cells.get(key)
            if other is None or not close(value + rule.shift, other + shift):
                raise FormatChanged(f"{rule.element}: 前回同じ値だった欄が今回は違う")
        out.append(Extracted(rule=rule, cells={anchor: value}))
    return out


def _describe_change(
    old: Sequence[tuple[str, tuple[tuple[str, int], ...] | None]],
    new: Sequence[tuple[str, tuple[tuple[str, int], ...] | None]],
) -> str:
    if len(old) != len(new):
        return f"表の数 {len(old)} → {len(new)}"
    for i, (a, b) in enumerate(zip(old, new), 1):
        if a[0] != b[0]:
            return f"表{i} の見出し {a[0]} → {b[0]}"
        if a[1] != b[1]:
            gone = sorted({k for k, _n in a[1] or ()} - {k for k, _n in b[1] or ()})
            added = sorted({k for k, _n in b[1] or ()} - {k for k, _n in a[1] or ()})
            if gone or added:
                return f"表{i} の行 -{gone} +{added}"
            return f"表{i} の行の並び"
    return "書式が違う"


def _implausible(value: float, history: Sequence[float]) -> bool:
    base = sorted(abs(v) for v in history)
    if not base:
        return False
    median = base[len(base) // 2]
    return abs(value - median) > 10 and (abs(value) > median * 5 or abs(value) * 5 < median)


def verify(extracted: Sequence[Extracted], db: DbIssuer, anchor: tuple[int, int]) -> None:
    if not any(anchor in x.cells for x in extracted):
        raise FormatChanged(f"{anchor[0]}-{anchor[1]:02d} の値が無い")
    for x in extracted:
        dv = db.values.get(x.rule.element, {})
        recent = [v for ym, v in dv.items() if 0 < ym_index(anchor) - ym_index(ym) <= 12]
        for ym, v in x.cells.items():
            if ym not in dv and _implausible(v + x.rule.shift, recent):
                raise FormatChanged(f"{x.rule.element}: {ym[0]}-{ym[1]:02d} の {_num(v)} が直近と桁違い")
        hit = miss = 0
        for ym, v in x.cells.items():
            d = dv.get(ym)
            if d is None:
                continue
            if close(v + x.rule.shift, d):
                hit += 1
            else:
                miss += 1
        if miss * 5 > hit:
            raise FormatChanged(f"{x.rule.element}: DB と {miss} か月食い違う（一致 {hit}）")


def _num(v: float) -> int | float:
    return int(v) if float(v).is_integer() else v


def build_payload(
    code: str,
    as_of: date,
    extracted: Sequence[Extracted],
    *,
    source: str,
    learned_from: str,
) -> dict[str, Any]:
    cols = sorted({ym for x in extracted for ym in x.cells}, key=ym_index)
    if not cols:
        raise FormatChanged("値が無い")
    for a, b in zip(cols, cols[1:]):
        if ym_index(b) - ym_index(a) >= 12:
            raise FormatChanged(f"列が1年以上飛ぶ {a} → {b}")
    months = [m for _y, m in cols]
    if column_years(months, as_of) != cols:
        raise FormatChanged("列の年がサーバの割り当てと合わない")
    index = {ym: i for i, ym in enumerate(cols)}
    dup = len(set(months)) != len(months)
    rows = []
    for x in extracted:
        items = sorted(x.cells.items(), key=lambda kv: index[kv[0]])
        if dup:
            values = {str(index[ym]): _num(v) for ym, v in items}
        else:
            values = {str(ym[1]): _num(v) for ym, v in items}
        rows.append({"element": x.rule.element, "unit": x.rule.unit, "values": values})
    return {
        "code": code,
        "as_of": as_of.isoformat(),
        "months": months,
        "rows": rows,
        "columns": [f"{y:04d}-{m:02d}" for y, m in cols],
        "source": source,
        "learned_from": learned_from,
    }


def pdftotext_tsv(path: Path) -> str:
    exe = shutil.which("pdftotext")
    if exe is None:
        raise OSError("pdftotext not found (apt install poppler-utils)")
    proc = subprocess.run(
        [exe, "-tsv", str(path), "-"],
        capture_output=True,
        timeout=PDFTOTEXT_TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        raise OSError(f"pdftotext exit={proc.returncode}: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.stdout.decode("utf-8", "replace")


def dated_pdfs(code_dir: Path) -> list[tuple[date, Path]]:
    out = []
    for p in code_dir.iterdir():
        if not p.is_file() or p.suffix.lower() != ".pdf":
            continue
        d = pdf_date_from_name(p.name)
        if d is not None:
            out.append((d, p))
    return sorted(out, key=lambda item: (item[0], item[1].name))


@dataclass(frozen=True)
class Doc:
    disclosed: date
    path: Path
    month: tuple[int, int]


def report_month_of(
    pdf: Path,
    disclosed: date,
    read_lines: Callable[[Path], list[Line]],
    reported: tuple[int, int] | None = None,
) -> tuple[int, int]:
    titled = month_from_title(pdf.name, disclosed)
    if titled is not None:
        return titled
    body = "\n".join(" ".join(t.text for t in ln.toks) for ln in read_lines(pdf) if ln.page <= 2)
    month = report_month(body, disclosed)
    if month is None or (reported is not None and month < reported):
        return expected_month(disclosed)
    return month


def report_docs(pdfs: Sequence[tuple[date, Path]], read_lines: Callable[[Path], list[Line]]) -> list[Doc]:
    docs: list[Doc] = []
    for disclosed, pdf in pdfs:
        reported = max((doc.month for doc in docs), default=None)
        docs.append(Doc(disclosed, pdf, report_month_of(pdf, disclosed, read_lines, reported)))
    return docs


def sidecar_path(pdf: Path) -> Path:
    return pdf.with_name(pdf.stem + SIDECAR_SUFFIX)


@dataclass(frozen=True)
class Plan:
    code: str
    status: str
    detail: str
    pdf: Path | None = None
    payload: dict[str, Any] | None = None


def _manual_occupied(code: str, latest: Path, anchor: tuple[int, int], why: str) -> Plan:
    label = f"{anchor[0]}-{anchor[1]:02d}"
    return Plan(code, "manual", f"{label} は他の行が投入済み。手動投入が必要: {why}", latest)


def _unique_anchor(db: DbIssuer, anchor: tuple[int, int], value: float, element: str) -> bool:
    owners = [
        name
        for name, values in db.values.items()
        if anchor in values and close(values[anchor], value)
    ]
    return owners == [element]


def _series_stored(cells: Mapping[tuple[int, int], float], db: DbIssuer, anchor: tuple[int, int]) -> bool:
    others = [ym for ym in cells if ym != anchor]
    for element, values in db.values.items():
        if anchor not in values:
            continue
        for shift in (0.0, 100.0):
            if not close(cells[anchor] + shift, values[anchor]):
                continue
            if not others:
                if _unique_anchor(db, anchor, cells[anchor] + shift, element):
                    return True
                continue
            overlapped = [ym for ym in others if ym in values]
            if overlapped and all(close(cells[ym] + shift, values[ym]) for ym in overlapped):
                return True
    return False


def _unstored_labels(grids: Sequence[Grid], as_of: date, anchor: tuple[int, int], db: DbIssuer) -> list[str]:
    labels: list[str] = []
    for grid in grids:
        for series in grid.series:
            cells = _series_cells(grid, series, as_of)
            if anchor not in cells or _series_stored(cells, db, anchor):
                continue
            labels.append(series.label or "(無名)")
    return labels


def _teach_occupied(
    code: str,
    teacher: Doc,
    new_grids: Sequence[Grid],
    latest: Doc,
    db: DbIssuer,
    read_lines: Callable[[Path], list[Line]],
) -> Plan | None:
    anchor = latest.month
    try:
        template = learn(
            parse_grids(read_lines(teacher.path)),
            teacher.disclosed,
            teacher.month,
            db,
            source=teacher.path.name,
            covered_only=True,
        )
        extracted = apply(template, new_grids, latest.disclosed, anchor)
    except FormatChanged as exc:
        if str(exc).startswith("新しい行"):
            return _manual_occupied(code, latest.path, anchor, str(exc))
        return None
    except NoTemplate:
        return None
    missing = [
        row.rule.element
        for row in extracted
        if anchor not in db.values.get(row.rule.element, {})
    ]
    if missing:
        return _manual_occupied(code, latest.path, anchor, ", ".join(missing))
    try:
        verify(extracted, db, anchor)
    except FormatChanged as exc:
        return _manual_occupied(code, latest.path, anchor, str(exc))
    unstored = _unstored_labels(new_grids, latest.disclosed, anchor, db)
    if unstored:
        return _manual_occupied(code, latest.path, anchor, ", ".join(unstored))
    return Plan(code, "current", f"{anchor[0]}-{anchor[1]:02d} 投入済み", latest.path)


def _teachers(docs: Sequence[Doc], have: set[tuple[int, int]]) -> Iterator[Doc]:
    latest = docs[-1]
    tried = 0
    for doc in reversed(docs[:-1]):
        if doc.month == latest.month or doc.month not in have:
            continue
        yield doc
        tried += 1
        if tried >= MAX_SOURCES:
            return


def _plan_occupied_month(
    code: str,
    docs: Sequence[Doc],
    db: DbIssuer,
    read_lines: Callable[[Path], list[Line]],
) -> Plan:
    latest = docs[-1]
    new_grids = parse_grids(read_lines(latest.path))
    for teacher in _teachers(docs, db.months()):
        plan = _teach_occupied(code, teacher, new_grids, latest, db, read_lines)
        if plan is not None:
            return plan
    missing = _unstored_labels(new_grids, latest.disclosed, latest.month, db)
    if missing:
        return _manual_occupied(code, latest.path, latest.month, ", ".join(missing))
    return Plan(code, "current", f"{latest.month[0]}-{latest.month[1]:02d} 投入済み", latest.path)


def plan_code(
    code: str,
    code_dir: Path,
    db: DbIssuer,
    *,
    read_lines: Callable[[Path], list[Line]],
) -> Plan:
    read_lines = cache(read_lines)
    docs = report_docs(dated_pdfs(code_dir), read_lines)
    if not docs:
        return Plan(code, "skip", "PDF が無い")
    latest = docs[-1]
    anchor = latest.month
    have = db.months()
    if not have:
        return Plan(code, "skip", "DB に値が無い（初回は人が入れる）", latest.path)
    same_month = sum(1 for doc in docs if doc.month == anchor)
    if anchor in have and same_month >= 2:
        return _plan_occupied_month(code, docs, db, read_lines)
    if max(ym_index(ym) for ym in have) >= ym_index(anchor):
        return Plan(code, "current", f"{anchor[0]}-{anchor[1]:02d} 投入済み", latest.path)
    new_lines = read_lines(latest.path)
    new_grids = parse_grids(new_lines)
    teachers = list(_teachers(docs, have))
    sources = [(t.month, parse_cells(read_lines(t.path))) for t in teachers]
    reasons: list[str] = []
    for teacher in teachers:
        pdf = teacher.path
        try:
            template = learn(
                parse_grids(read_lines(pdf)), teacher.disclosed, teacher.month, db, source=pdf.name, cell_sources=sources,
            )
            extracted = apply(template, new_grids, latest.disclosed, anchor)
            extracted += apply_cells(template.cell_rules, parse_cells(new_lines), anchor)
            verify(extracted, db, anchor)
            payload = build_payload(
                code, latest.disclosed, extracted, source=latest.path.name, learned_from=pdf.name,
            )
        except (NoTemplate, FormatChanged) as e:
            reasons.append(f"{teacher.disclosed.isoformat()}: {e}")
        else:
            cols = payload["columns"]
            detail = f"rows={len(payload['rows'])} cols={cols[0]}..{cols[-1]} learned={pdf.name}"
            return Plan(code, "ready", detail, latest.path, payload)
    if not reasons:
        return Plan(code, "manual", "DB に入った前回の PDF が無い", latest.path)
    return Plan(code, "manual", " / ".join(reasons), latest.path)


def resolve_db_path(db_arg: str | None) -> Path:
    root = SCRIPT_DIR.parents[1]
    raw = (db_arg or "").strip() or resolve_database_url(repo_root=root)
    if raw.startswith("sqlite:"):
        parsed = sqlite_path_from_url(raw, repo_root=root)
        if parsed is None:
            raise ValueError(f"not a sqlite file URL: {raw}")
        return parsed
    if "://" in raw:
        raise ValueError(f"DATABASE_URL is not sqlite: {raw}")
    return Path(raw)


def _code_dirs(dest: Path, only: frozenset[str] | None) -> list[tuple[str, Path]]:
    out = []
    for p in sorted(dest.iterdir()):
        if not p.is_dir() or not _CODE_DIR_RE.fullmatch(p.name):
            continue
        code = display_code(p.name)
        if only is not None and code not in only:
            continue
        out.append((code, p))
    return out


def run(
    dest: Path,
    db_path: Path,
    *,
    only: Sequence[str] | None = None,
    dry_run: bool = False,
    read_lines: Callable[[Path], list[Line]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    listdir: Callable[[str], list[str]] | None = None,
) -> int:
    rc = fail_if_mount_down("tdnet_monthly_pdf_sidecar", dest, sleep=sleep, listdir=listdir)
    if rc is not None:
        return rc
    if not dest.is_dir():
        print(f"tdnet_monthly_pdf_sidecar dest missing {dest}", flush=True)
        return 2
    if not db_path.is_file():
        print(f"tdnet_monthly_pdf_sidecar db missing {db_path}", flush=True)
        return 2
    if read_lines is None:
        if shutil.which("pdftotext") is None:
            print("tdnet_monthly_pdf_sidecar pdftotext not found (apt install poppler-utils)", flush=True)
            return 2

        def read_lines(path: Path) -> list[Line]:
            return lines_from_tsv(pdftotext_tsv(path))

    want = frozenset(display_code(c.strip().upper()) for c in only if c.strip()) if only else None
    engine = sqlite_readonly_engine(db_path)
    conn = engine.connect()
    counts = {"written": 0, "same": 0, "current": 0, "manual": 0, "skip": 0, "failed": 0}
    mount_kw = {"sleep": sleep, "listdir": listdir}

    def _plan(code: str, code_dir: Path) -> Plan:
        return plan_code(code, code_dir, load_db_issuer(conn, jq_lookup_code(code)), read_lines=read_lines)

    try:
        try:
            codes = with_mount_retry(lambda: _code_dirs(dest, want), dest, **mount_kw)
        except MountDisconnected as e:
            print(f"tdnet_monthly_pdf_sidecar {e}", flush=True)
            return 1
        for code, code_dir in codes:
            try:
                plan = with_mount_retry(lambda c=code, d=code_dir: _plan(c, d), dest, **mount_kw)
            except MountDisconnected as e:
                print(f"tdnet_monthly_pdf_sidecar {e}", flush=True)
                return 1
            except (OSError, subprocess.SubprocessError, SQLAlchemyError) as e:
                counts["failed"] += 1
                print(f"fail {code}: {e}", flush=True)
                continue
            name = plan.pdf.name if plan.pdf else "-"
            if plan.status != "ready" or plan.payload is None or plan.pdf is None:
                counts[plan.status] += 1
                if plan.status == "manual" or want is not None:
                    print(f"{plan.status} {code} {name}: {plan.detail}", flush=True)
                continue
            path = sidecar_path(plan.pdf)
            data = (json.dumps(plan.payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

            def _write(
                target: Path = path,
                payload: bytes = data,
                issuer: str = code,
                detail: str = plan.detail,
            ) -> str:
                if target.is_file() and target.read_bytes() == payload:
                    return "same"
                if dry_run:
                    print(f"plan {issuer} {target.name} {detail}", flush=True)
                    return "written"
                atomic_write(target, payload)
                print(f"ok {issuer} {target.name} {detail}", flush=True)
                return "written"

            try:
                counts[with_mount_retry(_write, dest, **mount_kw)] += 1
            except MountDisconnected as e:
                print(f"tdnet_monthly_pdf_sidecar {e}", flush=True)
                return 1
            except OSError as e:
                counts["failed"] += 1
                print(f"fail {code}: {e}", flush=True)
    finally:
        conn.close()
        engine.dispose()
    summary = " ".join(f"{k}={v}" for k, v in counts.items())
    print(f"tdnet_monthly_pdf_sidecar done dry_run={int(dry_run)} {summary}", flush=True)
    return 1 if counts["failed"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write .pdf-ingest.json for TDnet monthly PDFs in last month's format")
    ap.add_argument("--dest", default=DEFAULT_DEST, help=f"monthly directory (default {DEFAULT_DEST})")
    ap.add_argument("--db", default=None, help="sqlite file (default DATABASE_URL / repo stock.db)")
    ap.add_argument("--only", action="append", default=[], help="issuer code (4 or 5 char; repeatable)")
    ap.add_argument("--dry-run", action="store_true", help="print plans, do not write sidecars")
    args = ap.parse_args(argv)
    try:
        db_path = resolve_db_path(args.db)
    except ValueError as e:
        print(f"tdnet_monthly_pdf_sidecar {e}", flush=True)
        return 2
    return run(Path(args.dest), db_path, only=args.only or None, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
