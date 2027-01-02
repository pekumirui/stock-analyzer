from __future__ import annotations

from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from typing import Any

from app.fin_model.document import MAX_QUARTERS, PL_ANCHOR_ORDER, Document, Horizon
from app.fin_model.formula import Node, Scope, children, compile_formula
from app.fin_model.issues import (
    CYCLE,
    HAND_RATIO,
    HAND_RATIO_TOLERANCE,
    RULER_FORMULA,
    SCHEMA,
    UNKNOWN_PERIOD,
    UNKNOWN_ROW,
    Issue,
    close_names,
    error,
    save_error,
)

Period = dict[str, Any]


def _slot(quarter: str) -> int:
    return int(quarter[:4]) * 4 + int(quarter[5]) - 1


def _periods(h: Horizon, *, partial: bool = False) -> tuple[list[Period], list[Period], list[Issue]]:
    start, actual, end = map(_slot, (h.start_quarter, h.actual_through, h.end_quarter))
    if not start <= actual < end:
        return [], [], [error(SCHEMA, "horizon は startQuarter ≤ actualThrough < endQuarter の順にする")]
    if end - start + 1 > MAX_QUARTERS:
        return [], [], [error(SCHEMA, f"horizon は最大 {MAX_QUARTERS} 四半期まで")]
    quarters = []
    annuals = []
    for slot in range(start, end + 1):
        year, index = divmod(slot, 4)
        fy = f"FY{year % 100:02d}"
        quarters.append({"id": f"{year:04d}-{index + 1}Q", "fy": fy, "q": index + 1, "isActual": slot <= actual})
        if index == 3 and slot - start >= 3:
            annuals.append({"id": fy, "quarterIds": [q["id"] for q in quarters[-4:]], "hasForecast": slot > actual})
    if h.current_fy != quarters[actual - start + 1]["fy"] or (not partial and not any(a["id"] == h.current_fy for a in annuals)):
        return [], [], [error(SCHEMA, "currentFy は最初の予想四半期の年度とし、1Q〜4Q をすべて範囲に含める")]
    return quarters, annuals, []


def _validate_periods(doc: Document, quarters: list[Period], annuals: list[Period]) -> list[Issue]:
    issues = []
    actual = {q["id"] for q in quarters if q["isActual"]}
    periods = {p["id"] for p in quarters + annuals}
    rows = {row.id for row in doc.rows}
    focus = doc.next_quarter
    target = next(q["id"] for q in quarters if not q["isActual"])
    if focus.quarter and focus.quarter != target:
        issues.append(save_error(SCHEMA, f"nextQuarter.quarter は最初の予想期 {target} に更新する"))
    for driver in focus.drivers:
        if driver.row_id not in rows:
            issues.append(save_error(UNKNOWN_ROW, f"nextQuarter の {driver.row_id} が rows に無い", driver.row_id))
        if driver.published > doc.meta.as_of_date:
            issues.append(save_error(SCHEMA, "published が asOfDate より後", driver.row_id))
    cases = {s.id: s for s in doc.scenarios}
    for name in (("bear", "bull") if doc.schema_version == "2.0" else ()):
        if name not in cases or not any(target in cells for cells in cases[name].overrides.values()):
            issues.append(save_error(SCHEMA, f"scenarios の {name} で {target} の前提を上書きする"))
    for q, entries in doc.actual_overrides.items():
        if q not in actual:
            issues.append(error(SCHEMA, f"actualOverrides の {q} は実績四半期ではない", period_id=q))
        for key in entries:
            if key not in doc.pl_anchors:
                near = close_names(key, doc.pl_anchors)
                hint = f"。近いキー: {', '.join(near)}" if near else ""
                issues.append(error(SCHEMA, f"actualOverrides の {key} は plAnchors に無い{hint}", key, q))
    for row in doc.rows:
        for key in row.values:
            if key not in periods:
                issues.append(error(UNKNOWN_PERIOD, f"行 {row.id}: values の期 {key} は無い", row.id, key))
    for scenario in doc.scenarios:
        for row_id, cells in scenario.overrides.items():
            if row_id not in rows:
                issue = error(UNKNOWN_ROW, f"上書き先の行 {row_id} は rows に無い", row_id)
                issues.append(issue.in_scenario(scenario.id))
            for key in cells:
                if key not in periods:
                    issue = error(UNKNOWN_PERIOD, f"行 {row_id} の上書き先の期 {key} は無い", row_id, key)
                    issues.append(issue.in_scenario(scenario.id))
    return issues


def _references(node: Node) -> Iterator[Node]:
    if node[0] in ("cell", "prev", "yoy", "lag", "val"):
        yield node
    for child in children(node):
        yield from _references(child)


def _ruler(row: str, node: Node, inputs: set[str]) -> bool:
    if row == "net_sales":
        used = set()
        history = False
        stack = [node]
        while stack:
            current = stack.pop()
            op = current[0]
            if op in ("prev", "yoy", "lag") and current[1] == row:
                history = True
            elif op == "cell" and current[1] in inputs:
                used.add(current[1])
            elif op in ("+", "-", "*", "/", "neg"):
                stack.extend(children(current))
            elif op != "num":
                return False
        return history and len(used) <= 1
    if row in ("gross_profit", "sga", "operating_income") and node[0] == "*":
        for source, rate in ((node[1], node[2]), (node[2], node[1])):
            if source[0] == "cell" and source[1] in ("net_sales", "gross_profit"):
                if rate[0] == "neg":
                    rate = rate[1]
                return rate[0] == "num" or (rate[0] == "cell" and rate[1] in inputs)
    return False


_HAND_FACTORS = sorted({base * 10.0 ** power for base in (1, 3, 12) for power in range(-6, 7)}
                       | {10.0 ** power / base for base in (3, 12) for power in range(-6, 7)})


def _hand_ratios(document: Document, actual: list[str]) -> list[list[str]]:
    given = {}
    for row in document.rows:
        cells = {q: row.values[q] for q in actual if row.values.get(q) is not None}
        if len(cells) >= 2:
            given[row.id] = cells
    found = {}
    for row in sorted(document.rows, key=lambda r: (len(given.get(r.id, ())), r.agg != "avg")):
        target = given.get(row.id) if row.kind == "input" else None
        if not target or not any(target.values()):
            continue
        for a, cells_a in given.items():
            for b, cells_b in given.items():
                for op in ("/", "*"):
                    trio = frozenset((row.id, a, b))
                    if len(trio) < 3 or trio in found or (op == "*" and b < a):
                        continue
                    factor = _factor(target, cells_a, cells_b, op)
                    if factor is None:
                        continue
                    formula = f"{a} {op} {b}"
                    if factor > 1:
                        formula += f" * {factor:g}"
                    elif factor < 1:
                        formula += f" / {1 / factor:g}"
                    message = (f"行 {row.id} の実績 {', '.join(target)} は {formula} と一致する。"
                               "3 行のうち手で計算した行があれば、kind を formula にして式で求め、values は予想期だけに残す")
                    found[trio] = [HAND_RATIO, message, row.id]
    return list(found.values())


def _factor(target: dict[str, float], a: dict[str, float], b: dict[str, float], op: str) -> float | None:
    ratios = []
    for q, value in target.items():
        if not a.get(q) or not b.get(q):
            return None
        ratios.append(value / (a[q] / b[q] if op == "/" else a[q] * b[q]))
    return next((k for k in _HAND_FACTORS if all(abs(r - k) <= HAND_RATIO_TOLERANCE * k for r in ratios)), None)


def _orders(
    quarters: list[Period], formulas: dict[str, Node], aggs: dict[str, str],
    values: dict[str, dict[str, float | None]], anchors: list[str],
) -> tuple[list[list[str]], list[str], list[Issue]]:
    ids = [q["id"] for q in quarters]
    refs = {row: list(_references(node)) for row, node in formulas.items()}
    cells = TopologicalSorter()
    years = TopologicalSorter()
    for row, agg in aggs.items():
        same_year = []
        if agg == "formula":
            same_year = [ref[1] for ref in refs[row] if ref[0] == "cell"]
        years.add(row, *same_year)
    for i, quarter in enumerate(quarters):
        q = quarter["id"]
        for row in aggs:
            needs = []
            given = values.get(row, {})
            fixed = given.get(q) is not None or (quarter["isActual"] and (q in given or row in anchors))
            if not fixed:
                for ref in refs.get(row, []):
                    op, target = ref[:2]
                    if op == "cell":
                        needs.append((target, q))
                    elif op == "val":
                        needs.append((target, ref[2]))
                    else:
                        offset = int(ref[2])
                        if i >= offset:
                            needs.append((target, ids[i - offset]))
            cells.add((row, q), *dict.fromkeys(needs))
    try:
        steps = [list(cell) for cell in cells.static_order()]
    except CycleError as exc:
        cycle = exc.args[1]
        path = " → ".join(f"{row}@{q}" for row, q in cycle)
        hint = "。この循環のどれかの行のこの期に values を書けば（未開示の実績期なら null）、その期は式を使わず循環が切れる"
        return [], [], [error(CYCLE, f"循環参照: {path}{hint}", *cycle[0])]
    try:
        return steps, list(years.static_order()), []
    except CycleError as exc:
        cycle = exc.args[1]
        hint = "。agg が formula の通期は values に関係なく式で計算するので、片方の agg を sum・end・avg にする"
        return [], [], [error(CYCLE, f"通期の循環参照: {' → '.join(cycle)}{hint}", cycle[0])]


def build_plan(document: Document) -> tuple[dict[str, Any], list[Issue]]:
    quarters, annuals, issues = _periods(document.horizon, partial=document.schema_version == "2.1")
    if issues:
        return {}, issues
    issues = _validate_periods(document, quarters, annuals)
    anchors = [key for key in PL_ANCHOR_ORDER if key in document.pl_anchors]
    aggs = {key: "sum" for key in anchors}
    aggs.update({row.id: row.agg for row in document.rows})
    scope = Scope(frozenset(aggs), frozenset(q["id"] for q in quarters))
    expressions = {key: document.pl_anchors[key].formula for key in anchors}
    expressions.update({row.id: row.formula for row in document.rows if row.formula is not None})
    formulas = {}
    warnings = []
    inputs = {r.id for r in document.rows if r.kind == "input"}
    for key, text in expressions.items():
        node, problems = compile_formula(text, scope)
        issues.extend(error(p.code, f"行 {key} の数式: {p.message}", key, p.period_id) for p in problems)
        if node is not None:
            formulas[key] = node
            if _ruler(key, node, inputs):
                message = "過去の売上からの延長" if key == "net_sales" else "一定比率の掛け算"
                warnings.append([RULER_FORMULA, f"行 {key} は{message}のみ。増減の要因を分けて確認する", key])
    if any(not issue.save_only for issue in issues):
        return {}, issues
    unfinished = issues

    values = {}
    for row in document.rows:
        cells = {key: value for key, value in row.values.items() if key in scope.period_ids}
        for year in annuals:
            amount = row.values.get(year["id"])
            if amount is not None:
                for q in year["quarterIds"]:
                    cells.setdefault(q, amount / 4 if row.agg == "sum" else amount)
        values[row.id] = cells
    warnings += _hand_ratios(document, [q["id"] for q in quarters if q["isActual"]])
    steps, annual_order, issues = _orders(quarters, formulas, aggs, values, anchors)
    return {"quarters": quarters, "annuals": annuals, "anchors": anchors, "aggs": aggs,
            "formulas": formulas, "values": values, "steps": steps, "annualOrder": annual_order,
            "warnings": warnings}, unfinished + issues
