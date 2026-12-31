from __future__ import annotations

import pytest

from app.fin_model import check_model
from tests.fin_model.sample_model import row, tiny_doc


def _jumps(result):
    return [i for i in result.issues if i.code == "FORECAST_JUMP"]


def _marketplace(gmv: float):
    doc = tiny_doc([
        row("gmv", unit="jpy_m", agg="sum", values={"FY27": gmv * 4}),
        row("take_rate", unit="pct", agg="avg", values={"FY27": 0.1}),
    ])
    doc["plAnchors"]["net_sales"]["formula"] = "gmv * take_rate"
    return doc


def test_予想の最初の四半期の売上が実績の_1_10_なら_FORECAST_JUMP_を出す():
    actuals = {"quarters": {"2027-1Q": {"net_sales": 10443, "operating_income": 2000}}}
    result = check_model(_marketplace(7996.5), actuals=actuals)
    assert result.saveable
    [jump] = _jumps(result)
    assert (jump.level, jump.row_id, jump.period_id) == ("warning", "net_sales", "2027-2Q")
    assert "799.65" in jump.message and "10443" in jump.message and "単位" in jump.message
    assert _jumps(check_model(_marketplace(104430), actuals=actuals)) == []


@pytest.mark.parametrize(("forecast", "fires"), [
    (700, False), (1300, False), (500, False), (2000, False), (499, True), (2001, True), (100, True), (0, False), (-50, False),
])
def test_季節の振れでは出さず_0_5_倍未満か_2_倍超だけ出す(forecast, fires):
    doc = tiny_doc([])
    doc["plAnchors"]["net_sales"]["formula"] = str(forecast)
    result = check_model(doc, actuals={"quarters": {"2027-1Q": {"net_sales": 1000}}})
    assert [(i.row_id, i.period_id) for i in _jumps(result)] == ([("net_sales", "2027-2Q")] if fires else [])


def test_粗利と販管費も見て営業利益と純利益は見ない():
    doc = tiny_doc([row("cost", values={"FY27": 0})])
    doc["plAnchors"].update({"gross_profit": {"formula": "net_sales - cost", "basis": "粗利"},
                             "sga": {"formula": "5", "basis": "販管費"}})
    doc["plAnchors"]["operating_income"]["formula"] = "gross_profit - sga"
    quarter = {"net_sales": 100, "gross_profit": 30, "sga": 50, "operating_income": 1, "net_income": 1, "eps": 1}
    result = check_model(doc, actuals={"quarters": {"2027-1Q": quarter}})
    assert [i.row_id for i in _jumps(result)] == ["gross_profit", "sga"]


def test_実績が無ければ落ちずに何も出さない():
    for actuals in (None, {}, {"quarters": {}}, {"quarters": {"2027-1Q": {"net_sales": None}}}):
        result = check_model(_marketplace(7996.5), actuals=actuals)
        assert result.saveable and _jumps(result) == []


def test_シナリオで同じ飛びが出ても_1_つにまとめる():
    doc = tiny_doc([row("x", agg="avg", values={"FY27": 100})])
    doc["plAnchors"]["net_sales"]["formula"] = "x"
    doc["scenarios"] += [{"id": "low", "label": "低め", "overrides": {"x": {"2027-3Q": 90}}}]
    result = check_model(doc, actuals={"quarters": {"2027-1Q": {"net_sales": 1000}}})
    assert [(i.row_id, i.scenario_id) for i in _jumps(result)] == [("net_sales", None)]
