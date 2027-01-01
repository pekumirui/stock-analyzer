from __future__ import annotations

import pytest

from app.fin_model import PL_ANCHOR_ORDER, check_model
from app.fin_model.document import MAX_QUARTERS, MAX_ROWS
from app.fin_model.formula import FUNCTIONS
from tests.fin_model.sample_model import retarget, row, sample_doc, tiny_doc


def invalid(doc, code="SCHEMA"):
    result = check_model(doc)
    assert not result.saveable and result.model is None and result.computed is None
    assert code in [i.code for i in result.issues], result.issues
    return result.issues


def test_quarters_annuals_and_defaults():
    doc = sample_doc()
    result = check_model(doc)
    assert result.saveable and not result.issues
    plan = result.model.plan
    assert PL_ANCHOR_ORDER == ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
    assert plan["anchors"] == ["net_sales", "operating_income", "net_income", "eps"]
    assert plan["quarters"] == [
        {"id": f"{year}-{q}Q", "fy": f"FY{year % 100}", "q": q, "isActual": (year, q) <= (2027, 1)}
        for year in range(2026, 2029) for q in range(1, 5) if (year, q) >= (2026, 3)
    ]
    assert plan["annuals"] == [
        {"id": f"FY{year % 100}", "quarterIds": [f"{year}-{q}Q" for q in range(1, 5)], "hasForecast": True}
        for year in (2027, 2028)
    ]
    saved = result.model.doc
    assert list(saved["plAnchors"]) == plan["anchors"]
    assert saved["meta"]["sources"] == [] and saved["meta"]["consolidation"] == "consolidated"
    assert saved["actualOverrides"] == {} and saved["rows"][0]["allowNull"] is False
    assert check_model(saved) == result


def test_limits_and_century_rollover():
    doc = tiny_doc([row(f"r{i}") for i in range(MAX_ROWS - 1)])
    doc["horizon"] = {"startQuarter": "2099-1Q", "actualThrough": "2099-4Q", "endQuarter": "2106-4Q", "currentFy": "FY00"}
    retarget(doc, "2100-1Q")
    result = check_model(doc)
    assert result.saveable
    assert len(result.model.plan["quarters"]) == MAX_QUARTERS == 32
    assert result.model.plan["annuals"][0]["hasForecast"] is False
    assert result.model.plan["annuals"][1]["id"] == "FY00"
    doc["horizon"]["endQuarter"] = "2107-1Q"
    invalid(doc)
    doc["horizon"]["endQuarter"] = "2106-4Q"
    doc["rows"].append(row("extra"))
    invalid(doc)


@pytest.mark.parametrize("change", [
    {"startQuarter": "2027-2Q"}, {"startQuarter": "2026-5Q"}, {"startQuarter": "2027-01Q"},
    {"actualThrough": "2028-4Q"}, {"actualThrough": "2029-1Q"}, {"endQuarter": "2027-3Q"},
    {"currentFy": "FY2027"}, {"currentFy": "FY28"}, {"currentFy": "FY26"},
    {"startQuarter": "2027-2Q", "actualThrough": "2027-3Q"},
])
def test_invalid_horizon(change):
    doc = sample_doc()
    doc["horizon"].update(change)
    invalid(doc)


def test_schema_version_unknown_keys_and_suggestions():
    doc = sample_doc()
    doc["schemaVersion"] = "1.0"
    assert "2.0" in invalid(doc)[0].message
    doc = sample_doc()
    doc["horizn"] = {}
    doc["meta"]["sources"] = [{"title": "資料", "notte": "p.1"}]
    doc["rows"][0]["allowNul"] = True
    doc["plAnchors"]["eps"]["basiss"] = "株数"
    doc["actualOverrides"] = {"2027-1Q": {"eps": {"value": 0, "reason": "資料", "reasn": "資料"}}}
    messages = [i.message for i in invalid(doc)]
    for key in ("horizon", "note", "allowNull", "basis", "reason"):
        assert any(f"近いキー: {key}" in msg for msg in messages), messages
    doc = sample_doc()
    doc["plAnchors"]["net_sale"] = doc["plAnchors"].pop("net_sales")
    assert any("近いキー: net_sales" in i.message for i in invalid(doc))


@pytest.mark.parametrize("key", ["net_sales", "operating_income", "net_income", "eps"])
def test_required_anchors(key):
    doc = sample_doc()
    del doc["plAnchors"][key]
    invalid(doc)


@pytest.mark.parametrize("key", [*PL_ANCHOR_ORDER, *sorted(FUNCTIONS)])
def test_reserved_names(key):
    invalid(tiny_doc([row(key)]))


@pytest.mark.parametrize("changes", [
    {"block": "pl_breakdown"}, {"block": "pl_breakdown", "parentAnchor": "sga"}, {"parentAnchor": "eps"},
    {"parentId": "x"}, {"parentId": "unknown"}, {"step": 0}, {"step": -1}, {"step": True}, {"step": None},
    {"formula": "1", "kind": "input"}, {"kind": "subtotal"}, {"kind": "formula"}, {"agg": "formula"}, {"allowNull": True},
    {"unit": "usd"}, {"agg": "last"}, {"basis": " "}, {"basis": "あ" * 301}, {"values": {"FY27": True}},
    {"values": {"2027-1Q": float("inf")}}, {"kind": "check"},
])
def test_row_constraints(changes):
    invalid(tiny_doc([row("x", **changes)]))


def test_parent_graph_and_duplicate_ids():
    assert check_model(tiny_doc([row("x", parentId="y"), row("y")])).saveable
    invalid(tiny_doc([row("x", parentId="y"), row("y", parentId="x")]))
    invalid(tiny_doc([row("x", parentId="y"), row("y", block="pl_breakdown", parentAnchor="eps")]))
    invalid(tiny_doc([row("x"), row("x")]))


@pytest.mark.parametrize("change", [
    {"id": " "}, {"title": ""}, {"hypothesis": ""}, {"evidence": " "}, {"nextQuarterCheck": ""}, {"rowIds": []},
])
def test_thesis_fields(change):
    doc = sample_doc()
    doc["theses"][0].update(change)
    invalid(doc)


def test_thesis_and_scenario_limits():
    doc = sample_doc()
    doc["theses"][0]["rowIds"] = ["staff", "missing"]
    invalid(doc, "UNKNOWN_ROW")
    for n in (1, 2, 4, 5):
        doc = sample_doc()
        doc["theses"] = [dict(doc["theses"][0], id=str(i)) for i in range(n)]
        assert check_model(doc).saveable == (2 <= n <= 4)
    for n in (0, 1, 2, 5, 6):
        doc = sample_doc()
        doc["scenarios"] = doc["scenarios"][1:][:n] + [dict(doc["scenarios"][0], id=str(i)) for i in range(n - 2)]
        assert check_model(doc).saveable == (2 <= n <= 5)


def test_period_and_override_references():
    for key in ("FY26", "FY29", "2029-1Q", "2026-2Q"):
        doc = sample_doc()
        doc["rows"][1]["values"][key] = 1
        invalid(doc, "UNKNOWN_PERIOD")
    for q, key in (("2027-2Q", "eps"), ("2027-1Q", "staff"), ("FY27", "eps")):
        doc = sample_doc()
        doc["actualOverrides"] = {q: {key: {"value": 0, "reason": "補正"}}}
        invalid(doc)
    for key, period, code in (("eps", "FY27", "UNKNOWN_ROW"), ("cost", "FY26", "UNKNOWN_PERIOD")):
        doc = sample_doc()
        doc["scenarios"][0]["overrides"] = {key: {period: 10}}
        assert invalid(doc, code)[0].scenario_id == "slow"


@pytest.mark.parametrize("change", [
    lambda d: d.pop("theses"),
    lambda d: d.pop("nextQuarter"),
    lambda d: d["nextQuarter"]["drivers"].clear(),
    lambda d: d["nextQuarter"]["drivers"][0].update(published="2026-12"),
    lambda d: d["nextQuarter"]["drivers"][0].update(rowId="nowhere"),
    lambda d: d["scenarios"].clear(),
    lambda d: d["theses"][0].update(rowIds=["nowhere"]),
    lambda d: d["rows"][0].pop("basis"),
])
def test_trial_computes_without_prose_but_never_becomes_saveable(change):
    doc = sample_doc()
    want = check_model(doc).computed
    change(doc)
    assert not check_model(doc).saveable
    trial = check_model(doc, trial=True)
    assert trial.computed == want
    assert not trial.saveable and any(i.save_only for i in trial.issues)


@pytest.mark.parametrize("change", [
    lambda d: d["rows"][0].update(unit="yen"),
    lambda d: d["rows"][0].update(typo=1),
    lambda d: d["plAnchors"]["net_sales"].update(formula="nowhere * 2"),
    lambda d: d["plAnchors"].pop("eps"),
    lambda d: d["scenarios"][0].update(overrides={"nowhere": {"2027-3Q": 1}}),
    lambda d: d["horizon"].update(currentFy="FY99"),
])
def test_trial_still_stops_on_what_the_calculation_uses(change):
    doc = sample_doc()
    change(doc)
    trial = check_model(doc, trial=True)
    assert trial.model is None and [i for i in trial.issues if i.level == "error" and not i.save_only]
