from __future__ import annotations

import heapq
from collections.abc import Iterator
from datetime import date
from typing import Any

from app.fin_model.document import Document, Facts
from app.fin_model.formula import Node, Problem, Scope, children, compile_formula
from app.fin_model.issues import (
    CASH_DATE_MISMATCH,
    CYCLE,
    FLOW_GAP,
    FLOW_OVERLAP,
    FUTURE_BS,
    STALE_BS,
    VALUATION_MISSING,
    Issue,
    error,
)

Cell = tuple[int, int]


def build_plan(document: Document, facts: Facts) -> tuple[dict[str, Any], list[Issue]]:
    formulas, issues = _compile_rows(document)
    order, cycles = _order(document, formulas)
    steps: list[dict[str, Any]] = []
    for period_id, row_id in order:
        if not steps or steps[-1]["period"] != period_id:
            steps.append({"period": period_id, "rows": []})
        steps[-1]["rows"].append(row_id)
    return {"formulas": formulas, "steps": steps, "dateWarnings": list(_date_warnings(document, facts))}, issues + cycles


def _date_warnings(document: Document, facts: Facts) -> Iterator[list[str | None]]:
    v = document.valuation
    as_of = document.meta.as_of_date
    if v is None:
        if facts.latest_bs_date:
            message = (f"valuation が無く、評価日と株主価値に使った現金の時点が分からない。基準日 {as_of} に読める直近 BS は"
                       f" {facts.latest_bs_date}。手引きの「期中の評価」の形で valuation を書く")
            yield [VALUATION_MISSING, message, None, None]
        return
    latest = max(filter(None, (v.latest_bs_date, facts.latest_bs_date)), default=None)
    if v.cash_date != v.date:
        yield [CASH_DATE_MISMATCH, f"現金の時点 {v.cash_date} と評価日 {v.date} が違う。間の資金増減を確認する", None, None]
    if latest and v.cash_date < latest:
        yield [STALE_BS, f"現金の時点 {v.cash_date} より新しい BS（{latest}）がある", None, None]
    if max(v.cash_date, latest or "") > as_of:
        yield [FUTURE_BS, f"基準日 {document.meta.as_of_date} より後の BS がある。開示時点を確認する", None, None]
    flow = v.first_flow
    if flow is None:
        return
    start = date.fromisoformat(flow.start_date)
    cutoff = v.cash_date
    delta = (start - date.fromisoformat(cutoff)).days
    if delta <= 0:
        yield [FLOW_OVERLAP, f"初回 CF の開始日 {start} が現金残高の日付 {cutoff} 以前。実績との重複を確認する",
               flow.row_id, flow.period_id]
    elif delta > 1:
        yield [FLOW_GAP, f"現金残高の日付 {cutoff} の翌日から初回 CF の開始日 {start} の前日まで {delta - 1} 日分が抜けている",
               flow.row_id, flow.period_id]


def _compile_rows(document: Document) -> tuple[dict[str, Node], list[Issue]]:
    scalar_rows = frozenset(r.id for r in document.rows if r.is_scalar)
    period_rows = frozenset(r.id for r in document.rows if not r.is_scalar)
    forecast = [p.id for p in document.periods if p.type == "forecast"]
    meta = document.meta.model_dump(by_alias=True, include={"current_price", "shares_issued", "treasury_shares"})
    formulas: dict[str, Node] = {}
    issues: list[Issue] = []
    for row in document.rows:
        if row.formula is None or row.id in formulas:
            continue
        scope = Scope(scalar_rows, period_rows, frozenset(p.id for p in document.periods),
                      forecast[-1] if forecast else "", len(forecast), bool(row.is_scalar), meta)
        node, problems = compile_formula(row.formula, scope)
        issues += [_formula_issue(row.id, problem) for problem in problems]
        if node is not None:
            formulas[row.id] = node
    return formulas, issues


def _formula_issue(row_id: str, problem: Problem) -> Issue:
    return error(problem.code, f"行 {row_id} の数式: {problem.message}", row_id, problem.period_id)


def _references(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        if current[0] in ("cell", "scalar", "lag", "val", "total", "npv"):
            yield current
        stack += children(current)


def _order(document: Document, formulas: dict[str, Node]) -> tuple[list[tuple[str | None, str]], list[Issue]]:
    period_ids = [p.id for p in document.periods]
    period_index = {period_id: i for i, period_id in enumerate(period_ids)}
    forecast = [i for i, p in enumerate(document.periods) if p.type == "forecast"]
    scalar_slot = -1
    row_ids = [r.id for r in document.rows]
    row_index: dict[str, int] = {}
    for i, row_id in enumerate(row_ids):
        row_index.setdefault(row_id, i)

    computed: set[Cell] = set()
    for row_id, i in row_index.items():
        row = document.rows[i]
        if row_id not in formulas:
            continue
        if row.is_scalar:
            if row.scalar_value is None:
                computed.add((scalar_slot, i))
            continue
        given = row.values or {}
        for slot, period in enumerate(document.periods):
            if given.get(period.id) is None and (period.type == "forecast" or row.apply_formula_to_actuals):
                computed.add((slot, i))

    def targets(slot: int, reference: Node) -> list[Cell]:
        kind = reference[0]
        target = row_index[reference[2] if kind == "npv" else reference[1]]
        if kind == "scalar":
            return [(scalar_slot, target)]
        if kind == "cell":
            return [(slot, target)]
        if kind == "lag":
            return [(slot - reference[2], target)] if slot - reference[2] >= 0 else []
        if kind == "val":
            return [(period_index[reference[2]], target)]
        return [(f, target) for f in forecast]

    row_references = {row_id: list(_references(node)) for row_id, node in formulas.items()}
    needs: dict[Cell, set[Cell]] = {}
    feeds: dict[Cell, list[Cell]] = {}
    for cell in computed:
        slot, i = cell
        wanted = {t for reference in row_references[row_ids[i]] for t in targets(slot, reference)} & computed
        needs[cell] = wanted
        for target in wanted:
            feeds.setdefault(target, []).append(cell)

    waiting = {cell: len(wanted) for cell, wanted in needs.items()}
    ready = [cell for cell, count in waiting.items() if count == 0]
    heapq.heapify(ready)
    order: list[tuple[str | None, str]] = []
    while ready:
        cell = heapq.heappop(ready)
        slot, i = cell
        order.append((None if slot == scalar_slot else period_ids[slot], row_ids[i]))
        for dependent in feeds.get(cell, ()):
            waiting[dependent] -= 1
            if waiting[dependent] == 0:
                heapq.heappush(ready, dependent)

    stuck = sorted(cell for cell, count in waiting.items() if count > 0)
    if not stuck:
        return order, []

    def name(cell: Cell) -> str:
        slot, i = cell
        return row_ids[i] if slot == scalar_slot else f"{row_ids[i]}@{period_ids[slot]}"

    blocked = set(stuck)
    walked: set[Cell] = set()
    reported: set[tuple[str, ...]] = set()
    issues = []
    for start in stuck:
        path: list[Cell] = []
        position: dict[Cell, int] = {}
        cell = start
        while cell not in walked and cell not in position:
            position[cell] = len(path)
            path.append(cell)
            cell = min(needs[cell] & blocked)
        walked.update(path)
        if cell not in position:
            continue
        loop = path[position[cell]:]
        rows_in_loop = tuple(sorted({row_ids[i] for _, i in loop}))
        if rows_in_loop in reported:
            continue
        reported.add(rows_in_loop)
        slot, i = loop[0]
        route = " → ".join(name(c) for c in [*loop, loop[0]])
        issues.append(error(CYCLE, f"循環参照: {route}", row_ids[i], None if slot == scalar_slot else period_ids[slot]))
    return [], issues
