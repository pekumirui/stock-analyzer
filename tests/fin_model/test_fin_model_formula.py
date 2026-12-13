from __future__ import annotations

import json
from typing import Any

import pytest

from app.fin_model import ModelCheck, Facts, check_model, evaluate_model
from tests.fin_model.sample_model import tiny_doc

FORECAST = ["F1", "F2", "F3"]


def _check(*rows: dict[str, Any], **extra: Any) -> ModelCheck:
    return check_model(tiny_doc(list(rows), **extra), Facts())


def _codes(result: ModelCheck) -> list[tuple[str, str | None, str | None]]:
    return [(i.code, i.row_id, i.period_id) for i in result.issues]


def _scalar(formula: str, *rows: dict[str, Any]) -> float | None:
    result = _check(*rows, {"id": "out", "isScalar": True, "formula": formula})
    assert result.computed is not None, [i.message for i in result.issues]
    return result.computed["out"]


def _input(row_id: str, **values: float | None) -> dict[str, Any]:
    return {"id": row_id, "values": values}


def _const(row_id: str, value: float) -> dict[str, Any]:
    return {"id": row_id, "isScalar": True, "scalarValue": value}


def test_cell_takes_override_then_given_value_then_formula_then_null():
    result = _check({"id": "x", "formula": "10", "values": {"A1": 1, "F1": 5}})
    assert result.saveable
    assert result.computed["x"] == {"A1": 1, "A2": None, "F1": 5, "F2": 10, "F3": 10}
    moved = evaluate_model(result.model, overrides={"x": {"A2": 3, "F1": 7, "F3": 8}})
    assert moved.values["x"] == {"A1": 1, "A2": 3, "F1": 7, "F2": 10, "F3": 8}
    assert moved.issues == ()


def test_formula_reaches_actual_periods_only_when_asked():
    result = _check({"id": "x", "formula": "10", "applyFormulaToActuals": True, "values": {"A1": 1}})
    assert result.computed["x"] == {"A1": 1, "A2": 10, "F1": 10, "F2": 10, "F3": 10}


def test_scalar_row_takes_override_then_scalar_value_then_formula():
    result = _check(_const("pinned", 4), {"id": "pinned_formula", "isScalar": True, "scalarValue": 9, "formula": "pinned * 2"},
                    {"id": "free", "isScalar": True, "formula": "pinned * 2"}, {"id": "empty", "isScalar": True})
    assert result.saveable
    assert [result.computed[k] for k in ("pinned", "pinned_formula", "free", "empty")] == [4, 9, 8, None]
    moved = evaluate_model(result.model, overrides={"pinned": 5, "free": 1})
    assert [moved.values[k] for k in ("pinned", "pinned_formula", "free")] == [5, 9, 1]


def test_period_formula_reads_scalar_rows_and_same_period_cells():
    result = _check(_const("rate", 0.5), _input("base", F1=10, F2=20, F3=30), {"id": "x", "formula": "base * rate + 1"})
    assert result.computed["x"] == {"A1": None, "A2": None, "F1": 6, "F2": 11, "F3": 16}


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
    assert _scalar(formula) == expected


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
    assert _scalar(formula) == expected


def test_prev_lag_val_last_total_read_other_periods():
    result = _check(
        {"id": "x", "values": {"A1": 1, "A2": 2, "F1": 4, "F2": 8, "F3": 16}},
        {"id": "p", "formula": "prev(x)", "applyFormulaToActuals": True},
        {"id": "l", "formula": "lag(x, 2)", "applyFormulaToActuals": True},
        {"id": "v", "formula": 'val(x, "A2") + x'},
        {"id": "last_x", "isScalar": True, "formula": "last(x)"},
        {"id": "total_x", "isScalar": True, "formula": "total(x)"},
        {"id": "ending", "formula": "last(x) - x"},
    )
    assert result.saveable, [i.message for i in result.issues]
    assert result.computed["p"] == {"A1": None, "A2": 1, "F1": 2, "F2": 4, "F3": 8}
    assert result.computed["l"] == {"A1": None, "A2": None, "F1": 1, "F2": 2, "F3": 4}
    assert result.computed["v"] == {"A1": None, "A2": None, "F1": 6, "F2": 10, "F3": 18}
    assert result.computed["last_x"] == 16
    assert result.computed["total_x"] == 28
    assert result.computed["ending"]["F1"] == 12


def test_running_balance_on_previous_period_is_not_a_cycle():
    result = _check(_input("flow", F1=10, F2=20, F3=30), {"id": "cash", "values": {"A2": 100}, "formula": "prev(cash) + flow"})
    assert result.saveable
    assert result.computed["cash"] == {"A1": None, "A2": 100, "F1": 110, "F2": 130, "F3": 160}


def test_npv_discounts_forecast_periods_only_from_the_first_forecast():
    rows = [{"id": "cf", "values": {"A1": 999, "A2": 999, "F1": 110, "F2": 121, "F3": 133.1}}, _const("rate", 0.1)]
    assert _scalar("npv(rate, cf)", *rows) == pytest.approx(300, abs=1e-9)
    assert _scalar("npv(0, cf)", *rows) == pytest.approx(364.1)
    assert _scalar("npv(rate, cf)", *rows) == 110 / 1.1 + 121 / (1.1 * 1.1) + 133.1 / (1.1 * 1.1 * 1.1)


def test_null_spreads_through_operators_comparisons_and_functions():
    hole = _input("hole", A2=1)
    for formula in ("hole + 1", "1 - hole", "hole * 0", "0 / hole", "hole ^ 2", "-hole", "hole < 1", "hole == hole",
                    "sum(1, hole)", "min(1, hole)", "max(hole, 1)", "abs(hole)", "round(hole)", "and(0, hole)", "or(1, hole)",
                    "not(hole)", "if(hole, 1, 2)", "coalesce(hole, hole)", "prev(hole) + lag(hole, 2)"):
        result = _check(hole, {"id": "x", "formula": formula})
        assert result.computed["x"]["F2"] is None, formula
    for formula in ('val(hole, "F1")', "last(hole)", "total(hole)", "npv(0.1, hole)", "npv(hole_rate, full)"):
        result = _check(hole, _input("full", F1=1, F2=1, F3=1), {"id": "hole_rate", "isScalar": True},
                        {"id": "x", "isScalar": True, "formula": formula})
        assert result.computed["x"] is None, formula


def test_coalesce_and_the_unchosen_branch_of_if_stop_null():
    hole = _input("hole")
    result = _check(hole, {"id": "c", "formula": "coalesce(hole, 7)"}, {"id": "kept", "formula": "if(1, 5, hole)"},
                    {"id": "other", "formula": "if(0, hole, 6)"}, {"id": "safe", "formula": "if(hole_or_zero != 0, 1 / hole_or_zero, 0)"},
                    {"id": "hole_or_zero", "formula": "coalesce(hole, 0)"})
    assert result.saveable, [i.message for i in result.issues]
    assert [result.computed[k]["F1"] for k in ("c", "kept", "other", "safe")] == [7, 5, 6, 0]


def test_null_formula_cell_is_fine_in_actual_periods_and_an_error_in_forecast():
    growth = {"id": "growth", "formula": "x / prev(x) - 1", "applyFormulaToActuals": True}
    fine = _check({"id": "x", "values": {"A1": 10, "A2": 11, "F1": 12, "F2": 13, "F3": 14}}, growth)
    assert fine.saveable
    assert fine.computed["growth"]["A1"] is None

    broken = _check({"id": "x", "values": {"A1": 10, "A2": 11, "F1": 12, "F3": 14}}, growth)
    assert not broken.saveable
    assert _codes(broken) == [("NULL_FORECAST", "growth", "F2"), ("NULL_FORECAST", "growth", "F3")]
    issue = broken.issues[0]
    assert issue.level == "error"
    assert "growth@F2" in issue.message and "x@F2" in issue.message


def test_null_scalar_formula_is_an_error_that_names_every_null_reference():
    result = _check(_input("x", F1=1, F3=3), {"id": "rate", "isScalar": True},
                    {"id": "out", "isScalar": True, "formula": "npv(rate, x)"})
    assert _codes(result) == [("NULL_FORECAST", "out", None)]
    assert "null だった参照: rate, x@F2" in result.issues[0].message


def test_only_the_first_null_cell_is_reported_and_cells_fed_by_it_stay_quiet():
    result = _check(_input("x", F1=1, F3=3), {"id": "a", "formula": "x * 2"}, {"id": "b", "formula": "a + 1"},
                    {"id": "c", "formula": "coalesce(prev(c), 0) + b"}, {"id": "s", "isScalar": True, "formula": "total(c)"})
    assert _codes(result) == [("NULL_FORECAST", "a", "F2")]
    assert result.computed["b"] == {"A1": None, "A2": None, "F1": 3, "F2": None, "F3": 7}
    assert result.computed["c"] == {"A1": None, "A2": None, "F1": 3, "F2": None, "F3": 7}
    assert result.computed["s"] is None


def test_allow_null_row_may_stay_null_in_forecast_but_rows_that_read_it_may_not():
    backlog = {"id": "backlog", "formula": "prev(backlog) + orders - sales", "values": {"A2": 100}, "allowNull": True}
    result = _check(_input("orders", A2=50, F1=80), _input("sales", A1=40, A2=60, F1=70, F2=75, F3=80), backlog,
                    {"id": "kept", "isScalar": True, "allowNull": True, "formula": 'val(backlog, "F2")'})
    assert result.saveable, [i.message for i in result.issues]
    assert result.issues == ()
    assert result.computed["backlog"] == {"A1": None, "A2": 100, "F1": 110, "F2": None, "F3": None}
    assert result.computed["kept"] is None

    readers = _check(_input("orders", F1=80), _input("sales", F1=70, F2=75, F3=80), backlog,
                     {"id": "cover", "formula": "backlog / sales"}, {"id": "after_cover", "formula": "cover * 2"},
                     {"id": "kept", "isScalar": True, "allowNull": True, "formula": 'val(backlog, "F3")'},
                     {"id": "after_kept", "isScalar": True, "formula": "kept + 1"})
    assert not readers.saveable
    assert sorted(_codes(readers), key=str) == [("NULL_FORECAST", "after_kept", None), ("NULL_FORECAST", "cover", "F2"),
                                                ("NULL_FORECAST", "cover", "F3")]
    messages = {(i.row_id, i.period_id): i.message for i in readers.issues}
    assert "backlog@F2" in messages[("cover", "F2")]
    assert "kept" in messages[("after_kept", None)]
    assert readers.computed["after_cover"] == {"A1": None, "A2": None, "F1": 110 / 70 * 2, "F2": None, "F3": None}


def test_allow_null_does_not_hide_division_by_zero_or_non_finite_results():
    result = _check(_input("d", F1=0, F2=1, F3=1e-320), {"id": "q", "formula": "1e300 / d", "allowNull": True})
    assert _codes(result) == [("DIV_ZERO", "q", "F1"), ("NOT_FINITE", "q", "F3")]
    assert all(i.level == "error" for i in result.issues)


def test_lag_before_the_first_period_is_null_and_named():
    result = _check({"id": "x", "formula": "lag(x, 9) + 1"})
    assert _codes(result)[0] == ("NULL_FORECAST", "x", "F1")
    assert "x@F1 の 9 期前（最初の期より前）" in result.issues[0].message


def test_division_by_zero_nulls_the_cell_reports_it_and_keeps_going():
    result = _check(_input("d", A2=0, F1=0, F2=2, F3=0), {"id": "q", "formula": "10 / d", "applyFormulaToActuals": True},
                    {"id": "after", "formula": "q + 1"}, {"id": "nested", "formula": "1 / (d - d)"},
                    {"id": "free", "formula": "1 + 1"})
    assert result.model is not None and not result.saveable
    assert result.computed["q"] == {"A1": None, "A2": None, "F1": None, "F2": 5, "F3": None}
    assert result.computed["after"]["F2"] == 6 and result.computed["after"]["F1"] is None
    assert result.computed["free"]["F3"] == 2
    codes = _codes(result)
    assert [c for c in codes if c[1] == "q"] == [("DIV_ZERO", "q", "A2"), ("DIV_ZERO", "q", "F1"), ("DIV_ZERO", "q", "F3")]
    assert not [c for c in codes if c[1] == "after"]
    messages = {(i.row_id, i.period_id): i.message for i in result.issues}
    assert "分母 d@F1 が 0" in messages[("q", "F1")]
    assert messages[("nested", "F2")] == "nested@F2 の数式: 0 で割った。分母 d - d が 0（d@F2 = 2）"


def test_division_by_an_expression_names_the_expression_and_the_values_it_read():
    result = _check(_const("wacc", 0.03), _const("g", 0.03), _input("fcf", F1=1, F2=2, F3=3),
                    {"id": "tv", "isScalar": True, "formula": "last(fcf) * (1 + g) / (wacc - g)"},
                    {"id": "per", "formula": "fcf / (prev(fcf) - val(fcf, \"F1\") * 2 + g - 0.03)"})
    messages = {(i.row_id, i.period_id): i.message for i in result.issues}
    assert messages[("tv", None)] == "tv の数式: 0 で割った。分母 wacc - g が 0（wacc = 0.03、g = 0.03）"
    assert messages[("per", "F3")] == ("per@F3 の数式: 0 で割った。分母 prev(fcf) - val(fcf, \"F1\") * 2 + g - 0.03 が 0"
                                       "（fcf@F2 = 2、fcf@F1 = 1、g = 0.03）")


@pytest.mark.parametrize("formula", [
    "a - (b - c)", "(a - b) - c", "a / (b * c)", "-(a + b) ^ 2", "(-a) ^ 2", "a ^ -b", "(a ^ b) ^ c", "a ^ b ^ c",
    "(a < b) == (b < c)", "-(-a)", "if(a > 1, sum(a, b, -c), round(a * 2, -1))", "coalesce(prev(a), lag(b, 2)) / abs(c)",
    "npv(a / 2, b) + total(c) - not(a) * nforecast()", 'val(a, "F2") + last(b)', "1e21 * 0.000001 + 1.5",
])
def test_formula_text_reads_back_to_the_same_tree(formula: str):
    from app.fin_model.evaluate import formula_text

    rows = [_input("a", F1=1), _input("b", F1=2), _input("c", F1=3)]
    first = _check(*rows, {"id": "x", "formula": formula})
    assert first.model is not None, [i.message for i in first.issues]
    tree = first.model.plan["formulas"]["x"]
    again = _check(*rows, {"id": "x", "formula": formula_text(tree)})
    assert again.model.plan["formulas"]["x"] == tree, formula_text(tree)


def test_nforecast_is_the_number_of_forecast_periods_in_scalar_and_period_formulas():
    result = _check(_const("wacc", 0.1), _input("fcf", F1=10, F2=10, F3=10),
                    {"id": "n", "isScalar": True, "formula": "nforecast()"},
                    {"id": "pv_last", "isScalar": True, "formula": "last(fcf) / (1 + wacc) ^ nforecast()"},
                    {"id": "per_period", "formula": "fcf / nforecast()"})
    assert result.saveable, [i.message for i in result.issues]
    assert result.computed["n"] == 3
    assert result.computed["pv_last"] == pytest.approx(10 / 1.1 ** 3)
    assert result.computed["per_period"]["F2"] == pytest.approx(10 / 3)
    wider = _check({"id": "n", "isScalar": True, "formula": "nforecast()"}, periods=[("A1", "actual"), *((f"F{i}", "forecast") for i in range(1, 6))])
    assert wider.computed["n"] == 5


@pytest.mark.parametrize("formula", ["nforecast", "nforecast(1)", "nforecast(fcf)"])
def test_nforecast_takes_no_arguments(formula: str):
    result = _check(_input("fcf", F1=1), {"id": "x", "formula": formula})
    assert _codes(result) == [("SYNTAX", "x", None)]
    assert "nforecast()" in result.issues[0].message


def test_division_by_zero_and_non_finite_in_actual_periods_are_warnings_and_the_model_saves():
    result = _check(_input("d", A1=0, A2=4, F1=2, F2=2, F3=2), _input("big", A2=1e300, F1=1, F2=1, F3=1),
                    {"id": "q", "formula": "10 / d", "applyFormulaToActuals": True},
                    {"id": "huge", "formula": "big * big", "applyFormulaToActuals": True})
    assert result.saveable, [i.message for i in result.issues]
    assert [(i.level, i.code, i.row_id, i.period_id) for i in result.issues] == [
        ("warning", "DIV_ZERO", "q", "A1"), ("warning", "NOT_FINITE", "huge", "A2")]
    assert result.computed["q"] == {"A1": None, "A2": 2.5, "F1": 5, "F2": 5, "F3": 5}
    assert result.computed["huge"]["A2"] is None


def test_forecast_cell_fed_by_a_warned_actual_cell_is_still_a_null_forecast_error():
    result = _check(_input("d", A1=1, A2=0, F1=2, F2=2, F3=2),
                    {"id": "q", "formula": "10 / d", "applyFormulaToActuals": True},
                    {"id": "relay", "formula": "q * 2", "applyFormulaToActuals": True},
                    {"id": "growth", "formula": "prev(relay) + 1"},
                    {"id": "terminal", "isScalar": True, "formula": 'val(q, "A2") + 1'})
    assert not result.saveable
    assert sorted((i.level, i.code, i.row_id, i.period_id or "") for i in result.issues) == [
        ("error", "NULL_FORECAST", "growth", "F1"), ("error", "NULL_FORECAST", "terminal", ""),
        ("warning", "DIV_ZERO", "q", "A2")]
    messages = {(i.row_id, i.period_id): i.message for i in result.issues}
    assert "relay@A2" in messages[("growth", "F1")]
    assert "q@A2" in messages[("terminal", None)]
    assert result.computed["growth"] == {"A1": None, "A2": None, "F1": None, "F2": 11, "F3": 11}


def test_division_by_zero_inside_npv_and_previous_period_names_the_cause():
    result = _check(_input("x", A2=0, F1=1, F2=1, F3=1), {"id": "g", "formula": "x / prev(x)"},
                    {"id": "pv", "isScalar": True, "formula": "npv(0 - 1, x)"},
                    {"id": "by_scalar", "isScalar": True, "formula": "1 / zero"}, _const("zero", 0),
                    {"id": "by_val", "isScalar": True, "formula": '1 / val(x, "A2")'})
    messages = {(i.code, i.row_id, i.period_id): i.message for i in result.issues}
    assert "分母 x@A2 が 0" in messages[("DIV_ZERO", "g", "F1")]
    assert "npv の割引係数" in messages[("DIV_ZERO", "pv", None)]
    assert "分母 zero が 0" in messages[("DIV_ZERO", "by_scalar", None)]
    assert "分母 x@A2 が 0" in messages[("DIV_ZERO", "by_val", None)]


@pytest.mark.parametrize("formula", ["10 ^ 400", "(0 - 8) ^ 0.5", "1e308 * 10", "1e308 + 1e308", "0 ^ -1", "sum(1e308, 1e308)",
                                     "round(1e300, 15)", "0 ^ -0.5", "2 ^ 0.5 ^ -2000"])
def test_non_finite_result_nulls_the_cell_and_reports_it(formula: str):
    result = _check({"id": "out", "isScalar": True, "formula": formula}, {"id": "next", "isScalar": True, "formula": "out + 1"})
    assert _codes(result) == [("NOT_FINITE", "out", None)]
    assert result.computed == {"out": None, "next": None}


def test_fractional_power_matches_math_pow():
    assert _scalar("2 ^ 0.5") == pytest.approx(2 ** 0.5, rel=1e-15)
    assert _scalar("(32 / 2) ^ (1 / 4) - 1") == pytest.approx(1.0, rel=1e-12)


@pytest.mark.parametrize(("rows", "expected"), [
    ([{"id": "s", "isScalar": True, "formula": "x + 1"}], "s"),
    ([{"id": "s", "isScalar": True, "formula": "prev(x)"}], "s"),
    ([{"id": "s", "isScalar": True, "formula": "lag(x, 2)"}], "s"),
    ([{"id": "s", "isScalar": True, "formula": "sum(1, if(1, x, 2))"}], "s"),
    ([{"id": "p", "formula": "prev(k)"}], "p"),
    ([{"id": "p", "formula": 'val(k, "F1")'}], "p"),
    ([{"id": "p", "formula": "last(k)"}], "p"),
    ([{"id": "p", "formula": "total(k) + npv(0.1, k)"}], "p"),
])
def test_scalar_rows_cannot_read_a_period_and_period_functions_cannot_read_scalars(rows: list[dict[str, Any]], expected: str):
    result = _check(_input("x", F1=1, F2=2, F3=3), _const("k", 2), *rows)
    assert result.model is None
    assert {(c, r) for c, r, _ in _codes(result)} == {("SCALAR_CONTEXT", expected)}


def test_scalar_formula_reads_scalars_and_pinned_periods():
    result = _check(_input("x", F1=1, F2=2, F3=3), _const("k", 2),
                    {"id": "s", "isScalar": True, "formula": 'k * val(x, "F2") + last(x) + total(x) + npv(0, x)'},
                    {"id": "p", "formula": "x * s"})
    assert result.saveable, [i.message for i in result.issues]
    assert result.computed["s"] == 4 + 3 + 6 + 6
    assert result.computed["p"]["F3"] == 57


@pytest.mark.parametrize(("rows", "route"), [
    ([{"id": "a", "formula": "b + 1"}, {"id": "b", "formula": "a * 2"}], "a@F1 → b@F1 → a@F1"),
    ([{"id": "a", "formula": "a + 1"}], "a@F1 → a@F1"),
    ([{"id": "a", "formula": "if(1, 1, b)"}, {"id": "b", "formula": "a"}], "a@F1 → b@F1 → a@F1"),
    ([{"id": "flow", "formula": "pv * 0.1"}, {"id": "pv", "isScalar": True, "formula": "npv(0.1, flow)"}],
     "pv → flow@F1 → pv"),
    ([{"id": "s", "isScalar": True, "formula": "t + 1"}, {"id": "t", "isScalar": True, "formula": "s"}], "s → t → s"),
    ([{"id": "a", "formula": 'val(a, "F3") + 1'}], "a@F3 → a@F3"),
])
def test_cycle_is_an_error_with_its_route_and_is_reported_once(rows: list[dict[str, Any]], route: str):
    result = _check(*rows)
    assert result.model is None and result.computed is None
    cycles = [i for i in result.issues if i.code == "CYCLE"]
    assert len(cycles) == 1
    assert route in cycles[0].message


def test_separate_cycles_are_all_reported():
    result = _check({"id": "a", "formula": "b"}, {"id": "b", "formula": "a"}, {"id": "c", "formula": "d"},
                    {"id": "d", "formula": "c"}, {"id": "after", "formula": "a + c"})
    assert [(i.code, i.row_id) for i in result.issues] == [("CYCLE", "a"), ("CYCLE", "c")]


def test_given_values_break_a_cycle_because_dependencies_are_per_cell():
    result = _check({"id": "a", "formula": "b + 1"}, {"id": "b", "formula": "a * 2", "values": {"F1": 1, "F2": 2, "F3": 3}})
    assert result.saveable
    assert result.computed["a"]["F3"] == 4


@pytest.mark.parametrize("formula", [
    "", "   ", "1 +", "(1 + 2", "1 + 2)", "x x", "1 $ 2", "nope(1)", '"F1"', 'x + "F1"', "sum()", "sum(1,)", "abs(1, 2)",
    "if(1, 2)", "if(1, 2, 3, 4)", "coalesce(1)", "prev(1)", "prev(x + 1)", "prev(x, 1)", "lag(x)", "lag(x, 0)", "lag(x, 1.5)",
    "lag(x, -1)", "lag(x, x)", "val(x, F1)", "val(x)", "round(x, 1.5)", "round(x, 16)", "round(x, x)", "npv(0.1)",
    "npv(0.1, 1)", "last(1)", "total()", "1 < 2 < 3", "sum", "sum + 1", "1e999", "x = 1", "x'",
    "(" * 41 + "1" + ")" * 41, "-" * 41 + "1", "+".join(["1"] * 201),
])
def test_malformed_formula_is_a_syntax_error(formula: str):
    result = _check(_input("x", F1=1), {"id": "out", "formula": formula})
    assert result.model is None
    assert [(i.level, i.code, i.row_id) for i in result.issues] == [("error", "SYNTAX", "out")]
    assert result.issues[0].message.startswith("行 out の数式: ")


def test_long_flat_formula_stays_within_the_depth_limit():
    assert _scalar("+".join(["1"] * 200)) == 200
    assert _scalar("sum(" + ",".join(["1"] * 900) + ")") == 900


def test_unknown_rows_and_periods_in_formulas_are_all_named():
    result = _check(_input("x", F1=1), {"id": "a", "formula": "ghost + prev(phantom) + x"},
                    {"id": "b", "formula": 'val(x, "FY99") + last(spirit)'})
    assert result.model is None
    assert [(i.code, i.row_id, i.period_id) for i in result.issues] == [
        ("UNKNOWN_ROW", "a", None), ("UNKNOWN_ROW", "a", None), ("UNKNOWN_PERIOD", "b", "FY99"), ("UNKNOWN_ROW", "b", None)]
    assert "ghost" in result.issues[0].message and "phantom" in result.issues[1].message
    assert "FY99" in result.issues[2].message and "spirit" in result.issues[3].message


def test_every_broken_row_is_reported_in_one_pass():
    result = _check(_input("x", F1=1), _const("k", 1), {"id": "a", "formula": "1 +"}, {"id": "b", "formula": "ghost"},
                    {"id": "c", "formula": "prev(k)"}, {"id": "d", "formula": "e"}, {"id": "e", "formula": "d"})
    assert [(i.code, i.row_id) for i in result.issues] == [
        ("SYNTAX", "a"), ("UNKNOWN_ROW", "b"), ("SCALAR_CONTEXT", "c"), ("CYCLE", "d")]


def test_check_row_fails_beyond_its_tolerance_in_actual_and_forecast_periods():
    result = _check({"id": "gap", "values": {"A1": 1, "A2": -1.5, "F1": 0.5, "F2": 2, "F3": -1}},
                    {"id": "balance", "kind": "check", "formula": "gap", "applyFormulaToActuals": True},
                    {"id": "tight", "kind": "check", "formula": "gap", "tolerance": 0.4},
                    {"id": "loose", "kind": "check", "formula": "gap", "applyFormulaToActuals": True, "tolerance": 5},
                    {"id": "whole", "kind": "check", "isScalar": True, "formula": "total(gap)", "tolerance": 0})
    assert result.model is not None and not result.saveable
    assert _codes(result) == [
        ("CHECK_FAILED", "balance", "A2"), ("CHECK_FAILED", "balance", "F2"),
        ("CHECK_FAILED", "tight", "F1"), ("CHECK_FAILED", "tight", "F2"), ("CHECK_FAILED", "tight", "F3"),
        ("CHECK_FAILED", "whole", None)]
    assert all(i.level == "error" for i in result.issues)
    assert "balance@A2" in result.issues[0].message and "値 -1.5" in result.issues[0].message and "許容 1 " in result.issues[0].message
    assert "許容 0.4 " in result.issues[2].message


def test_check_row_within_tolerance_is_saveable():
    result = _check({"id": "gap", "values": {"F1": 0.5, "F2": -1, "F3": 0}}, {"id": "balance", "kind": "check", "formula": "gap"})
    assert result.saveable and result.issues == ()


SCENARIO_ROWS = [
    _input("growth", F1=0.1, F2=0.1, F3=0.1),
    _const("k", 2),
    {"id": "sales", "values": {"A2": 100}, "formula": "prev(sales) * (1 + growth)"},
    {"id": "scaled", "formula": "sales * k"},
    {"id": "inverse", "isScalar": True, "formula": "1 / k"},
]


def _scenarios(*scenarios: dict[str, Any]) -> ModelCheck:
    return _check(*SCENARIO_ROWS, scenarios=[{"label": s["id"], **s} for s in scenarios])


def test_scenario_overrides_scalar_and_period_cells():
    result = _scenarios({"id": "base", "overrides": {}}, {"id": "bull", "overrides": {"growth": {"F1": 0.5}, "k": 4}})
    assert result.saveable, [i.message for i in result.issues]
    assert result.computed["sales"]["F1"] == pytest.approx(110)
    bull = evaluate_model(result.model, scenario_id="bull")
    assert bull.issues == ()
    assert bull.values["sales"]["F1"] == 150
    assert bull.values["sales"]["F2"] == pytest.approx(165)
    assert bull.values["scaled"]["F1"] == 600
    assert bull.values["inverse"] == 0.25
    assert evaluate_model(result.model, scenario_id="base").values == result.computed


def test_overrides_layer_on_top_of_a_scenario_and_can_pin_formula_cells():
    result = _scenarios({"id": "bull", "overrides": {"growth": {"F1": 0.5, "F2": 0.5}, "k": 4}})
    moved = evaluate_model(result.model, scenario_id="bull", overrides={"growth": {"F2": 0}, "sales": {"F3": 1}})
    assert moved.values["growth"] == {"A1": None, "A2": None, "F1": 0.5, "F2": 0, "F3": 0.1}
    assert moved.values["sales"] == {"A1": None, "A2": 100, "F1": 150, "F2": 150, "F3": 1}
    assert moved.values["scaled"]["F3"] == 4


def test_scenario_that_breaks_the_calculation_blocks_saving_and_carries_its_id():
    result = _scenarios({"id": "ok", "overrides": {"k": 3}}, {"id": "zero", "overrides": {"k": 0}})
    assert result.model is not None and not result.saveable
    assert [(i.code, i.row_id, i.scenario_id) for i in result.issues] == [("DIV_ZERO", "inverse", "zero")]
    assert evaluate_model(result.model, scenario_id="zero").issues[0].scenario_id == "zero"


def test_error_already_in_the_base_case_is_not_repeated_for_each_scenario():
    result = _check(*SCENARIO_ROWS, {"id": "bad", "isScalar": True, "formula": "1 / 0"},
                    scenarios=[{"id": "a", "label": "a", "overrides": {}}, {"id": "b", "label": "b", "overrides": {"k": 0}}])
    assert [(i.code, i.row_id, i.scenario_id) for i in result.issues] == [
        ("DIV_ZERO", "bad", None), ("DIV_ZERO", "inverse", "b")]


def test_unknown_scenario_id_raises_key_error():
    result = _scenarios({"id": "base", "overrides": {}})
    with pytest.raises(KeyError):
        evaluate_model(result.model, scenario_id="ghost")


def test_bad_ad_hoc_overrides_are_reported_and_left_out():
    result = _scenarios()
    moved = evaluate_model(result.model, overrides={
        "ghost": 1, "k": {"F1": 1}, "growth": 3, "scaled": {"F1": True},
        "sales": {"FY99": 1, "A1": 10 ** 400, "F1": "x", "F2": float("nan"), "F3": 5}})
    assert sorted((i.level, i.code, i.row_id, i.period_id) for i in moved.issues) == [
        ("error", "SCHEMA", "growth", None), ("error", "SCHEMA", "k", None), ("error", "SCHEMA", "sales", "A1"),
        ("error", "SCHEMA", "sales", "F1"), ("error", "SCHEMA", "sales", "F2"), ("error", "SCHEMA", "scaled", "F1"),
        ("error", "UNKNOWN_PERIOD", "sales", "FY99"), ("error", "UNKNOWN_ROW", "ghost", None)]
    assert moved.values["sales"]["F3"] == 5 and moved.values["sales"]["F1"] == pytest.approx(110)
    assert moved.values["k"] == 2


def test_plan_holds_one_tree_per_formula_row_and_every_computed_cell_once_in_order():
    result = _check(*SCENARIO_ROWS, {"id": "late", "formula": "scaled + inverse", "applyFormulaToActuals": True,
                                     "values": {"F2": 0}})
    plan = result.model.plan
    assert set(plan) == {"formulas", "steps", "dateWarnings"}
    assert plan["dateWarnings"] == []
    assert set(plan["formulas"]) == {"sales", "scaled", "inverse", "late"}
    assert plan["formulas"]["sales"] == ["*", ["lag", "sales", 1], ["+", ["num", 1.0], ["cell", "growth"]]]
    assert plan["steps"] == [
        {"period": None, "rows": ["inverse"]},
        {"period": "A1", "rows": ["late"]},
        {"period": "A2", "rows": ["late"]},
        {"period": "F1", "rows": ["sales", "scaled", "late"]},
        {"period": "F2", "rows": ["sales", "scaled"]},
        {"period": "F3", "rows": ["sales", "scaled", "late"]},
    ]
    assert json.loads(json.dumps(plan)) == plan
