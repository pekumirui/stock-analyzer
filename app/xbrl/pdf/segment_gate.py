from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal

from app.xbrl.pdf._tanshin import UnitKind
from app.xbrl.pdf.segment_reader import Reading, SegmentRow

EXPENSE = re.compile(r"費用|償却費|損失|コスト|減損")
INCOME = re.compile(r"収益|利益|益$")
SUBTOTAL = re.compile(r"^(計|合計|小計|総合計)$")
SIGN_NOTE = re.compile(r"[(（][^)）]*△[^)）]*[)）]")
PROFIT_MEASURES = ("operating_income", "ordinary_income", "profit_before_tax", "net_income", "gross_profit")


@dataclass(frozen=True)
class Verdict:
    ok: bool
    cause: str
    detail: str = ""
    profit_measure: str | None = None


def _by_kind(rows: list[SegmentRow]) -> dict[str, list[Decimal]]:
    out: dict[str, list[Decimal]] = {}
    for r in rows:
        out.setdefault(r.kind, []).append(r.value)
    return out


def _chain(rows: list[SegmentRow], unit: Decimal) -> tuple[Decimal | None, str]:
    if not any(r.kind == "segment" for r in rows):
        return None, "no-segment-values"
    running, n = Decimal(0), 0
    group, group_n = Decimal(0), 0
    for r in rows:
        if r.kind == "segment":
            group += r.value
            group_n += 1
            continue
        if r.kind == "subtotal":
            if abs(group - r.value) <= group_n * unit:
                running, n = running + r.value, n + 1
            elif n and abs(running + group - r.value) <= (n + group_n) * unit:
                running, n = r.value, 1
            else:
                return None, f"segments {group} != subtotal {r.value}"
            group, group_n = Decimal(0), 0
            continue
        running, n = running + group, n + group_n
        group, group_n = Decimal(0), 0
        if r.kind in ("other", "reconciling"):
            running, n = running + r.value, n + 1
            continue
        if abs(running - r.value) > n * unit:
            return None, f"running {running} != {r.kind} {r.value} ({r.label})"
        running, n = r.value, 1
    return running + group, ""


def _plain(row: SegmentRow) -> Decimal:
    return row.value


def _signed(row: SegmentRow) -> Decimal:
    label = SIGN_NOTE.sub("", row.label)
    return -row.value if row.value > 0 and EXPENSE.search(label) and not INCOME.search(label) else row.value


def _walk(bridge: tuple[SegmentRow, ...], pick, unit: Decimal) -> Decimal:
    running = bridge[0].value
    for n, r in enumerate(bridge[1:-1], start=2):
        if SUBTOTAL.match(r.label) and abs(running - r.value) <= n * unit:
            continue
        running += pick(r)
    return running


def _bridged(
    rows: list[SegmentRow], chained: Decimal, bridge: tuple[SegmentRow, ...], unit: Decimal,
) -> tuple[Decimal | None, str]:
    kinds = _by_kind(rows)
    seg = sum(kinds.get("segment", []), Decimal(0))
    starts = [chained, seg, seg + sum(kinds.get("other", []), Decimal(0))]
    starts += kinds.get("subtotal", [])[:1] + kinds.get("total", [])[:1]
    n = len(rows)
    if not any(abs(bridge[0].value - s) <= n * unit for s in starts):
        return None, f"bridge start {bridge[0].value} not in {starts}"
    sums = [_walk(bridge, pick, unit) for pick in (_plain, _signed)]
    if all(abs(body - bridge[-1].value) > len(bridge) * unit for body in sums):
        return None, f"bridge sum {sums} != {bridge[-1].value}"
    return bridge[-1].value, ""


def sales_rows(rows: tuple[SegmentRow, ...]) -> list[SegmentRow]:
    sales = [r for r in rows if r.item == "sales"]
    if sales:
        return sales
    by_col: dict[int, SegmentRow] = {}
    for r in rows:
        if r.item in ("external", "intersegment"):
            prev = by_col.get(r.col)
            by_col[r.col] = replace(r, item="sales", value=r.value + (prev.value if prev else Decimal(0)))
    return [by_col[c] for c in sorted(by_col)]


def _fin_unit(value: Decimal) -> Decimal:
    for exp in (6, 3):
        if value % (Decimal(10) ** exp) == 0:
            return Decimal(10) ** exp
    return Decimal(1)


def _near(a: Decimal, b: Decimal, unit: Decimal) -> bool:
    return abs(a - b) <= unit + _fin_unit(b)


def unit_size(reading: Reading) -> Decimal:
    return Decimal(10) ** UnitKind[reading.unit].value[1]


def check(reading: Reading, fin: dict, stmt: dict) -> Verdict:
    unit = unit_size(reading)
    if not any(r.item == "profit" for r in reading.rows):
        return Verdict(False, "no-profit-row")
    sales_side = sales_rows(reading.rows)
    if not sales_side:
        return Verdict(False, "no-sales-row")
    if any(not r.label for r in reading.rows if r.kind == "segment"):
        return Verdict(False, "empty-label")
    sales, why = _chain(sales_side, unit)
    if sales is None:
        return Verdict(False, "internal-sales", why)
    external = [r for r in reading.rows if r.item == "external"]
    if external and not any(r.kind in ("reconciling", "consolidated") for r in sales_side):
        sales, why = _chain(external, unit)
        if sales is None:
            return Verdict(False, "internal-sales", "external: " + why)
    profit_rows = [r for r in reading.rows if r.item == "profit"]
    profit, why = _chain(profit_rows, unit)
    if profit is None:
        return Verdict(False, "internal-profit", why)
    targets = [Decimal(str(v)) for v in (fin.get("net_sales"), stmt.get("net_sales")) if v is not None]
    if not targets:
        return Verdict(False, "no-consolidated-sales")
    if not any(_near(sales, t, unit) for t in targets):
        bridged = _bridged(sales_side, sales, reading.sales_bridge, unit)[0] if reading.sales_bridge else None
        if bridged is None or not any(_near(bridged, t, unit) for t in targets):
            return Verdict(False, "consolidated-sales", f"table {sales} vs {targets}")
    measures = [(k, fin.get(k)) for k in PROFIT_MEASURES] + [("jq_operating", stmt.get("operating_profit")),
                                                              ("jq_ordinary", stmt.get("ordinary_profit"))]
    found = _measure(profit, measures, unit)
    if found:
        return Verdict(True, "", profit_measure=found)
    if reading.bridge:
        bridged, why = _bridged(profit_rows, profit, reading.bridge, unit)
        if bridged is None:
            return Verdict(False, "internal-bridge", why)
        found = _measure(bridged, measures, unit)
        if found:
            return Verdict(True, "", profit_measure="bridged:" + found)
        profit = bridged
    has_bridge = reading.bridge or any(r.kind in ("reconciling", "consolidated") for r in profit_rows)
    cause = "profit-measure" if has_bridge else "profit-unreconciled"
    shown = {k: v for k, v in measures if v is not None}
    return Verdict(False, cause, f"table {profit} vs {shown}")


def _measure(value: Decimal, measures: list, unit: Decimal) -> str | None:
    for name, target in measures:
        if target is not None and _near(value, Decimal(str(target)), unit):
            return name
    return None

