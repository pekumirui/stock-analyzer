from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.fin_model.segments import reconcile
from app.fin_model.document import finite_number
from app.fin_model.formula import BINARY, COMPARISONS, VARIADIC, Node, children
from app.fin_model.issues import (
    DIV_ZERO,
    FORECAST_JUMP,
    FORECAST_JUMP_ANCHORS,
    FORECAST_JUMP_BOUNDS,
    NOT_FINITE,
    NULL_FORECAST,
    SCHEMA,
    UNKNOWN_PERIOD,
    UNKNOWN_ROW,
    Issue,
    error,
    warning,
)

_SQRT2 = 1.4142135623730951
_SQRT1_2 = 0.7071067811865476
_LN2_HI = 6.93147180369123816490e-01
_LN2_LO = 1.90821492927058770002e-10
_LN_TERMS = 13
_EXP_TERMS = 18
_EXP_MAX = 745.0


class _Stop(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def js_number(value: float) -> str:
    if value == 0:
        return "0"
    _, digit_tuple, exponent = Decimal(repr(abs(value))).as_tuple()
    digits = "".join(str(d) for d in digit_tuple).rstrip("0")
    point = len(digit_tuple) + int(exponent)
    count = len(digits)
    if count <= point <= 21:
        body = digits + "0" * (point - count)
    elif 0 < point <= 21:
        body = digits[:point] + "." + digits[point:]
    elif -6 < point <= 0:
        body = "0." + "0" * -point + digits
    else:
        shown = point - 1
        body = digits[0] + ("." + digits[1:] if count > 1 else "") + "e" + ("+" if shown > 0 else "-") + str(abs(shown))
    return ("-" if value < 0 else "") + body


_TIGHTNESS = {**dict.fromkeys(COMPARISONS, 1), "+": 2, "-": 2, "*": 3, "/": 3, "neg": 4, "^": 5}


def _tightness(node: Node) -> int:
    return _TIGHTNESS.get(node[0], 6)


def formula_text(node: Node) -> str:
    op = node[0]

    def part(child: Node, loosest: int) -> str:
        text = formula_text(child)
        return f"({text})" if _tightness(child) < loosest else text

    if op == "num":
        return js_number(node[1])
    if op == "cell":
        return node[1]
    if op == "market":
        return f'market("{node[1]}")'
    if op in ("prev", "yoy"):
        return f"{op}({node[1]})"
    if op == "val":
        return f'val({node[1]}, "{node[2]}")'
    if op == "lag":
        return f"lag({node[1]}, {node[2]})"
    if op == "neg":
        return f"-{part(node[1], 4)}"
    if op == "^":
        return f"{part(node[1], 6)} ^ {part(node[2], 4)}"
    if op in BINARY:
        tight = _TIGHTNESS[op]
        return f"{part(node[1], tight + 1 if op in COMPARISONS else tight)} {op} {part(node[2], tight + 1)}"
    if op in VARIADIC:
        return f"{op}({', '.join(formula_text(arg) for arg in node[1])})"
    if op == "round":
        return f"round({formula_text(node[1])})" if node[2] == 0 else f"round({formula_text(node[1])}, {node[2]})"
    if op == "if":
        return f"if({formula_text(node[1])}, {formula_text(node[2])}, {formula_text(node[3])})"
    if op == "coalesce":
        return f"coalesce({formula_text(node[1])}, {formula_text(node[2])})"
    return f"{op}({formula_text(node[1])})"


def _finite(value: float, what: str) -> float:
    if not math.isfinite(value):
        raise _Stop(NOT_FINITE, f"{what} の結果が有限な数にならない")
    return value


def _integer_power(base: float, exponent: float) -> float:
    result = 1.0
    factor = base
    remaining = abs(exponent)
    while remaining > 0:
        if remaining % 2 == 1:
            result = result * factor
        remaining = float(math.floor(remaining / 2))
        if remaining > 0:
            factor = factor * factor
    if exponent >= 0:
        return result
    if result == 0:
        raise _Stop(NOT_FINITE, "^ の結果が有限な数にならない")
    return 1 / result


def _ln(value: float) -> float:
    mantissa = value
    halvings = 0
    while mantissa >= _SQRT2:
        mantissa = mantissa * 0.5
        halvings = halvings + 1
    while mantissa < _SQRT1_2:
        mantissa = mantissa * 2.0
        halvings = halvings - 1
    s = (mantissa - 1.0) / (mantissa + 1.0)
    square = s * s
    series = 0.0
    for j in range(_LN_TERMS, -1, -1):
        series = 1.0 / (2 * j + 1) + square * series
    return halvings * _LN2_HI + (2.0 * s * series + halvings * _LN2_LO)


def _exp(value: float) -> float:
    if value > _EXP_MAX:
        raise _Stop(NOT_FINITE, "^ の結果が有限な数にならない")
    if value < -_EXP_MAX:
        return 0.0
    doublings = math.floor(value / _LN2_HI + 0.5)
    rest = (value - doublings * _LN2_HI) - doublings * _LN2_LO
    result = 1.0
    for i in range(_EXP_TERMS, 0, -1):
        result = 1.0 + rest * result / i
    while doublings > 0:
        result = result * 2.0
        doublings = doublings - 1
    while doublings < 0:
        result = result * 0.5
        doublings = doublings + 1
    return result


def _power(base: float, exponent: float) -> float:
    if exponent == math.floor(exponent):
        return _finite(_integer_power(base, exponent), "^")
    if base < 0 or (base == 0 and exponent < 0):
        raise _Stop(NOT_FINITE, "^ の結果が有限な数にならない")
    if base == 0:
        return 0.0
    if exponent == 0.5:
        return math.sqrt(base)
    return _finite(_exp(exponent * _ln(base)), "^")


def _shift(value: float, places: int) -> float:
    mantissa, _, exponent = repr(value).partition("e")
    return _finite(float(f"{mantissa}e{int(exponent or 0) + places}"), "round")


def _round(value: float, digits: int) -> float:
    scaled = _shift(abs(value), digits)
    whole = float(math.floor(scaled))
    if scaled - whole >= 0.5:
        whole = whole + 1.0
    result = _shift(whole, -digits)
    return -result if value < 0 and result != 0 else result


def _compare(op: str, a: float, b: float) -> float:
    if op == "<":
        hit = a < b
    elif op == "<=":
        hit = a <= b
    elif op == ">":
        hit = a > b
    elif op == ">=":
        hit = a >= b
    elif op == "==":
        hit = a == b
    else:
        hit = a != b
    return 1.0 if hit else 0.0


def _fold(op: str, args: list[float]) -> float:
    if op == "sum":
        total = 0.0
        for value in args:
            total = total + value
        return _finite(total, "sum")
    if op == "min" or op == "max":
        best = args[0]
        for value in args:
            if (value < best) if op == "min" else (value > best):
                best = value
        return best
    if op == "and":
        return 1.0 if all(value != 0 for value in args) else 0.0
    return 1.0 if any(value != 0 for value in args) else 0.0


Grid = dict[str, dict[str, float | None]]
Pins = dict[str, dict[str, float]]
Data = Mapping[str, Any]
DEFAULT_MARKET = {"price": 1000.0, "netShares": 1000000.0, "netCashM": 0.0}


def _formula(
    tree: Node, grid: Grid, periods: list[str], index: int, annual: bool,
    market: Mapping[str, Any], nulls: list[str],
) -> float | None:
    def source(node: Node) -> str | None:
        op = node[0]
        if op == "cell":
            return periods[index]
        if op in ("prev", "yoy", "lag"):
            if annual and op == "lag":
                return None
            at = index - (1 if annual else int(node[2]))
            return periods[at] if at >= 0 else None
        if op == "val" and not annual:
            return node[2]
        return None

    def cell_of(node: Node) -> str | None:
        period = source(node)
        return f"{node[1]}@{period}" if period else None

    def shown(cell: str) -> str:
        row, period = cell.split("@")
        value = grid[period][row]
        return "null" if value is None else js_number(value)

    def denominator(node: Node) -> str:
        cell = cell_of(node)
        if cell is not None:
            return f"分母 {cell} が 0"
        found: list[str] = []
        stack = [node]
        while stack:
            current = stack.pop()
            cell = cell_of(current)
            if cell is not None and cell not in found:
                found.append(cell)
            stack += reversed(children(current))
        refs = f"（{'、'.join(f'{cell} = {shown(cell)}' for cell in found)}）" if found else ""
        return f"分母 {formula_text(node)} が 0{refs}"

    def binary(node: Node, a: float, b: float) -> float:
        op = node[0]
        if op == "+":
            return _finite(a + b, op)
        if op == "-":
            return _finite(a - b, op)
        if op == "*":
            return _finite(a * b, op)
        if op == "/":
            if b == 0:
                raise _Stop(DIV_ZERO, f"0 で割った。{denominator(node[2])}")
            return _finite(a / b, op)
        if op == "^":
            return _power(a, b)
        return _compare(op, a, b)

    def ev(node: Node) -> float | None:
        op = node[0]
        if op == "num":
            return node[1]
        if op == "market":
            value = finite_number(market.get(node[1]))
            if value is None:
                nulls.append(formula_text(node))
            return value
        if op in ("cell", "prev", "yoy", "lag", "val"):
            period = source(node)
            if period is None:
                nulls.append(formula_text(node))
                return None
            value = grid[period][node[1]]
            if value is None:
                nulls.append(f"{node[1]}@{period}")
            return value
        if op in BINARY:
            a = ev(node[1])
            b = ev(node[2])
            return None if a is None or b is None else binary(node, a, b)
        if op == "neg":
            a = ev(node[1])
            return None if a is None else -a
        if op == "if":
            cond = ev(node[1])
            return None if cond is None else ev(node[2] if cond != 0 else node[3])
        if op == "coalesce":
            mark = len(nulls)
            a = ev(node[1])
            if a is not None:
                return a
            b = ev(node[2])
            if b is not None:
                del nulls[mark:]
            return b
        if op in VARIADIC:
            args = [ev(arg) for arg in node[1]]
            return None if any(arg is None for arg in args) else _fold(op, args)
        if op == "abs":
            a = ev(node[1])
            return None if a is None else abs(a)
        if op == "not":
            a = ev(node[1])
            return None if a is None else (1.0 if a == 0 else 0.0)
        if op == "round":
            a = ev(node[1])
            return None if a is None else _round(a, node[2])
        raise AssertionError(op)

    return ev(tree)


def _clean(overrides: object, plan: Data, issues: list[Issue]) -> Pins:
    if overrides is None:
        return {}
    if not isinstance(overrides, Mapping):
        issues.append(error(SCHEMA, "overrides は {行 id: {期 id: 数値}} の形で書く"))
        return {}
    periods = {p["id"] for p in plan["quarters"] + plan["annuals"]}
    clean = {}
    for row, values in overrides.items():
        if row not in plan["values"]:
            issues.append(error(UNKNOWN_ROW, f"上書き先の行 {row} は rows に無い", row))
        elif not isinstance(values, Mapping):
            issues.append(error(SCHEMA, f"行 {row} の上書きは {{期 id: 数値}} の形で書く", row))
        else:
            clean[row] = {}
            for period, given in values.items():
                number = finite_number(given)
                if period not in periods:
                    issues.append(error(UNKNOWN_PERIOD, f"行 {row} の上書き先の期 {period} は無い", row, period))
                elif number is None:
                    issues.append(error(SCHEMA, f"{row}@{period} の上書きは有限な数値で書く", row, period))
                else:
                    clean[row][period] = number
    return clean


def _expand(plan: Data, pins: Pins, base: Grid, issues: list[Issue]) -> None:
    actual = {q["id"] for q in plan["quarters"] if q["isActual"]}
    for row, cells in pins.items():
        for year in plan["annuals"]:
            fy, ids = year["id"], year["quarterIds"]
            if fy not in cells or not year["hasForecast"]:
                continue
            target = cells[fy]
            future = [q for q in ids if q not in actual]
            total = None
            if plan["aggs"][row] == "sum":
                if len(future) < 4:
                    for q in ids:
                        if q in actual:
                            target -= cells.get(q, base[q][row]) or 0.0
                    target /= len(future)
                else:
                    amounts = [base[q][row] for q in ids]
                    if None not in amounts:
                        total = 0.0
                        for amount in amounts:
                            total += amount
                    if not total or not math.isfinite(total):
                        total = None
                        target /= 4
            for q in future:
                if q not in cells:
                    value = base[q][row] / total * target if total else target
                    if math.isfinite(value):
                        cells[q] = value
                    else:
                        issues.append(error(NOT_FINITE, f"{row}@{q} の通期配分が有限な数にならない", row, q))


def _actuals(doc: Data, plan: Data, actuals: Data) -> Grid:
    actual = {}
    for quarter in plan["quarters"]:
        if quarter["isActual"]:
            q = quarter["id"]
            supplied = (actuals.get("quarters") or {}).get(q) or {}
            actual[q] = {key: finite_number(supplied.get(key)) for key in plan["anchors"]}
            for key, entry in doc["actualOverrides"].get(q, {}).items():
                actual[q][key] = entry["value"]
    return actual


def _quarters(plan: Data, actual: Grid, market: Data, pins: Pins, allowed: set[str], issues: list[Issue]) -> Grid:
    ids = [q["id"] for q in plan["quarters"]]
    index = {q: i for i, q in enumerate(ids)}
    grid = {q: {} for q in ids}
    for row, q in plan["steps"]:
        if q in actual and row in actual[q]:
            grid[q][row] = actual[q][row]
            continue
        cells = plan["values"].get(row, {})
        value = pins.get(row, {}).get(q, cells.get(q))
        if value is None and row in plan["formulas"] and not (q in actual and q in cells):
            nulls = []
            try:
                value = _formula(plan["formulas"][row], grid, ids, index[q], False, market, nulls)
            except _Stop as exc:
                report = warning if q in actual else error
                issues.append(report(exc.code, f"{row}@{q} の数式: {exc.detail}", row, q))
            else:
                if value is None and q not in actual and row not in allowed:
                    causes = ", ".join(dict.fromkeys(nulls))
                    issues.append(error(NULL_FORECAST, f"{row}@{q} の数式が null になった。null だった参照: {causes}", row, q))
        grid[q][row] = value
    return grid


def _jumps(plan: Data, grid: Grid) -> list[Issue]:
    split = sum(1 for q in plan["quarters"] if q["isActual"])
    before, after = plan["quarters"][split - 1]["id"], plan["quarters"][split]["id"]
    low, high = FORECAST_JUMP_BOUNDS
    issues = []
    for key in FORECAST_JUMP_ANCHORS:
        if key not in plan["anchors"]:
            continue
        actual, forecast = grid[before][key], grid[after][key]
        if actual is None or forecast is None or actual <= 0 or forecast <= 0:
            continue
        if forecast < actual * low or forecast > actual * high:
            message = (f"{key}@{after} の予想 {js_number(forecast)} が直前の実績 {key}@{before} = {js_number(actual)} の"
                       f" {js_number(low)}〜{js_number(high)} 倍を外れた。単位か式のつなぎの誤りかもしれない")
            issues.append(warning(FORECAST_JUMP, message, key, after))
    return issues


def _annuals(plan: Data, quarters: Grid, market: Data, issues: list[Issue]) -> Grid:
    ids = [year["id"] for year in plan["annuals"]]
    annuals = {}
    for i, year in enumerate(plan["annuals"]):
        fy = year["id"]
        annuals[fy] = {}
        for row in plan["annualOrder"]:
            agg = plan["aggs"][row]
            cells = [quarters[q][row] for q in year["quarterIds"]]
            value = None
            try:
                if agg == "formula":
                    value = _formula(plan["formulas"][row], annuals, ids, i, True, market, [])
                elif agg == "end":
                    value = cells[-1]
                elif None not in cells:
                    total = _fold("sum", cells)
                    value = total / 4 if agg == "avg" else total
            except _Stop as exc:
                report = error if year["hasForecast"] else warning
                issues.append(report(exc.code, f"{row}@{fy} の通期計算: {exc.detail}", row, fy))
            annuals[fy][row] = value
    return annuals


def _valuations(annuals: Grid, anchors: list[str], market: Data, guidance: Data | None) -> dict[str, Any]:
    price = finite_number(market.get("price"))
    cap = finite_number(market.get("marketCapM"))
    cash = finite_number(market.get("netCashM"))
    ev = finite_number(cap - cash) if cap is not None and cash is not None else None
    result = {}
    for fy, values in annuals.items():
        eps, op = values["eps"], values["operating_income"]
        gaps = None
        if guidance and guidance.get("fy") == fy:
            gaps = {}
            for key in anchors:
                target = finite_number(guidance.get(key))
                if target is not None and values[key] is not None:
                    diff = values[key] - target
                    gaps[key] = {"diff": finite_number(diff), "pct": finite_number(diff / abs(target)) if target else None}
        result[fy] = {
            "per": finite_number(price / eps) if (price or 0) > 0 and (eps or 0) > 0 else None,
            "evM": ev,
            "evEbit": finite_number(ev / op) if ev is not None and (op or 0) > 0 else None,
            "guidanceDiff": gaps,
        }
    return result


def evaluate(
    doc: Data, plan: Data, overrides: Data | None, market: Data | None, actuals: Data | None,
) -> tuple[dict[str, Any], list[Issue]]:
    market = DEFAULT_MARKET if market is None else market
    actuals = actuals or {}
    actual = _actuals(doc, plan, actuals)
    issues = [warning(*entry) for entry in plan["warnings"]]
    allowed = {r["id"] for r in doc["rows"] if r["allowNull"]}
    pins = _clean(overrides, plan, issues)
    base = {}
    if any(plan["aggs"][row] == "sum" and year["hasForecast"] and year["id"] in cells
           for row, cells in pins.items() for year in plan["annuals"]):
        base = _quarters(plan, actual, market, {}, allowed, [])
    _expand(plan, pins, base, issues)
    grid = _quarters(plan, actual, market, pins, allowed, issues)
    issues += _jumps(plan, grid)
    issues += reconcile(doc, plan, grid)
    annuals = _annuals(plan, grid, market, issues)
    quarters = {row: {q: cells[row] for q, cells in grid.items()} for row in plan["aggs"]}
    valuations = _valuations(annuals, plan["anchors"], market, actuals.get("guidance"))
    return {"quarters": quarters, "annuals": annuals, "valuations": valuations}, issues
