from __future__ import annotations

import pytest

from app.fin_model import check_model, evaluate_model
from tests.fin_model.sample_model import ACTUALS, MARKET, sample_doc, tiny_doc


def test_backfit_uses_real_or_overridden_values_in_downstream_formulas_and_ignores_late_results():
    doc = sample_doc()
    doc["actualOverrides"] = {"2027-1Q": {"net_sales": {"value": 190, "reason": "組替値"}}}
    actuals = {"quarters": {**ACTUALS["quarters"], "2027-2Q": {"net_sales": 999}, "2026-4Q": {"eps": 0}}}
    result = check_model(doc, market=MARKET, actuals=actuals)
    assert result.saveable and not result.issues
    grid = result.computed["quarters"]
    assert grid["net_sales"]["2027-1Q"] == 190 and grid["net_sales"]["2027-2Q"] == 200
    assert grid["operating_income"]["2027-1Q"] == 35 and grid["eps"]["2026-4Q"] == 0
    assert result.computed["backfit"] == {"2027-1Q": {
        "net_sales": {"actual": 190, "modeled": 200, "diff": 10, "salesRatioDiff": 10 / 190},
        "operating_income": {"actual": 35, "modeled": 30, "diff": -5, "salesRatioDiff": -5 / 190},
        "net_income": {"actual": 26, "modeled": 26.25, "diff": 0.25, "salesRatioDiff": 0.25 / 190},
        "eps": {"actual": 13, "modeled": 13, "diff": 0, "salesRatioDiff": 0},
    }}


@pytest.mark.parametrize(("key", "actual", "modeled", "sales", "warn"), [
    ("eps", 10, 11, 0, False), ("eps", 0, -1.01, 0, True),
    ("eps", -20, -22, -100, False), ("eps", -20, -22.01, 100, True),
    ("net_income", 15, 5, 0, False), ("net_income", 15, 4.99, 0, True),
    ("net_income", 20, 0, -400, False), ("net_income", 20, -0.01, -400, True),
])
def test_backfit_thresholds(key, actual, modeled, sales, warn):
    doc = tiny_doc([])
    doc["plAnchors"][key]["formula"] = str(modeled)
    result = check_model(doc, actuals={"quarters": {"2027-1Q": {"net_sales": sales, key: actual}}})
    assert result.saveable
    fit = result.computed["backfit"]["2027-1Q"][key]
    assert fit["salesRatioDiff"] == ((modeled - actual) / abs(sales) if sales else None)
    assert [(i.level, i.code) for i in result.issues if i.row_id == key] == ([("warning", "BACKFIT_DRIFT")] if warn else [])


def test_valuations_and_scenario_recalculation():
    result = check_model(sample_doc(), market=MARKET, actuals=ACTUALS)
    values = result.computed["valuations"]
    assert values["FY27"] == {"per": 450 / 58, "evM": 800, "evEbit": 800 / 155, "guidanceDiff": {
        "net_sales": {"diff": -170, "pct": -170 / 950}, "operating_income": {"diff": -35, "pct": -35 / 190},
        "net_income": {"diff": -24, "pct": -24 / 140}, "eps": {"diff": -12, "pct": -12 / 70},
    }}
    assert values["FY28"] == {"per": 3, "evM": 800, "evEbit": 2, "guidanceDiff": None}
    scenario = evaluate_model(result.model, market=MARKET, actuals=ACTUALS, scenario_id="slow")
    assert scenario.computed["valuations"]["FY28"]["per"] == 4
    assert scenario.computed["valuations"]["FY27"]["guidanceDiff"]["net_sales"]["diff"] == -180


def test_negative_and_absent_valuation_inputs():
    doc = sample_doc()
    market = {"price": -1, "netShares": 1e6, "marketCapM": 0, "netCashM": -150}
    result = check_model(doc, market=market, actuals={"guidance": {"fy": "FY28", "eps": 0, "net_income": -50}})
    assert result.computed["valuations"]["FY28"] == {
        "per": None, "evM": 150, "evEbit": 150 / 400,
        "guidanceDiff": {"eps": {"diff": 300, "pct": None}, "net_income": {"diff": 350, "pct": 7}},
    }
    loss = evaluate_model(result.model, market=MARKET, overrides={"cost": {"FY28": 2000}})
    assert loss.computed["valuations"]["FY28"] == {"per": None, "evM": 800, "evEbit": None, "guidanceDiff": None}
    missing = evaluate_model(result.model, market={})
    assert missing.computed["valuations"]["FY28"] == dict.fromkeys(["per", "evM", "evEbit", "guidanceDiff"])
    assert any(i.code == "NULL_FORECAST" and i.row_id == "eps" for i in missing.issues)
    assert check_model(doc).computed["valuations"]["FY28"]["per"] == 1000 / 300
