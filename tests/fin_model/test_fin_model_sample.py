from __future__ import annotations

import pytest

from app.fin_model import Facts, check_model, evaluate_model
from tests.fin_model.sample_model import FORECAST, PERIODS, sample_doc

TAX_RATE = 0.30
DA_RATE = 0.10
CAPEX_RATIO = 0.06
NWC_RATIO = 0.15
SHARES = 10
NET_CASH = 158 - 200


def _price_by_hand(growth: list[float], margin: list[float], wacc: float, terminal_growth: float) -> float:
    revenue, ppe, nwc = 1000.0, 400.0, 150.0
    present = 0.0
    discount = 1.0
    ufcf = 0.0
    for g, m in zip(growth, margin):
        revenue = revenue * (1 + g)
        op_income = revenue * m
        da = ppe * DA_RATE
        capex = revenue * CAPEX_RATIO
        nwc_change = revenue * NWC_RATIO - nwc
        nwc = revenue * NWC_RATIO
        ppe = ppe + capex - da
        ufcf = op_income * (1 - TAX_RATE) + da - capex - nwc_change
        discount = discount * (1 + wacc)
        present += ufcf / discount
    terminal = ufcf * (1 + terminal_growth) / (wacc - terminal_growth)
    return (present + terminal / discount + NET_CASH) / SHARES


def test_balance_sheet_balances_in_every_period():
    result = check_model(sample_doc(), Facts())
    assert result.saveable
    values = result.computed
    for period in PERIODS:
        assert abs(values["bs_balance_check"][period]) < 1e-9
        assert values["total_assets"][period] == pytest.approx(values["total_liabilities_and_equity"][period], abs=1e-9)
    assert values["total_assets"]["FY26"] == 708
    assert values["total_assets"]["FY27E"] == pytest.approx(815.8)


def test_cash_flow_ties_to_the_change_in_cash():
    values = check_model(sample_doc(), Facts()).computed
    for before, after in zip(PERIODS[1:], PERIODS[2:]):
        assert values["cash"][after] - values["cash"][before] == pytest.approx(values["net_cash_change"][after])
    assert values["net_cash_change"]["FY26"] == 58
    assert values["cash"]["FY27E"] == pytest.approx(224.8)


def test_statements_follow_the_drivers():
    values = check_model(sample_doc(), Facts()).computed
    assert [values["revenue"][p] for p in FORECAST] == pytest.approx([1100, 1188, 1247.4])
    assert [values["op_income"][p] for p in FORECAST] == pytest.approx([220, 249.48, 274.428])
    assert [values["ufcf"][p] for p in FORECAST] == pytest.approx([113, 132.756, 153.8136])
    assert values["ufcf"]["FY26"] is None
    assert values["revenue_yoy"]["FY25"] is None
    assert values["revenue_yoy"]["FY26"] == pytest.approx(1 / 9)


def test_theoretical_share_price_matches_the_hand_calculation():
    values = check_model(sample_doc(), Facts()).computed
    assert values["pv_ufcf"] == pytest.approx(113 / 1.08 + 132.756 / 1.08 ** 2 + 153.8136 / 1.08 ** 3)
    assert values["pv_ufcf"] == pytest.approx(340.5486968, abs=1e-6)
    assert values["total_ufcf"] == pytest.approx(399.5696)
    assert values["terminal_value"] == pytest.approx(2614.8312)
    assert values["pv_terminal"] == pytest.approx(2075.7373114, abs=1e-6)
    assert values["enterprise_value"] == pytest.approx(2416.2860082, abs=1e-6)
    assert values["net_cash"] == NET_CASH
    assert values["equity_value"] == pytest.approx(2374.2860082, abs=1e-6)
    assert values["share_price"] == pytest.approx(237.42860082, abs=1e-7)
    assert values["share_price"] == pytest.approx(_price_by_hand([0.10, 0.08, 0.05], [0.20, 0.21, 0.22], 0.08, 0.02), rel=1e-12)


def test_scenarios_move_the_share_price_as_computed_by_hand():
    model = check_model(sample_doc(), Facts()).model
    prices = {s: evaluate_model(model, scenario_id=s).values["share_price"] for s in ("base", "bull", "bear")}
    assert prices["bull"] == pytest.approx(_price_by_hand([0.15, 0.12, 0.05], [0.20, 0.21, 0.22], 0.075, 0.02), rel=1e-12)
    assert prices["bear"] == pytest.approx(_price_by_hand([0.02, 0.0, -0.03], [0.20, 0.21, 0.18], 0.08, 0.02), rel=1e-12)
    assert prices["bear"] < prices["base"] < prices["bull"]
    for scenario in ("base", "bull", "bear"):
        evaluated = evaluate_model(model, scenario_id=scenario)
        assert evaluated.issues == ()
        assert all(abs(v) < 1e-9 for v in evaluated.values["bs_balance_check"].values())


def test_sensitivity_grid_is_one_evaluation_per_pair_of_scalar_overrides():
    doc = sample_doc()
    model = check_model(doc, Facts()).model
    grid = doc["sensitivity"]
    for wacc in grid["rowParam"]["values"]:
        for growth in grid["colParam"]["values"]:
            evaluated = evaluate_model(model, overrides={"wacc": wacc, "terminal_growth": growth})
            assert evaluated.issues == ()
            assert evaluated.values["share_price"] == pytest.approx(
                _price_by_hand([0.10, 0.08, 0.05], [0.20, 0.21, 0.22], wacc, growth), rel=1e-12)


def test_sensitivity_moves_a_scalar_row_that_has_a_formula_and_the_override_wins():
    doc = sample_doc()
    wacc = next(row for row in doc["rows"] if row["id"] == "wacc")
    del wacc["scalarValue"]
    wacc.update(kind="formula", formula="risk_free + beta * equity_premium")
    at = doc["rows"].index(wacc)
    doc["rows"][at:at] = [{"id": row_id, "label": row_id, "sectionId": "dcf", "kind": "input", "unit": "ratio", "isScalar": True,
                           "scalarValue": value} for row_id, value in (("risk_free", 0.02), ("beta", 1.2), ("equity_premium", 0.05))]
    result = check_model(doc, Facts())
    assert result.saveable, [i.message for i in result.issues]
    assert result.computed["wacc"] == pytest.approx(0.08, rel=1e-12)
    grid = doc["sensitivity"]
    assert grid["rowParam"]["rowId"] == "wacc"
    for given in grid["rowParam"]["values"]:
        for growth in grid["colParam"]["values"]:
            evaluated = evaluate_model(result.model, overrides={"wacc": given, "terminal_growth": growth})
            assert evaluated.issues == ()
            assert evaluated.values["wacc"] == given
            assert evaluated.values["share_price"] == pytest.approx(
                _price_by_hand([0.10, 0.08, 0.05], [0.20, 0.21, 0.22], given, growth), rel=1e-12)
    assert evaluate_model(result.model, overrides={"beta": 1.4}).values["wacc"] == pytest.approx(0.09, rel=1e-12)


def test_slider_that_breaks_the_model_reports_instead_of_raising():
    model = check_model(sample_doc(), Facts()).model
    evaluated = evaluate_model(model, overrides={"wacc": 0.02})
    assert [(i.code, i.row_id) for i in evaluated.issues] == [("DIV_ZERO", "terminal_value")]
    assert evaluated.values["share_price"] is None
    assert evaluated.values["pv_ufcf"] is not None
    unbalanced = evaluate_model(model, overrides={"cash": {"FY28E": 0}})
    assert [(i.code, i.row_id, i.period_id) for i in unbalanced.issues] == [
        ("CHECK_FAILED", "bs_balance_check", "FY28E"), ("CHECK_FAILED", "bs_balance_check", "FY29E")]
