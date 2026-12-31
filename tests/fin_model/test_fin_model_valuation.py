from __future__ import annotations

from app.fin_model import check_model, evaluate_model
from tests.fin_model.sample_model import retarget, ACTUALS, MARKET, row, sample_doc, tiny_doc


def test_実績期のアンカーは組替値か_DB_の実績だけを出し式を評価せず_後から入った実績は予想に使わない():
    doc = sample_doc()
    doc["actualOverrides"] = {"2027-1Q": {"net_sales": {"value": 190, "reason": "組替値"}}}
    actuals = {"quarters": {**ACTUALS["quarters"], "2027-2Q": {"net_sales": 999}, "2026-4Q": {"eps": 0}}}
    result = check_model(doc, market=MARKET, actuals=actuals)
    assert result.saveable and not result.issues
    grid = result.computed["quarters"]
    assert grid["net_sales"]["2027-1Q"] == 190 and grid["net_sales"]["2027-2Q"] == 200
    assert grid["operating_income"]["2027-1Q"] == 35 and grid["eps"]["2026-4Q"] == 0
    assert [grid[key]["2026-4Q"] for key in ("net_sales", "operating_income", "net_income")] == [None, None, None]
    assert grid["margin"]["2026-4Q"] is None and grid["margin"]["2027-1Q"] == 35 / 190
    assert set(result.computed) == {"quarters", "annuals", "valuations"}


def test_実績期の行の式は参照先が_null_なら_issue_を出さず_null_になる():
    doc = tiny_doc([row("fee", values={"2027-1Q": 30, "2027-3Q": 40, "2027-4Q": 40}), row("take", "fee / net_sales", unit="pct", agg="formula")])
    doc["horizon"]["actualThrough"] = "2027-2Q"
    retarget(doc, "2027-3Q")
    result = check_model(doc, actuals={"quarters": {"2027-1Q": {"net_sales": 300}}})
    assert result.saveable
    assert [i.code for i in result.issues] == []
    take = result.computed["quarters"]["take"]
    assert (take["2027-1Q"], take["2027-2Q"], take["2027-3Q"]) == (0.1, None, 0.4)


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


def test_実績期に開示値どうしの割り算で比率を出し予想期にその比率でアンカーを組んでも循環にならない():
    doc = tiny_doc([row("gmv", values={"2027-1Q": 1000, "2027-2Q": 1100, "2027-3Q": 1200, "2027-4Q": 1300}),
                    row("take_rate", "net_sales / gmv", unit="pct", agg="avg",
                        values={"2027-2Q": 0.1, "2027-3Q": 0.1, "2027-4Q": 0.1})])
    doc["plAnchors"]["net_sales"]["formula"] = "gmv * take_rate"
    result = check_model(doc, actuals={"quarters": {"2027-1Q": {"net_sales": 95}}})
    assert result.saveable and not result.issues
    assert result.computed["quarters"]["take_rate"]["2027-1Q"] == 0.095
    assert result.computed["quarters"]["net_sales"]["2027-2Q"] == 1100 * 0.1
