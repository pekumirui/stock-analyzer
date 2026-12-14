from __future__ import annotations

import pytest

from app.fin_model import check_model, evaluate_model
from tests.fin_model.sample_model import row, sample_doc, tiny_doc


def _value(formula):
    result = check_model(tiny_doc([row("out", formula)]))
    assert result.saveable, result.issues
    return result.computed["quarters"]["out"]["2027-2Q"]


@pytest.mark.parametrize(("formula", "expected"), [
    ("1 + 2 * 3", 7),
    ("(1 + 2) * 3", 9),
    ("10 - 4 - 3", 3),
    ("8 / 4 / 2", 1),
    ("-2 ^ 2", -4),
    ("2 ^ 3 ^ 2", 512),
    ("2 ^ -1", 0.5),
    ("0 ^ 0", 1),
    ("--3", 3),
    ("1.5e2 + .5", 150.5),
    ("3 < 4", 1),
    ("4 <= 4", 1),
    ("3 > 4", 0),
    ("4 >= 5", 0),
    ("2 == 2", 1),
    ("2 != 2", 0),
    ("1 + 1 == 2", 1),
    ("sum(1, 2, 3.5)", 6.5),
    ("min(3, -1, 2)", -1),
    ("max(3, -1, 2)", 3),
    ("abs(-2.5)", 2.5),
    ("and(1, 2, -1)", 1),
    ("and(1, 0)", 0),
    ("or(0, 0)", 0),
    ("or(0, 3)", 1),
    ("not(0)", 1),
    ("not(7)", 0),
    ("if(2 > 1, 10, 20)", 10),
    ("if(0, 10, 20)", 20),
    ("coalesce(5, 6)", 5),
])
def test_operators_and_functions(formula: str, expected: float):
    assert _value(formula) == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("round(2.5)", 3),
    ("round(-2.5)", -3),
    ("round(0.5)", 1),
    ("round(0.4999)", 0),
    ("round(1.005, 2)", 1.01),
    ("round(2.675, 2)", 2.68),
    ("round(-2.675, 2)", -2.68),
    ("round(1234.5678, 1)", 1234.6),
    ("round(1234.5, -2)", 1200),
    ("round(1250, -2)", 1300),
    ("round(-1250, -2)", -1300),
    ("round(1e16)", 1e16),
    ("round(4503599627370497)", 4503599627370497),
    ("round(-0.2)", 0),
    ("round(0.49999999999999994)", 0),
    ("round(-0.49999999999999994)", 0),
    ("round(1234.5, -1)", 1230),
    ("round(-1234.5, -1)", -1230),
    ("round(0.285, 2)", 0.29),
    ("round(1.5e-7, 7)", 2e-7),
    ("round(5e-324, 2)", 0),
    ("round(5e14, -15)", 1e15),
    ("round(4.9999999999999994e14, -15)", 0),
])
def test_round_sends_halves_away_from_zero_like_excel(formula: str, expected: float):
    assert _value(formula) == expected


@pytest.mark.parametrize("formula", [
    "", "   ", "1 +", "(1 + 2", "1 + 2)", "x x", "1 $ 2", "nope(1)", '"F1"', 'x + "F1"', "sum()", "sum(1,)", "abs(1, 2)",
    "if(1, 2)", "if(1, 2, 3, 4)", "coalesce(1)", "prev(1)", "prev(x + 1)", "prev(x, 1)", "lag(x)", "lag(x, 0)", "lag(x, 1.5)",
    "lag(x, -1)", "lag(x, x)", "val(x, F1)", "val(x)", "round(x, 1.5)", "round(x, 16)", "round(x, x)", "npv(0.1)", 'market("cashM")', 'market(price)', 'yoy(x, 1)',
    "npv(0.1, 1)", "last(1)", "total()", "1 < 2 < 3", "sum", "sum + 1", "1e999", "x = 1", "x'",
    "(" * 41 + "1" + ")" * 41, "-" * 41 + "1", "+".join(["1"] * 201),
])
def test_malformed_formula_is_a_syntax_error(formula: str):
    result = check_model(tiny_doc([row("x"), row("out", formula)]))
    assert result.model is None
    assert [(i.level, i.code, i.row_id) for i in result.issues] == [("error", "SYNTAX", "out")]
    assert result.issues[0].message.startswith("行 out の数式: ")


def test_long_flat_formula_stays_within_the_depth_limit():
    assert _value("+".join(["1"] * 200)) == 200
    assert _value("sum(" + ",".join(["1"] * 900) + ")") == 900


def test_missing_references_and_invalid_period():
    doc = tiny_doc([row("a", 'missing + val(unknown, "FY27")')])
    assert [i.code for i in check_model(doc).issues] == ["UNKNOWN_ROW", "UNKNOWN_ROW", "UNKNOWN_PERIOD"]


def test_market_and_lazy_functions():
    assert _value('market("price") + market("netShares") + market("netCashM")') == 1001000
    assert _value('coalesce(val(net_sales, "2027-3Q"), 1 / 0)') == 100
    assert _value('if(1, 5, 1 / 0)') == 5


def test_cell_dag_handles_future_and_previous_quarters_and_value_breaks():
    doc = tiny_doc([row("last_q", 'val(balance, "2027-4Q")'), row("balance", "prev(balance) + 3", values={"2027-1Q": 2})])
    result = check_model(doc)
    assert result.saveable
    values = result.computed["quarters"]
    assert list(values["balance"].values()) == [2, 5, 8, 11]
    assert list(values["last_q"].values()) == [11] * 4
    doc = tiny_doc([row("a", "b * 2", values={"FY27": 40}), row("b", "a + 1")])
    assert check_model(doc).computed["annuals"]["FY27"]["b"] == 44
    doc["rows"][0]["values"]["2027-2Q"] = None
    result = check_model(doc)
    assert result.issues[0].code == "CYCLE"
    assert "a@2027-2Q" in result.issues[0].message and "b@2027-2Q" in result.issues[0].message


@pytest.mark.parametrize("rows", [
    [row("a", "b"), row("b", "a")],
    [row("a", 'val(b, "2027-3Q")'), row("b", "prev(a)")],
    [row("a", "b", agg="formula", values={"FY27": 1}), row("b", "a", agg="formula")],
])
def test_cycles(rows):
    result = check_model(tiny_doc(rows))
    assert result.model is None and result.issues[0].code == "CYCLE"


def test_null_handling_and_arithmetic_errors():
    doc = tiny_doc([row("empty"), row("maybe", "empty", allowNull=True), row("strict", "maybe + 1"),
                    row("lazy", "coalesce(empty, 1)"), row("bad", "1 / (lazy - 1)", allowNull=True),
                    row("overflow", "1e308 * 2")])
    result = check_model(doc)
    assert not result.saveable and result.model
    assert [i.code for i in result.issues if i.level == "warning"] == ["NOT_FINITE", "DIV_ZERO"]
    nulls = [i for i in result.issues if i.code == "NULL_FORECAST"]
    assert len(nulls) == 3 and all(i.row_id == "strict" and "maybe@" in i.message for i in nulls)
    assert all("lazy - 1" in i.message and " = 1" in i.message for i in result.issues if i.code == "DIV_ZERO")
    assert {i.code for i in result.issues if i.level == "error"} == {"DIV_ZERO", "NULL_FORECAST", "NOT_FINITE"}


@pytest.mark.parametrize(("key", "formula", "warn"), [
    ("net_sales", "prev(net_sales) * 1.1", True),
    ("net_sales", "yoy(net_sales) * (1 + price)", True),
    ("net_sales", "lag(net_sales, 2) / price - 3", True),
    ("net_sales", "prev(net_sales) * price + cost", False),
    ("net_sales", "prev(net_sales) * driver", False),
    ("net_sales", "staff * price", False),
    ("gross_profit", "net_sales * 0.3", True),
    ("sga", "price * gross_profit", True),
    ("operating_income", "net_sales * price", True),
    ("operating_income", "net_sales * driver", False),
    ("operating_income", "net_sales * price - cost", False),
    ("net_income", "net_sales * 0.5", False),
])
def test_ruler_patterns(key, formula, warn):
    doc = sample_doc()
    doc["rows"].append(row("driver", "price + 1"))
    doc["plAnchors"]["gross_profit"] = {"formula": "net_sales - cost", "basis": "原価控除"}
    doc["plAnchors"][key] = {"formula": formula, "basis": "仮定"}
    result = check_model(doc)
    assert result.model
    assert [(i.level, i.row_id) for i in result.issues if i.code == "RULER_FORMULA"] == ([("warning", key)] if warn else [])


def test_scenarios_are_checked_and_pin_cells_before_formulas():
    doc = sample_doc()
    doc["scenarios"][0]["overrides"] = {"staff": {"2027-2Q": 0}}
    result = check_model(doc)
    assert not result.saveable
    assert [(i.code, i.scenario_id) for i in result.issues] == [("DIV_ZERO", "slow")]
    moved = evaluate_model(result.model, scenario_id="slow", overrides={"margin": {"2027-2Q": 0.1}})
    assert not moved.issues
    assert moved.computed["quarters"]["margin"]["2027-2Q"] == 0.1
    with pytest.raises(KeyError):
        evaluate_model(result.model, scenario_id="missing")
