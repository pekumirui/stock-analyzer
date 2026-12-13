from __future__ import annotations

import pytest

from app.fin_model import Facts, check_model, evaluate_model
from tests.fin_model.sample_model import tiny_doc
from tests.fin_model.test_fin_model_js_parity import _assert_same


def _doc():
    return tiny_doc([
        {"id": "annual", "unit": "jpy_m", "values": {"F1": 100}},
        {"id": "h1", "unit": "jpy_m", "isScalar": True, "scalarValue": 40},
        {"id": "remaining", "unit": "jpy_m", "values": {"F1": 60}},
        {"id": "cash", "unit": "jpy_m", "values": {"A2": -1, "F2": 0}},
        {"id": "tv", "unit": "jpy_m", "isScalar": True, "scalarValue": 75},
        {"id": "ev", "unit": "jpy_m", "isScalar": True, "scalarValue": 100},
        {"id": "price", "unit": "jpy", "isScalar": True,
         "formula": 'ev * 1000000 / (meta("sharesIssued") - meta("treasuryShares"))'},
        {"id": "meta", "isScalar": True, "scalarValue": 1},
        {"id": "quote", "formula": 'meta("currentPrice") + meta'},
    ], valuation={
        "date": "2026-09-30", "cashDate": "2026-09-30", "latestBsDate": "2026-09-30",
        "firstFlow": {"rowId": "remaining", "periodId": "F1", "startDate": "2026-10-01",
                      "fullYearRowId": "annual", "ytdRowId": "h1"},
        "cashRowId": "cash", "priceRowId": "price", "terminalPvRowId": "tv", "enterpriseValueRowId": "ev",
    })


def test_初回の金額と日付は独立に照合し警告は保存を止めない():
    doc = _doc()
    doc["valuation"]["firstFlow"]["startDate"] = "2026-04-01"
    doc["rows"][2]["values"]["F1"] = 100
    result = check_model(doc, Facts())
    assert result.saveable
    assert [(i.code, i.level, i.row_id, i.period_id) for i in result.issues] == [
        ("FLOW_OVERLAP", "warning", "remaining", "F1"), ("FLOW_MISMATCH", "warning", "remaining", "F1")]
    assert result.computed["remaining"]["F1"] == 100
    _assert_same([result.model], [(0, {}), (0, {"remaining": {"F1": 60}})])


def test_シナリオ別に警告し実績の負残高や欠損は拾わない():
    doc = _doc()
    bear = {"price": -59, "cash": {"F2": -1, "F3": -2590}, "tv": 93}
    doc["scenarios"] = [{"id": "bear", "label": "弱気", "overrides": bear}]
    result = check_model(doc, Facts())
    assert result.saveable
    assert [(i.code, i.scenario_id, i.period_id) for i in result.issues] == [
        ("HIGH_TERMINAL_SHARE", "bear", None), ("NEGATIVE_PRICE", "bear", None), ("NEGATIVE_CASH", "bear", "F2")]
    base, down, zero, boundary = _assert_same([result.model], [(0, {}), (0, bear), (0, {"ev": 0}), (0, {"h1": 41})])
    assert base["issues"] == zero["issues"] == boundary["issues"] == []
    assert "約 93%" in down["issues"][0]["message"]
    assert [i["code"] for i in down["issues"]] == [i.code for i in result.issues]
    assert not evaluate_model(result.model, scenario_id="bear", overrides={"cash": {"F2": 1, "F3": 0},
                              "tv": 75, "price": 0}).issues


@pytest.mark.parametrize(("start", "expected"), [
    ("2026-04-01", ["FLOW_OVERLAP"]), ("2026-09-30", ["FLOW_OVERLAP"]),
    ("2026-10-01", []), ("2026-12-12", ["FLOW_GAP"]),
])
def test_株価の評価日が後でも現金の翌日を基準に重複と空白を判定する(start, expected):
    doc = _doc()
    doc["valuation"]["date"] = "2026-12-11"
    doc["valuation"]["firstFlow"]["startDate"] = start
    checked = check_model(doc, Facts())
    assert checked.saveable
    assert [i.code for i in checked.issues] == ["CASH_DATE_MISMATCH", *expected]
    if expected:
        assert "2026-09-30" in checked.issues[-1].message
    _assert_same([checked.model], [(0, {})])


def test_継続価値は丸める前の比率が90パーセントを超えたときだけ警告する():
    model = check_model(_doc(), Facts()).model
    cases = [{"tv": 76.5}, {"tv": 90}, {"tv": 90.001}, {"tv": 92.7}, {"ev": 0}, {"ev": -100, "price": 0}]
    results = _assert_same([model], [(0, case) for case in cases])
    assert [[i["code"] for i in r["issues"]] for r in results] == [
        [], [], ["HIGH_TERMINAL_SHARE"], ["HIGH_TERMINAL_SHARE"], [], []]
    assert "92.7%" in results[3]["issues"][0]["message"]


def test_負の株価は警告だけを小数2桁までに丸める():
    model = check_model(_doc(), Facts()).model
    prices = [-58.95549682686999, -1.005, -59, -0.001]
    results = _assert_same([model], [(0, {"price": price}) for price in prices])
    for price, result, text in zip(prices, results, ["-58.96 円", "-1.01 円", "-59 円", "負（絶対値は 0.01 円未満）"]):
        assert result["values"]["price"] == price
        [issue] = result["issues"]
        assert issue["code"] == "NEGATIVE_PRICE" and text in issue["message"]


def test_情報締切と評価日と最新の残高を区別して閏日も扱う():
    doc = _doc()
    v = doc["valuation"]
    v.update(date="2024-02-28", cashDate="2023-12-31", latestBsDate="2026-12-31")
    v["firstFlow"]["startDate"] = "2024-03-01"
    model = check_model(doc, Facts()).model
    [result] = _assert_same([model], [(0, {})])
    assert [i["code"] for i in result["issues"]] == ["CASH_DATE_MISMATCH", "STALE_BS", "FUTURE_BS", "FLOW_GAP"]
    assert "60 日分" in result["issues"][-1]["message"]
    v.update(date="2024-02-29", cashDate="2024-02-29", latestBsDate="2024-02-29")
    assert not check_model(doc, Facts()).issues


@pytest.mark.parametrize("index", [0, 1, 2])
def test_残期間の照合用の欠損をゼロとみなさない(index):
    doc = _doc()
    doc["rows"][index].pop("scalarValue" if index == 1 else "values")
    result = check_model(doc, Facts())
    assert result.saveable
    assert [i.code for i in result.issues] == ["FLOW_MISSING"]
    _assert_same([result.model], [(0, {})])


@pytest.mark.parametrize(("field", "value", "code"), [
    ("date", "2026-02-29", "SCHEMA"), ("cashDate", "20260930", "SCHEMA"),
    ("terminalPvRowId", None, "SCHEMA"), ("priceRowId", "ev", "SCHEMA"), ("cashRowId", "h1", "SCHEMA"),
    ("priceRowId", "none", "UNKNOWN_ROW"), ("firstFlow.periodId", "A2", "SCHEMA"),
    ("firstFlow.periodId", "F4", "UNKNOWN_PERIOD"), ("firstFlow.ytdRowId", None, "SCHEMA"),
    ("firstFlow.rowId", "typo", "UNKNOWN_ROW"), ("firstFlow.ytdRowId", "annual", "SCHEMA"),
])
def test_参照と型の誤りは保存前に止める(field, value, code):
    doc = _doc()
    obj = doc["valuation"]
    if "." in field:
        parent, field = field.split(".")
        obj = obj[parent]
    obj[field] = value
    result = check_model(doc, Facts())
    assert not result.saveable
    assert [i.code for i in result.issues] == [code]


@pytest.mark.parametrize("arg", ['"sources"', '"asOfDate"', 'currentPrice', '"currentPrice", 1', ''])
def test_meta_は指定された数値キーだけ読む(arg):
    result = check_model(tiny_doc([{"id": "x", "formula": f"meta({arg})"}]), Facts())
    assert [i.code for i in result.issues] == ["SYNTAX"]


def test_銘柄情報は版ごとに数式に反映し旧版と同名の行も使える():
    doc = _doc()
    old = check_model(doc, Facts())
    doc["meta"].update(currentPrice=400, treasuryShares=2_000_000)
    new = check_model(doc, Facts())
    assert old.computed["price"] == 10 and new.computed["price"] == 12.5
    assert old.computed["quote"]["F1"] == 201 and new.computed["quote"]["F1"] == 401
    _assert_same([old.model, new.model], [(0, {}), (1, {})])
