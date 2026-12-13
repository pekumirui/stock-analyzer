from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.fin_model.document import DEFAULT_TOLERANCE
from app.fin_model.formula import BINARY, COMPARISONS, VARIADIC, Node, children
from app.fin_model.issues import (
    CHECK_FAILED, DIV_ZERO, FLOW_MISMATCH, FLOW_MISSING, HIGH_TERMINAL_SHARE, NEGATIVE_CASH, NEGATIVE_PRICE,
    NOT_FINITE, NULL_FORECAST, Issue, error, warning,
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
    if op in ("cell", "scalar"):
        return node[1]
    if op == "val":
        return f'val({node[1]}, "{node[2]}")'
    if op == "lag":
        return f"prev({node[1]})" if node[2] == 1 else f"lag({node[1]}, {node[2]})"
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
    if op == "total":
        return f"total({node[1]})"
    if op == "npv":
        return f"npv({formula_text(node[1])}, {node[2]})"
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


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def evaluate(doc: Mapping[str, Any], plan: Mapping[str, Any], overrides: Mapping[str, Any]) -> tuple[dict[str, Any], list[Issue]]:
    period_ids = [p["id"] for p in doc["periods"]]
    period_index = {period_id: i for i, period_id in enumerate(period_ids)}
    forecast = [p["id"] for p in doc["periods"] if p["type"] == "forecast"]
    forecast_set = set(forecast)
    null_allowed = {row["id"] for row in doc["rows"] if row.get("allowNull")}
    values: dict[str, Any] = {}
    pinned: set[str] = set()
    issues: list[Issue] = []
    tainted: set[str] = set()
    nulls: list[str] = []
    period: str | None = None

    def name(row_id: str, period_id: str | None) -> str:
        return row_id if period_id is None else f"{row_id}@{period_id}"

    for row in doc["rows"]:
        row_id = row["id"]
        over = overrides.get(row_id)
        if row.get("isScalar"):
            pin = _number(over)
            if pin is not None:
                pinned.add(row_id)
            values[row_id] = pin if pin is not None else _number(row.get("scalarValue"))
            continue
        given = row.get("values") or {}
        cells = {}
        for period_id in period_ids:
            pin = _number(over.get(period_id)) if isinstance(over, Mapping) else None
            if pin is not None:
                pinned.add(name(row_id, period_id))
            cells[period_id] = pin if pin is not None else _number(given.get(period_id))
        values[row_id] = cells

    def read(row_id: str, period_id: str | None) -> float | None:
        value = values[row_id] if period_id is None else values[row_id][period_id]
        if value is None:
            nulls.append(name(row_id, period_id))
        return value

    def lagged(node: Node) -> str | None:
        at = period_index[period] - node[2]
        return period_ids[at] if at >= 0 else None

    def cell_of(node: Node) -> str | None:
        kind = node[0]
        if kind == "cell":
            return name(node[1], period)
        if kind == "scalar":
            return node[1]
        if kind == "val":
            return name(node[1], node[2])
        if kind == "lag":
            source = lagged(node)
            return None if source is None else name(node[1], source)
        return None

    def shown(cell: str) -> str:
        row_id, _, period_id = cell.partition("@")
        value = values[row_id][period_id] if period_id else values[row_id]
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

    def series(row_id: str) -> list[float] | None:
        cells = [read(row_id, period_id) for period_id in forecast]
        return None if any(cell is None for cell in cells) else cells

    def ev(node: Node) -> float | None:
        op = node[0]
        if op == "num":
            return node[1]
        if op == "cell":
            return read(node[1], period)
        if op == "scalar":
            return read(node[1], None)
        if op == "val":
            return read(node[1], node[2])
        if op == "lag":
            source = lagged(node)
            if source is None:
                nulls.append(f"{name(node[1], period)} の {node[2]} 期前（最初の期より前）")
                return None
            return read(node[1], source)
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
        if op == "total":
            cells = series(node[1])
            return None if cells is None else _fold("sum", cells)
        rate = ev(node[1])
        cells = series(node[2])
        if rate is None or cells is None:
            return None
        discount = 1.0
        present = 0.0
        for cell in cells:
            discount = discount * (1 + rate)
            if discount == 0:
                raise _Stop(DIV_ZERO, "0 で割った。npv の割引係数 (1 + rate) が 0")
            present = present + cell / discount
        return _finite(present, "npv")

    for step in plan["steps"]:
        period = step["period"]
        must_compute = period is None or period in forecast_set
        for row_id in step["rows"]:
            cell = name(row_id, period)
            if cell in pinned:
                continue
            del nulls[:]
            try:
                value = ev(plan["formulas"][row_id])
            except _Stop as stop:
                message = f"{cell} の数式: {stop.detail}"
                if must_compute:
                    issues.append(error(stop.code, message, row_id, period))
                    tainted.add(cell)
                else:
                    issues.append(warning(stop.code, message, row_id, period))
                continue
            if value is None:
                if any(cause in tainted for cause in nulls):
                    tainted.add(cell)
                elif must_compute and row_id not in null_allowed:
                    causes = ", ".join(dict.fromkeys(nulls))
                    issues.append(error(NULL_FORECAST, f"{cell} の数式が null になった。null だった参照: {causes}", row_id, period))
                    tainted.add(cell)
                continue
            if period is None:
                values[row_id] = value + 0.0
            else:
                values[row_id][period] = value + 0.0

    for row in doc["rows"]:
        if row["kind"] != "check":
            continue
        row_id = row["id"]
        tolerance = _number(row.get("tolerance"))
        tolerance = DEFAULT_TOLERANCE if tolerance is None else tolerance
        for period_id in [None] if row.get("isScalar") else period_ids:
            value = values[row_id] if period_id is None else values[row_id][period_id]
            if value is not None and abs(value) > tolerance:
                issues.append(error(
                    CHECK_FAILED,
                    f"{name(row_id, period_id)} のチェックが外れた。値 {js_number(value)} の絶対値が許容 {js_number(tolerance)} を超える",
                    row_id, period_id,
                ))
    if doc.get("valuation"):
        issues.extend(warning(*args) for args in plan["dateWarnings"])
        issues.extend(_valuation_warnings(doc["valuation"], values, forecast))
    return values, issues


def terminal_share(valuation: Mapping[str, Any], values: Mapping[str, Any]) -> float | None:
    tv = valuation.get("terminalPvRowId")
    if not tv:
        return None
    pv, ev = values[tv], values[valuation["enterpriseValueRowId"]]
    if pv is None or ev is None or ev <= 0:
        return None
    share = pv / ev
    return share if math.isfinite(share * 100) else None


def _valuation_warnings(v: dict[str, Any], values: dict[str, Any], forecast: list[str]) -> list[Issue]:
    issues = []
    flow = v.get("firstFlow")
    if flow:
        row, period = flow["rowId"], flow["periodId"]
        actual = values[row][period]
        full = flow.get("fullYearRowId")
        if actual is None:
            issues.append(warning(FLOW_MISSING, "初回 CF が空。対象期間と参照先を確認する", row, period))
        elif full:
            annual, ytd = values[full][period], values[flow["ytdRowId"]]
            if annual is None or ytd is None:
                issues.append(warning(FLOW_MISSING, "通期 CF または累計実績が空。残期間を照合できない", row, period))
            elif abs(actual - (annual - ytd)) > DEFAULT_TOLERANCE:
                issues.append(warning(FLOW_MISMATCH, f"初回 CF {js_number(actual)} が通期 {js_number(annual)} − 累計実績 "
                                      f"{js_number(ytd)} と合わない（百万円）。定義と対象期間を確認する", row, period))

    share = terminal_share(v, values)
    if share is not None and share > 0.9:
        scaled = share * 1000
        shown = f"約 {js_number(math.floor(scaled + 0.5) / 10)}%" if math.isfinite(scaled) else "90% 超"
        issues.append(warning(HIGH_TERMINAL_SHARE, f"継続価値の比率は {shown}（90% 超）。最終期の持続性を確認する",
                              v["terminalPvRowId"]))
    price = v.get("priceRowId")
    if price and values[price] is not None and values[price] < 0:
        amount = values[price]
        rounded = amount if amount.is_integer() else _round(amount, 2)
        shown = f"{js_number(rounded)} 円" if rounded else "負（絶対値は 0.01 円未満）"
        issues.append(warning(NEGATIVE_PRICE, f"1株価値が {shown}。純負債と下振れ前提を確認する", price))
    cash = v.get("cashRowId")
    if cash:
        for period in forecast:
            balance = values[cash][period]
            if balance is not None and balance < 0:
                issues.append(warning(NEGATIVE_CASH, f"{period} の現金が {js_number(balance)} 百万円。資金調達と希薄化を確認する",
                                      cash, period))
                break
    return issues
