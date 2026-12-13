from __future__ import annotations

import json
import math
import random
import re
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.fin_model import Model, Facts, check_model, evaluate_model
from app.fin_model.evaluate import js_number
from tests.fin_model.sample_model import PERIODS, sample_doc, tiny_doc

ROOT = Path(__file__).resolve().parents[2]
TINY_PERIODS = ["A1", "A2", "F1", "F2", "F3"]

_NODE = r"""
const {modelEvaluate} = require(process.argv[1]);
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const results = input.cases.map(c => modelEvaluate(input.models[c.model].doc, input.models[c.model].plan, c.overrides));
console.log(JSON.stringify({results, numbers: input.numbers.map(String)}));
"""

Case = tuple[int, dict[str, Any]]


def _node(models: list[Model], cases: list[Case], numbers: list[float] | None = None) -> dict[str, Any]:
    payload = {"models": [{"doc": m.doc, "plan": m.plan} for m in models],
               "cases": [{"model": i, "overrides": overrides} for i, overrides in cases], "numbers": numbers or []}
    out = subprocess.run(["node", "-e", _NODE, str(ROOT / "static/js/stock-model-eval.js")],
                         input=json.dumps(payload), check=True, capture_output=True, text=True)
    return json.loads(out.stdout, parse_int=float)


def _python(model: Model, overrides: dict[str, Any]) -> dict[str, Any]:
    evaluated = evaluate_model(model, overrides=overrides)
    return {"values": evaluated.values, "issues": [issue.to_dict() for issue in evaluated.issues]}


def _assert_same(models: list[Model], cases: list[Case]) -> list[dict[str, Any]]:
    browser = _node(models, cases)["results"]
    assert len(browser) == len(cases)
    for (i, overrides), theirs in zip(cases, browser):
        ours = _python(models[i], overrides)
        where = f"model {i} overrides {overrides}"
        assert ours["issues"] == theirs["issues"], where
        assert _differences(ours["values"], theirs["values"]) == [], where
    return browser


def _differences(ours: dict[str, Any], theirs: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    assert list(ours) == list(theirs)
    out = []
    for row_id, mine in ours.items():
        yours = theirs[row_id]
        if isinstance(mine, dict):
            assert list(mine) == list(yours)
            out += [(f"{row_id}@{p}", mine[p], yours[p]) for p in mine if mine[p] != yours[p]]
        elif mine != yours:
            out.append((row_id, mine, yours))
    return out


def _model(doc: dict[str, Any], facts: Facts = Facts()) -> Model:
    result = check_model(doc, facts)
    assert result.model is not None, [issue.message for issue in result.issues]
    return result.model


def _sample_overrides() -> list[dict[str, Any]]:
    doc = sample_doc()
    grid = doc["sensitivity"]
    overrides = [{}] + [scenario["overrides"] for scenario in doc["scenarios"]]
    overrides += [{"wacc": w, "terminal_growth": g} for w in grid["rowParam"]["values"] for g in grid["colParam"]["values"]]
    overrides += [
        {"wacc": 0.02},
        {"wacc": -1},
        {"shares_outstanding": 0},
        {"cash": {"FY28E": 0}},
        {"revenue": {"FY27E": 0, "FY28E": 0}},
        {"revenue": {"FY26": 0}},
        {"ufcf": {"FY29E": 1e308}, "terminal_growth": 0.07},
        {"enterprise_value": 5000, "bs_balance_check": {"FY25": 3}},
        {"tax_rate": 0.35, "op_margin": {"FY27E": -0.1}},
    ]
    rng = random.Random(802)  # nosec B311
    rows = {row["id"]: row for row in doc["rows"]}
    for _ in range(40):
        picked = {}
        for row_id in rng.sample(sorted(rows), rng.randint(1, 5)):
            if rows[row_id].get("isScalar"):
                picked[row_id] = round(rng.uniform(-0.5, 2), 4)
            else:
                picked[row_id] = {p: round(rng.uniform(-500, 2000), 3) for p in rng.sample(PERIODS, rng.randint(1, 3))}
        overrides.append(picked)
    return overrides


def test_sample_model_matches_under_scenarios_sensitivity_and_slider_overrides():
    model = _model(sample_doc())
    results = _assert_same([model], [(0, overrides) for overrides in _sample_overrides()])
    assert results[0]["issues"] == []
    assert results[0]["values"]["share_price"] == pytest.approx(237.42860082, abs=1e-7)
    assert {issue["code"] for result in results for issue in result["issues"]} >= {"DIV_ZERO", "CHECK_FAILED", "NOT_FINITE"}


def test_scenario_evaluation_equals_browser_run_with_the_scenario_overrides():
    model = _model(sample_doc())
    scenarios = model.doc["scenarios"]
    browser = _node([model], [(0, scenario["overrides"]) for scenario in scenarios])["results"]
    for scenario, theirs in zip(scenarios, browser):
        assert evaluate_model(model, scenario_id=scenario["id"]).values == theirs["values"]


EVERY_FEATURE_ROWS: list[dict[str, Any]] = [
    {"id": "a", "values": {"A1": 3, "A2": -4.5, "F1": 2.5, "F2": 0, "F3": 7.25}},
    {"id": "hole", "values": {"F1": 1}},
    {"id": "k", "isScalar": True, "scalarValue": 0.07},
    {"id": "z", "isScalar": True, "scalarValue": 0},
    {"id": "unset", "isScalar": True},
    {"id": "ratio", "formula": "a / prev(a)", "applyFormulaToActuals": True},
    {"id": "after_ratio", "formula": "ratio + 1", "applyFormulaToActuals": True},
    {"id": "rounded", "formula": "round(a * 1.005, 2) + round(a, -1) + round(-a) + round(a / 3, 4)", "applyFormulaToActuals": True},
    {"id": "extremes", "formula": "min(a, k, 1) + max(a, prev(a)) - abs(a)"},
    {"id": "branch", "formula": "if(a > 2, a ^ 2, coalesce(hole, -1))", "applyFormulaToActuals": True},
    {"id": "flags", "applyFormulaToActuals": True,
     "formula": "and(a, 1) + or(z, a) * 2 + not(a) * 4 + (a <= 2.5) * 8 + (a != 0) * 16 + (a == 0) * 32 + (a >= 7) * 64 + (a < 0) * 128"},
    {"id": "windows", "formula": 'lag(a, 2) - val(a, "A1") + last(a) + total(a) + npv(k, a)'},
    {"id": "powers", "formula": "a ^ 3 - a ^ -2 + (-a) ^ 2 + 2 ^ 10 ^ 0", "applyFormulaToActuals": True},
    {"id": "with_hole", "formula": "hole + a"},
    {"id": "maybe", "formula": "hole * 2 + prev(a)", "allowNull": True},
    {"id": "after_maybe", "formula": "maybe + 1"},
    {"id": "maybe_scalar", "isScalar": True, "formula": 'val(hole, "F3") * 2', "allowNull": True},
    {"id": "after_maybe_scalar", "isScalar": True, "formula": "maybe_scalar + 1"},
    {"id": "summed_hole", "formula": "sum(hole, 1)"},
    {"id": "patched", "formula": "coalesce(hole, a) * 2 + coalesce(prev(hole), 0)"},
    {"id": "too_big", "formula": "1e200 * a * 1e200"},
    {"id": "running", "formula": "coalesce(prev(running), 0) + a", "applyFormulaToActuals": True},
    {"id": "pinned_mid", "formula": "prev(pinned_mid) * 2", "values": {"A2": 1, "F2": 100}},
    {"id": "average", "isScalar": True, "formula": "npv(k, a) / total(a)"},
    {"id": "by_zero", "isScalar": True, "formula": "last(a) / z"},
    {"id": "after_zero", "isScalar": True, "formula": "by_zero * 2"},
    {"id": "from_hole", "isScalar": True, "formula": 'val(hole, "F2") + 1'},
    {"id": "from_unset", "isScalar": True, "formula": "unset * 2 + npv(unset, a)"},
    {"id": "flat_rate", "isScalar": True, "formula": "npv(0 - 1, a)"},
    {"id": "scaled", "formula": "a * average"},
    {"id": "band", "kind": "check", "formula": "a - 2.5", "applyFormulaToActuals": True, "tolerance": 0.3},
    {"id": "sum_check", "kind": "check", "isScalar": True, "formula": "total(a) - 9"},
    {"id": "spread", "isScalar": True, "formula": "last(a) / (k - z * nforecast() - 0.07)"},
    {"id": "nested_zero", "formula": "a / (-(prev(a) - lag(a, 2) ^ 2) + if(a > 3, k, 0) * nforecast())", "applyFormulaToActuals": True},
]
EVERY_FEATURE_OVERRIDES: list[dict[str, Any]] = [
    {},
    {"a": {"F2": 1.5}},
    {"a": {"A1": 0, "A2": 0}},
    {"z": 2, "k": -1},
    {"k": -2, "unset": 0.5},
    {"hole": {"F2": 3, "F3": -2}, "a": {"A1": 0}},
    {"ratio": {"F3": 9}, "by_zero": 4, "running": {"A1": -1, "F1": 0.125}},
    {"a": {"F1": 1e-7, "F2": 123456789012345680000, "F3": -0.000001234}},
    {"a": {"F1": 2.675, "F2": -2.675, "F3": 1.005}, "band": {"F1": 0.30000000000000004}},
    {"sum_check": 1.0000001, "pinned_mid": {"F1": -3}},
]


def test_every_function_null_and_error_path_matches():
    model = _model(tiny_doc(EVERY_FEATURE_ROWS))
    results = _assert_same([model], [(0, overrides) for overrides in EVERY_FEATURE_OVERRIDES])
    assert {issue["code"] for issue in results[0]["issues"]} == {"DIV_ZERO", "NOT_FINITE", "NULL_FORECAST", "CHECK_FAILED"}
    spread = next(issue["message"] for issue in results[0]["issues"] if issue["rowId"] == "spread")
    assert spread == "spread の数式: 0 で割った。分母 k - z * 3 - 0.07 が 0（k = 0.07、z = 0）"


NUMBERS = ["0", "1", "2", "3", "0.5", "10", "0.1", "100", "1e3", "2.675", "1.005", "0.07", "12345.678", "1e-4"]
CELLS = [0, 0, 1, -1, 2, 0.5, 100, -3.25, 0.001, 12345.678, 0.1, 2.5, 1e9]
EXPONENTS = ["2", "3", "-1", "0", "-2", "1", "4", "0.5", "1.5", "-0.5", "0.3", "(1 / 3)", "2.25"]


def _random_formula(rng: random.Random, depth: int, earlier: list[str], scalars: list[str], in_scalar: bool, own: str | None) -> str:
    def sub() -> str:
        return _random_formula(rng, depth - 1, earlier, scalars, in_scalar, own)

    leaves = [lambda: rng.choice(NUMBERS), lambda: "nforecast()"]
    if scalars:
        leaves.append(lambda: rng.choice(scalars))
    if earlier:
        leaves += [lambda: f'val({rng.choice(earlier)}, "{rng.choice(TINY_PERIODS)}")', lambda: f"last({rng.choice(earlier)})",
                   lambda: f"total({rng.choice(earlier)})"]
        if not in_scalar:
            leaves += [lambda: rng.choice(earlier)] * 3
    if not in_scalar:
        lagged = [*earlier, own] if own else earlier
        if lagged:
            leaves += [lambda: f"prev({rng.choice(lagged)})", lambda: f"lag({rng.choice(lagged)}, {rng.randint(1, 3)})"]
    if depth <= 0 or rng.random() < 0.25:
        return rng.choice(leaves)()
    shapes = [
        lambda: f"({sub()} {rng.choice(['+', '-', '*', '/', '+', '-', '*'])} {sub()})",
        lambda: f"({sub()} {rng.choice(['<', '<=', '>', '>=', '==', '!='])} {sub()})",
        lambda: f"({sub()}) ^ {rng.choice(EXPONENTS)}",
        lambda: f"-{sub()}",
        lambda: f"{rng.choice(['sum', 'min', 'max', 'and', 'or'])}({', '.join(sub() for _ in range(rng.randint(1, 3)))})",
        lambda: f"{rng.choice(['abs', 'not', 'round'])}({sub()})",
        lambda: f"round({sub()}, {rng.randint(-2, 3)})",
        lambda: f"if({sub()}, {sub()}, {sub()})",
        lambda: f"coalesce({sub()}, {sub()})",
    ]
    if earlier:
        shapes.append(lambda: f"npv({sub()}, {rng.choice(earlier)})")
    return rng.choice(shapes)()


def _random_doc(rng: random.Random, first: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    rows: list[dict[str, Any]] = list(first)
    period_rows: list[str] = [row["id"] for row in first]
    scalar_rows: list[str] = []
    for i in range(rng.randint(6, 14)):
        row: dict[str, Any] = {"id": f"r{i}"}
        scalar = rng.random() < 0.3
        if scalar:
            row["isScalar"] = True
        if i >= 2 and rng.random() < 0.7:
            row["formula"] = _random_formula(rng, 3, period_rows, scalar_rows, scalar, None if scalar else row["id"])
            if rng.random() < 0.2:
                row["allowNull"] = True
            if rng.random() < 0.2:
                row["kind"] = "check"
                if rng.random() < 0.5:
                    row["tolerance"] = rng.choice([0, 0.5, 10, 1000])
            if not scalar and rng.random() < 0.5:
                row["applyFormulaToActuals"] = True
            if not scalar and rng.random() < 0.4:
                row["values"] = {p: rng.choice(CELLS) for p in rng.sample(TINY_PERIODS, rng.randint(1, 2))}
        elif scalar:
            if rng.random() < 0.85:
                row["scalarValue"] = rng.choice(CELLS)
        else:
            row["values"] = {p: rng.choice([*CELLS, None]) for p in TINY_PERIODS if rng.random() < 0.85}
        rows.append(row)
        (scalar_rows if scalar else period_rows).append(row["id"])
    return tiny_doc(rows)


def _random_overrides(rng: random.Random, doc: dict[str, Any]) -> dict[str, Any]:
    picked: dict[str, Any] = {}
    for row in rng.sample(doc["rows"], rng.randint(1, 4)):
        if row.get("isScalar"):
            picked[row["id"]] = rng.choice(CELLS)
        else:
            picked[row["id"]] = {p: rng.choice(CELLS) for p in rng.sample(TINY_PERIODS, rng.randint(1, 3))}
    return picked


def test_random_models_and_overrides_match_cell_for_cell():
    rng = random.Random(20261212)  # nosec B311
    models = []
    cases: list[Case] = []
    for i in range(150):
        doc = _random_doc(rng)
        models.append(_model(doc))
        cases += [(i, {}), (i, _random_overrides(rng, doc)), (i, _random_overrides(rng, doc))]
    results = _assert_same(models, cases)
    seen = {issue["code"] for result in results for issue in result["issues"]}
    assert seen == {"DIV_ZERO", "NOT_FINITE", "NULL_FORECAST", "CHECK_FAILED"}
    assert {issue["level"] for result in results for issue in result["issues"]} == {"error", "warning"}
    computed = sum(1 for result in results for cell in _cells(result["values"]) if cell is not None)
    assert computed > 5000


def _null_formula_cells(doc: dict[str, Any], values: dict[str, Any], allow_null: bool) -> list[str]:
    forecast = [p["id"] for p in doc["periods"] if p["type"] == "forecast"]
    out = []
    for row in doc["rows"]:
        if "formula" not in row or bool(row.get("allowNull")) != allow_null:
            continue
        if row.get("isScalar"):
            out += [row["id"]] if values[row["id"]] is None else []
        else:
            out += [f"{row['id']}@{p}" for p in forecast if values[row["id"]][p] is None]
    return out


def test_random_models_never_leave_a_null_forecast_or_scalar_formula_without_an_error():
    rng = random.Random(20261213)  # nosec B311
    models = []
    docs = []
    cases: list[Case] = []
    for i in range(200):
        zeros = {"A1": rng.choice([0, 1]), "A2": 0, "F1": 2, "F2": rng.choice(CELLS), "F3": 3}
        doc = _random_doc(rng, ({"id": "zeros", "values": zeros},
                                {"id": "warned", "formula": rng.choice(["1 / zeros", "(0 - zeros) ^ 0.5 / zeros", "1e300 / zeros * 1e300"]),
                                 "applyFormulaToActuals": True}))
        docs.append(doc)
        models.append(_model(doc))
        cases += [(i, {}), (i, _random_overrides(rng, doc))]
    results = _assert_same(models, cases)
    only_warned = 0
    quiet_allowed = 0
    caught_readers = 0
    for (i, _), result in zip(cases, results):
        missing = _null_formula_cells(docs[i], result["values"], allow_null=False)
        errors = [issue["code"] for issue in result["issues"] if issue["level"] == "error"]
        assert not missing or errors, (docs[i], missing)
        lenient = {row["id"] for row in docs[i]["rows"] if row.get("allowNull")}
        assert not [issue for issue in result["issues"] if issue["code"] == "NULL_FORECAST" and issue["rowId"] in lenient]
        if missing and set(errors) == {"NULL_FORECAST"} and any(issue["level"] == "warning" for issue in result["issues"]):
            only_warned += 1
        quiet_allowed += bool(_null_formula_cells(docs[i], result["values"], allow_null=True))
        caught_readers += any(_null_causes(issue) & lenient for issue in result["issues"] if issue["code"] == "NULL_FORECAST")
    assert only_warned > 30
    assert quiet_allowed > 100
    assert caught_readers > 10


def _null_causes(issue: dict[str, Any]) -> set[str]:
    causes = issue["message"].split("null だった参照: ", 1)[1].split(", ")
    return {match.group(1) for match in map(re.compile(r"^([a-z][a-z0-9_]*)(@\S+)?$").match, causes) if match}


def _cells(values: dict[str, Any]) -> list[float | None]:
    out: list[float | None] = []
    for value in values.values():
        out += list(value.values()) if isinstance(value, dict) else [value]
    return out


def test_fractional_power_matches_bit_for_bit_and_reports_the_same_issues():
    rows = [{"id": "a", "values": {"A1": 2, "A2": 10, "F1": 0.3, "F2": -8, "F3": 0}},
            {"id": "root", "formula": "a ^ 0.5", "applyFormulaToActuals": True},
            {"id": "cagr", "formula": "(a / 0.1) ^ (1 / 3) - 1", "applyFormulaToActuals": True},
            {"id": "inverse_root", "formula": "a ^ -1.5", "applyFormulaToActuals": True}]
    model = _model(tiny_doc(rows))
    results = _assert_same([model], [(0, {})])
    assert {(i["code"], i["rowId"], i["periodId"]) for i in results[0]["issues"]} == {
        ("NOT_FINITE", "root", "F2"), ("NOT_FINITE", "cagr", "F2"), ("NOT_FINITE", "inverse_root", "F2"),
        ("NOT_FINITE", "inverse_root", "F3")}
    assert results[0]["values"]["cagr"]["A2"] == pytest.approx(100.0 ** (1 / 3) - 1, rel=1e-13)


def test_power_of_any_base_and_exponent_is_the_same_bit_in_python_and_browser():
    model = _model(tiny_doc([{"id": "b", "isScalar": True, "scalarValue": 2}, {"id": "e", "isScalar": True, "scalarValue": 0.5},
                             {"id": "p", "isScalar": True, "formula": "b ^ e"}]))
    rng = random.Random(1002)  # nosec B311
    pairs = [(1.08, 1 / 3), (1.5, 0.25), (10, 1 / 12), (2, 0.1), (1e-300, 0.5), (5e-324, 0.75), (1e300, 1.01),
             (1.7976931348623157e308, 0.999), (0.5, -1074.5), (2, 1023.9), (2, 1024.5), (0, 0.3), (0, -0.3), (-1, 0.5),
             (1, 1e300), (2, 2.0 ** 60), (1.0000001, 1e9 + 0.5), (7, -3), (-2, 5), (3, 0)]
    pairs += [(rng.uniform(0, 3), rng.uniform(-40, 40)) for _ in range(1500)]
    pairs += [(10 ** rng.uniform(-300, 300), rng.uniform(-2, 2)) for _ in range(1500)]
    cases: list[Case] = [(0, {"b": b, "e": e}) for b, e in pairs]
    browser = _node([model], cases)["results"]
    finite = 0
    for (b, e), theirs in zip(pairs, browser):
        ours = _python(model, {"b": b, "e": e})
        assert ours == theirs, (b, e)
        value = ours["values"]["p"]
        if value is not None and value != 0 and math.isfinite(b ** e):
            finite += 1
            assert value == pytest.approx(b ** e, rel=1e-12), (b, e)
    assert finite > 2500


ROUND_DIGITS = range(-6, 13)
EXCEL_ROUND = [(2.5, 0, 3), (-2.5, 0, -3), (1.005, 2, 1.01), (2.675, 2, 2.68), (0.49999999999999994, 0, 0), (1234.5, -1, 1230),
               (-1234.5, -1, -1230), (0.285, 2, 0.29), (1.5e-7, 7, 2e-7)]


def test_round_is_the_same_bit_in_python_and_browser_for_any_value_and_digits():
    rows = [{"id": "x", "isScalar": True, "scalarValue": 0}]
    rows += [{"id": f"r{i}", "isScalar": True, "formula": f"round(x, {digits})"} for i, digits in enumerate(ROUND_DIGITS)]
    model = _model(tiny_doc(rows))
    rng = random.Random(1005)  # nosec B311
    values = [x for x, _, _ in EXCEL_ROUND] + [5e-324, 1.7976931348623157e308, 2.0 ** 52 + 1, 0.5, 1.5, -0.5]
    values += [round(rng.uniform(-1e4, 1e4), rng.randint(0, 6)) + rng.choice([0, 0.5, 0.005]) for _ in range(800)]
    values += [rng.uniform(-1, 1) * 10 ** rng.randint(-12, 18) for _ in range(800)]
    cases: list[Case] = [(0, {"x": x}) for x in values]
    browser = _node([model], cases)["results"]
    for x, theirs in zip(values, browser):
        assert _python(model, {"x": x}) == theirs, x
    by_value = dict(zip(values, browser))
    for x, digits, expected in EXCEL_ROUND:
        assert by_value[x]["values"][f"r{ROUND_DIGITS.index(digits)}"] == expected, (x, digits)


def test_numbers_in_messages_are_written_the_way_the_browser_writes_them():
    rng = random.Random(7)  # nosec B311
    numbers = [0.0, 1.0, -1.0, 1.5, 100.0, 0.1, 0.30000000000000004, 1e21, 1e22, 1.5e21, 123456789012345680000.0, 1e-6, 1e-7,
               1.234e-6, 0.000001234, 5e-324, 1.7976931348623157e308, 2.0 ** 53, -2.5e-9, 12345.678, 1 / 3]
    while len(numbers) < 600:
        value = struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0]
        if value == value and abs(value) != float("inf"):
            numbers.append(value)
    numbers += [round(rng.uniform(-1e6, 1e6), rng.randint(0, 6)) for _ in range(300)]
    assert [js_number(n) for n in numbers] == _node([], [], numbers)["numbers"]


def test_browser_ignores_overrides_that_are_not_finite_numbers():
    model = _model(sample_doc())
    base = _python(model, {})
    odd = {"wacc": "0.2", "terminal_growth": None, "revenue": 5, "cash": {"FY27E": "x", "FY99": 1}, "ghost": 1, "constructor": 2}
    assert _node([model], [(0, odd)])["results"][0] == base


def test_server_facts_reach_the_browser_through_the_plan_and_warn_the_same():
    stale = sample_doc()
    stale["valuation"] = {"date": "2026-06-30", "cashDate": "2026-06-30", "priceRowId": "share_price"}
    models = [_model(sample_doc(), Facts(latest_bs_date="2026-09-30")), _model(stale, Facts(latest_bs_date="2026-09-30")),
              _model(stale, Facts())]
    results = _assert_same(models, [(0, {}), (1, {}), (1, {"share_price": -1}), (2, {})])
    assert [[issue["code"] for issue in result["issues"]] for result in results] == [
        ["VALUATION_MISSING"], ["STALE_BS"], ["STALE_BS", "NEGATIVE_PRICE"], []]
