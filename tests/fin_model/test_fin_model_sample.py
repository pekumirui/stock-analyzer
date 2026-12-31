from __future__ import annotations

from copy import deepcopy

from app.fin_model import check_model, evaluate_model
from tests.fin_model.sample_model import retarget, ACTUALS, MARKET, row, sample_doc


def _four(computed, key, year=2028):
    return [computed["quarters"][key][f"{year}-{n}Q"] for n in range(1, 5)]


def test_value_expansion_and_null_quarter_takes_precedence_over_annual_value():
    doc = sample_doc()
    doc["rows"] += [
        row("filled", "123", kind="subtotal", values={"FY28": 400, "2028-1Q": None, "2028-2Q": 0}),
        row("missing", values={"FY28": 400, "2028-2Q": None}),
        row("avg", agg="avg", values={"FY28": 10, "2028-1Q": None}),
        row("end", agg="end", values={"2028-4Q": 17}),
    ]
    result = check_model(doc)
    assert result.saveable
    assert _four(result.computed, "filled") == [123, 0, 100, 100]
    assert _four(result.computed, "missing") == [100, None, 100, 100]
    assert _four(result.computed, "avg") == [None, 10, 10, 10]
    annual = result.computed["annuals"]["FY28"]
    assert annual["filled"] == 323 and annual["end"] == 17
    assert annual["missing"] is None and annual["avg"] is None


def test_annual_overrides_scale_full_year_and_share_remaining_amount_in_current_year():
    doc = sample_doc()
    doc["rows"] += [
        row("base", values={f"2028-{n}Q": n for n in range(1, 5)}),
        row("double", "base * 2", allowNull=True),
        row("zero", values={"FY28": 0, "2028-2Q": -2, "2028-3Q": 2}),
        row("partial", values={"2028-3Q": 99}),
    ]
    model = check_model(doc).model
    original = deepcopy(model)
    overrides = {
        "base": {"FY28": 100, "2028-1Q": 8}, "double": {"FY28": 200},
        "zero": {"FY28": 40}, "partial": {"FY28": 48}, "cost": {"FY27": 700},
        "staff": {"FY27": 105}, "price": {"FY27": 3, "2027-4Q": 2},
    }
    original_pins = deepcopy(overrides)
    result = evaluate_model(model, scenario_id="slow", overrides=overrides)
    assert not result.issues
    assert original == model and original_pins == overrides
    assert _four(result.computed, "base") == [8, 20, 30, 40]
    assert _four(result.computed, "double") == [20, 40, 60, 80]
    assert _four(result.computed, "zero") == [10] * 4
    assert _four(result.computed, "partial") == [12] * 4
    assert _four(result.computed, "cost", 2027) == [160, 180, 180, 180]
    assert _four(result.computed, "staff", 2027) == [100, 105, 105, 95]
    assert _four(result.computed, "staff") == [110] * 4
    assert _four(result.computed, "price", 2027) == [2, 3, 3, 2]
    assert result.computed["annuals"]["FY27"]["price"] == 2.5


def test_actual_year_ignores_annual_pin_and_explicit_quarter_wins():
    doc = sample_doc()
    doc["horizon"].update(actualThrough="2027-4Q", currentFy="FY28")
    retarget(doc, "2028-1Q")
    result = evaluate_model(check_model(doc).model, overrides={"staff": {"FY27": 0, "2027-3Q": 20}})
    assert _four(result.computed, "staff", 2027) == [100, 100, 20, 100]


def test_annual_formula_order_and_time_references():
    doc = sample_doc()
    doc["rows"] += [
        row("next", "growth * 2", agg="formula", allowNull=True),
        row("growth", "net_sales / yoy(net_sales) - 1", agg="formula", allowNull=True),
        row("previous", "prev(net_sales)", agg="formula", allowNull=True),
        row("lag_one", "lag(net_sales, 1)", agg="formula", allowNull=True),
        row("lag_four", "lag(net_sales, 4)", agg="formula", allowNull=True),
        row("fixed", 'val(net_sales, "2027-1Q")', agg="formula"),
    ]
    result = check_model(doc, market=MARKET, actuals=ACTUALS)
    assert result.saveable
    annual = result.computed["annuals"]
    assert annual["FY27"]["growth"] is None
    assert annual["FY27"]["margin"] == 155 / 780
    assert annual["FY28"]["previous"] == 780
    assert annual["FY28"]["next"] == 2 * (1200 / 780 - 1)
    for key in ("lag_one", "lag_four", "fixed"):
        assert annual["FY28"][key] is None
    assert _four(result.computed, "lag_one") == [200, 300, 300, 300]
    assert _four(result.computed, "lag_four") == [180, 200, 200, 200]
    assert _four(result.computed, "fixed") == [180] * 4


def test_midyear_override_deducts_computed_actual_quarters():
    doc = sample_doc()
    doc["horizon"]["actualThrough"] = "2027-2Q"
    retarget(doc, "2027-3Q")
    doc["rows"].append(row("fees", "net_sales * 0.1"))
    actuals = {**ACTUALS, "quarters": {**ACTUALS["quarters"], "2027-2Q": {"net_sales": 200}}}
    model = check_model(doc, actuals=actuals).model
    result = evaluate_model(model, actuals=actuals, overrides={"fees": {"FY27": 100}})
    assert _four(result.computed, "fees", 2027) == [18, 20, 31, 31]
    assert result.computed["annuals"]["FY27"]["fees"] == 100
