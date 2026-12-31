from __future__ import annotations

import json
import math
import random
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.fin_model import Model, check_model, evaluate_model
from app.fin_model.evaluate import js_number
from tests.fin_model.sample_model import retarget, ACTUALS, MARKET, row, sample_doc, tiny_doc

ROOT = Path(__file__).resolve().parents[2]
PERIODS = [f"{year}-{n}Q" for year in (2027, 2028) for n in range(1, 5)]

_NODE = r"""
const {modelEvaluate} = require(process.argv[1]);
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const results = input.cases.map(c => modelEvaluate(input.models[c.model].doc, input.models[c.model].plan, c.overrides, c.market, c.actuals));
console.log(JSON.stringify({results, numbers: input.numbers.map(String)}));
"""


def _node(models, cases, numbers=None):
    payload = {"models": [{"doc": m.doc, "plan": m.plan} for m in models], "cases": cases, "numbers": numbers or []}
    out = subprocess.run(["node", "-e", _NODE, str(ROOT / "static/js/stock-model-eval.js")],
                         input=json.dumps(payload), check=True, capture_output=True, text=True)
    return json.loads(out.stdout, parse_int=float)


def _assert_same(models, cases):
    browser = _node(models, cases)["results"]
    for c, theirs in zip(cases, browser, strict=True):
        model = models[c["model"]]
        ours = evaluate_model(model, overrides=c.get("overrides"), market=c.get("market"), actuals=c.get("actuals"))
        assert [issue.to_dict() for issue in ours.issues] == theirs["issues"], c
        assert ours.computed == theirs["computed"], c
    return browser


def _model(doc: dict[str, Any]) -> Model:
    result = check_model(doc)
    assert result.model is not None, [issue.message for issue in result.issues]
    return result.model


def test_reference_names_and_division_details_in_messages():
    model = _model(tiny_doc([
        row("far", "lag(net_sales, 9007199254740993)"),
        row("large", values={"FY27": 1.2345678901234567e20}, agg="avg"),
        row("zero", '1 / (large - large + market("netCashM"))', agg="formula"),
    ]))
    results = _assert_same([model], [{"model": 0}])
    messages = [i["message"] for i in results[0]["issues"]]
    assert any("lag(net_sales, 9007199254740993)" in message for message in messages)
    assert any("large@FY27 = 123456789012345670000" in message for message in messages)


def test_scenarios_overrides_actual_quarters_and_valuations():
    doc = sample_doc()
    doc["actualOverrides"] = {"2027-1Q": {"net_sales": {"value": 220, "reason": "組替"}}}
    doc["plAnchors"]["sga"] = {"formula": "net_sales * 0.2", "basis": "売上比"}
    doc["rows"] += [
        row("flow", values={"FY28": 100, "2028-1Q": 0}),
        row("double", "flow * 2", allowNull=True),
        row("partial", values={"FY28": 100, "2028-2Q": None}),
        row("zero", values={"FY28": 0}),
        row("past", 'prev(cost) + yoy(cost) + lag(cost, 4) + val(cost, "2027-1Q")', agg="formula", allowNull=True),
        row("constructor", "coalesce(prev(constructor), 0) + 1", agg="formula"),
    ]
    model = _model(doc)
    cases = [{"model": 0, "market": MARKET, "actuals": ACTUALS, "overrides": pins} for pins in [
        {}, doc["scenarios"][0]["overrides"],
        {"cost": {"FY27": 550, "2027-3Q": 20}, "price": {"FY27": 1.8, "FY28": 0}},
        {"flow": {"FY28": 70}, "double": {"FY28": 100}, "partial": {"FY28": 4}, "zero": {"FY28": 13}},
        {"cost": {"2027-1Q": -1e-7, "2028-2Q": 1e308}, "staff": {"FY28": 2e307}},
        {"staff": {"FY27": None}, "price": 5, "net_sales": {"FY28": 42}, "cost": {"FY99": 7}},
    ]]
    cases += [{"model": 0, "market": m} for m in (None, {}, {"netShares": 0}, {"netShares": 1e8, "price": -1})]
    browser = _assert_same([model], cases)
    scenario = evaluate_model(model, scenario_id="slow", market=MARKET, actuals=ACTUALS)
    assert browser[1] == {"computed": scenario.computed, "issues": [i.to_dict() for i in scenario.issues]}
    assert {i["code"] for case in browser for i in case["issues"]} >= {
        "RULER_FORMULA", "DIV_ZERO", "NOT_FINITE", "NULL_FORECAST", "UNKNOWN_ROW", "UNKNOWN_PERIOD", "SCHEMA",
    }


NUMBERS = ["0", "1", "2", "3", "0.5", "10", "0.1", "100", "1e3", "2.675", "1.005", "0.07", "12345.678", "1e-4"]
CELLS = [0, 0, 1, -1, 2, 0.5, 100, -3.25, 0.001, 12345.678, 0.1, 2.5, 1e9]
EXPONENTS = ["2", "3", "-1", "0", "-2", "1", "4", "0.5", "1.5", "-0.5", "0.3", "(1 / 3)", "2.25"]


def _random_formula(rng, depth, earlier, own):
    def sub():
        return _random_formula(rng, depth - 1, earlier, own)

    leaves = [
        lambda: rng.choice(NUMBERS), lambda: rng.choice(earlier),
        lambda: f'val({rng.choice(earlier)}, "{rng.choice(PERIODS)}")',
        lambda: f"prev({rng.choice([*earlier, own])})", lambda: f"yoy({rng.choice(earlier)})",
        lambda: f"lag({rng.choice(earlier)}, {rng.randint(1, 5)})",
        lambda: rng.choice(['market("price")', 'market("netCashM")', 'market("netShares")']),
    ]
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
    return rng.choice(shapes)()


def test_random_models_and_overrides_match_cell_for_cell():
    rng = random.Random(820)  # nosec B311
    models, cases = [], []
    for i in range(150):
        doc = sample_doc()
        rows = doc["rows"]
        for j in range(10):
            key = f"r{j}"
            values = {p: rng.choice([*CELLS, None]) for p in rng.sample(PERIODS, 3)}
            if j < 3:
                rows.append(row(key, values=values, agg=rng.choice(["sum", "end", "avg"])))
            else:
                formula = _random_formula(rng, 3, [r["id"] for r in rows], key)
                rows.append(row(key, formula, values=values, agg=rng.choice(["sum", "formula"]), allowNull=rng.choice([True, False])))
        models.append(_model(doc))
        cases.append({"model": i})
        for _ in range(2):
            pins = {r["id"]: {p: rng.choice(CELLS) for p in rng.sample([*PERIODS, "FY27", "FY28"], 3)}
                    for r in rng.sample(rows, 4)}
            market = {**MARKET, "netCashM": rng.uniform(-100, 100), "price": rng.random() * 1e4}
            cases.append({"model": i, "overrides": pins, "actuals": ACTUALS, "market": market})
    browser = _assert_same(models, cases)
    seen = {issue["code"] for result in browser for issue in result["issues"]}
    assert seen >= {"DIV_ZERO", "NOT_FINITE", "NULL_FORECAST"}


def test_power_of_any_base_and_exponent_is_the_same_bit_in_python_and_browser():
    model = _model(tiny_doc([row("b"), row("e"), row("p", "b ^ e", allowNull=True)]))
    rng = random.Random(1002)  # nosec B311
    pairs = [(1.08, 1 / 3), (1.5, 0.25), (10, 1 / 12), (2, 0.1), (1e-300, 0.5), (5e-324, 0.75), (1e300, 1.01),
             (1.7976931348623157e308, 0.999), (0.5, -1074.5), (2, 1023.9), (2, 1024.5), (0, 0.3), (0, -0.3), (-1, 0.5),
             (1, 1e300), (2, 2.0 ** 60), (1.0000001, 1e9 + 0.5), (7, -3), (-2, 5), (3, 0)]
    pairs += [(rng.uniform(0, 3), rng.uniform(-40, 40)) for _ in range(1500)]
    pairs += [(10 ** rng.uniform(-300, 300), rng.uniform(-2, 2)) for _ in range(1500)]
    cases = [{"model": 0, "overrides": {"b": {"2027-2Q": b}, "e": {"2027-2Q": e}}} for b, e in pairs]
    browser = _assert_same([model], cases)
    finite = 0
    for (b, e), theirs in zip(pairs, browser, strict=True):
        value = theirs["computed"]["quarters"]["p"]["2027-2Q"]
        if value is not None and value != 0 and math.isfinite(b ** e):
            finite += 1
            assert value == pytest.approx(b ** e, rel=1e-12), (b, e)
    assert finite > 2500


ROUND_DIGITS = range(-6, 13)
EXCEL_ROUND = [(2.5, 0, 3), (-2.5, 0, -3), (1.005, 2, 1.01), (2.675, 2, 2.68), (0.49999999999999994, 0, 0), (1234.5, -1, 1230),
               (-1234.5, -1, -1230), (0.285, 2, 0.29), (1.5e-7, 7, 2e-7)]


def test_round_is_the_same_bit_in_python_and_browser_for_any_value_and_digits():
    rows = [row("x")]
    rows += [row(f"r{i}", f"round(x, {digits})", allowNull=True) for i, digits in enumerate(ROUND_DIGITS)]
    model = _model(tiny_doc(rows))
    rng = random.Random(1005)  # nosec B311
    values = [x for x, _, _ in EXCEL_ROUND] + [5e-324, 1.7976931348623157e308, 2.0 ** 52 + 1, 0.5, 1.5, -0.5]
    values += [round(rng.uniform(-1e4, 1e4), rng.randint(0, 6)) + rng.choice([0, 0.5, 0.005]) for _ in range(800)]
    values += [rng.uniform(-1, 1) * 10 ** rng.randint(-12, 18) for _ in range(800)]
    cases = [{"model": 0, "overrides": {"x": {"2027-2Q": x}}} for x in values]
    browser = _assert_same([model], cases)
    by_value = dict(zip(values, browser, strict=True))
    for x, digits, expected in EXCEL_ROUND:
        assert by_value[x]["computed"]["quarters"][f"r{ROUND_DIGITS.index(digits)}"]["2027-2Q"] == expected


def test_numbers_in_messages_are_written_the_way_the_browser_writes_them():
    rng = random.Random(7)  # nosec B311
    numbers = [0.0, 1.0, -1.0, 1.5, 100.0, 0.1, 0.30000000000000004, 1e21, 1e22, 1.5e21, 123456789012345680000.0, 1e-6, 1e-7,
               1.234e-6, 0.000001234, 5e-324, 1.7976931348623157e308, 2.0 ** 53, -2.5e-9, 12345.678, 1 / 3]
    while len(numbers) < 600:
        value = struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0]
        if math.isfinite(value):
            numbers.append(value)
    numbers += [round(rng.uniform(-1e6, 1e6), rng.randint(0, 6)) for _ in range(300)]
    assert [js_number(n) for n in numbers] == _node([], [], numbers)["numbers"]


def test_予想の飛びの警告は_Python_とブラウザで同じに出る():
    doc = tiny_doc([row("x", agg="avg", values={"FY27": 900})])
    doc["plAnchors"]["net_sales"]["formula"] = "x"
    doc["plAnchors"]["sga"] = {"formula": "x * 0.2", "basis": "販管費"}
    model = _model(doc)
    actuals = {"quarters": {"2027-1Q": {"net_sales": 1000, "sga": 200}}}
    cases = [{"model": 0, "actuals": actuals, "overrides": {"x": {"2027-2Q": value}}} for value in (100, 900, 5000)]
    cases += [{"model": 0, "actuals": None, "overrides": {"x": {"2027-2Q": 100}}}]
    browser = _assert_same([model], cases)
    jumps = [[(i["rowId"], i["periodId"]) for i in result["issues"] if i["code"] == "FORECAST_JUMP"] for result in browser]
    both = [("net_sales", "2027-2Q"), ("sga", "2027-2Q")]
    assert jumps == [both, [], both, []]


def test_実績期の_null_で空欄にした式の行と予想期の_null_はブラウザでも同じになる():
    doc = tiny_doc([
        row("visits", values={"2027-1Q": 90, "2027-2Q": 100, "FY27": 400}),
        row("sales", "visits * price", values={"2027-1Q": None, "2027-2Q": 130, "2027-4Q": None}),
        row("price", "sales / visits", agg="avg", values={"2027-1Q": None, "2027-3Q": 1.4, "2027-4Q": 1.5}),
    ])
    doc["horizon"]["actualThrough"] = "2027-2Q"
    retarget(doc, "2027-3Q")
    browser = _assert_same([_model(doc)], [{"model": 0}])
    assert browser[0]["computed"]["quarters"]["sales"] == {"2027-1Q": None, "2027-2Q": 130, "2027-3Q": 140, "2027-4Q": 150}
