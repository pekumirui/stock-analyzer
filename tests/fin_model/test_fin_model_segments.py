import pytest

from app.fin_model import check_model
from app.fin_model.forecast import forecast_doc, next_quarter
from app.fin_model.segments import segment_periods
from tests.fin_model.sample_model import ACTUALS, MARKET, row, sample_doc


def test_only_adjacent_cumulative_periods_with_same_scope_are_subtracted():
    ends = ["2026-06-30", "2026-09-30", "2027-03-31"]
    ids = dict(zip(ends, ["2027-1Q", "2027-2Q", "2027-4Q"]))
    values = {"seg_external_sales": [1000000, 3000000, 8000000], "seg_profit": [0, -500000, 200000]}
    table = {"periods": [{"period_start": "2026-04-01", "period_end": end, "doc_id": end} for end in ends],
             "segments": [{"label": kind, "role": kind, "values": values}
                          for kind in ("segment", "other", "reconciling", "total", "subtotal")]}
    periods = segment_periods(table, ids, ids.values())
    items = periods["2027-2Q"]["items"]
    assert set(items) == {"segment", "other", "reconciling"}
    assert items["reconciling"]["adjustment"]
    assert items["segment"]["profitQ"] == -0.5
    assert items["segment"]["salesQ"] == 2
    assert "salesQ" not in periods["2027-4Q"]["items"]["segment"]


def _doc():
    doc = sample_doc()
    doc["rows"] += [row("retail", "staff * price"), row("result", "retail - cost")]
    doc["segments"] = {"mode": "disclosed", "evidence": "短信", "items": [
        {"name": "小売", "salesRow": "retail", "profitRow": "result", "kpiRows": ["staff"],
         "research": "採用増", "evidence": "説明資料", "nextCheck": "人員"}]}
    return doc


def test_actuals_feed_plan_only_and_missing_research_is_visible():
    doc = _doc()
    actuals = {**ACTUALS, "segments": {"2027-1Q": {"items": {
        "小売": {"salesQ": 170, "profitQ": 30, "adjustment": False}, "その他": {"adjustment": False}}}}}
    result = check_model(doc, market=MARKET, actuals=actuals)
    assert result.computed["quarters"]["retail"]["2027-1Q"] == 170
    assert not result.model.doc["rows"][-2]["values"]
    assert any(i.code == "SEGMENT_COVERAGE" for i in result.issues)
    assert not any(i.code == "SEGMENT_TOTAL" for i in result.issues)
    doc["rows"][-1]["formula"] = "retail - cost + 1"
    assert any(i.code == "SEGMENT_TOTAL" for i in check_model(doc, market=MARKET, actuals=actuals).issues)


def test_single_uses_pl_and_invalid_references_are_rejected():
    doc = _doc()
    doc["segments"]["mode"] = "single"
    item = doc["segments"]["items"][0]
    item.update(salesRow="net_sales", profitRow="operating_income")
    assert check_model(doc, market=MARKET, actuals=ACTUALS).saveable
    item["kpiRows"] = ["missing"]
    assert not check_model(doc, market=MARKET, actuals=ACTUALS).saveable


META = {"code": "95560", "companyName": "見本", "fiscalYearEndMonth": 3, "asOfDate": "2026-12-11"}
PL = {"net_sales": 200, "operating_income": 30, "net_income": 20, "eps": 2.0}
RETAIL = {"net_sales": 150, "operating_income": 28}
OTHER = {"net_sales": 50, "operating_income": 7}


def _disclosed(*adjustments):
    items = {"小売": {"salesQ": 140, "profitQ": 25, "adjustment": False}, "その他": {"adjustment": False}}
    return {"2027-1Q": {"items": items | {name: {"profitQ": -4, "adjustment": True} for name in adjustments}}}


@pytest.mark.parametrize(("adjustments", "extra"), [
    (("全社",), {"全社": -5}), ((), {"調整額": -5}), (("消去", "全社"), {"消去": 0, "全社": -5}),
    (("全社",), {"全社": -4, "調整額": -1})])
def test_forecast_saves_segments_and_every_adjustment_as_given(adjustments, extra):
    actuals = {**ACTUALS, "segments": _disclosed(*adjustments)}
    q = next_quarter(max(ACTUALS["quarters"]))
    segments = {"小売": RETAIL, "その他": OTHER,
                **{name: {"net_sales": 0, "operating_income": profit} for name, profit in extra.items()}}
    doc = forecast_doc(META, ACTUALS["quarters"], {q: {**PL, "segments": segments}}, actuals["segments"])
    result = check_model(doc, market=MARKET, actuals=actuals)
    assert result.saveable, result.issues
    assert not {i.code for i in result.issues} & {"SEGMENT_COVERAGE", "SEGMENT_TOTAL"}
    items = result.model.doc["segments"]["items"]
    grid = result.computed["quarters"]
    assert {i["name"]: grid[i["profitRow"]][q] for i in items if i["adjustment"]} == extra
    assert [i["name"] for i in items if not i["adjustment"]] == ["小売", "その他"]


@pytest.mark.parametrize(("change", "message"), [
    ({"小売": {"net_sales": 150, "operating_income": 2.8}}, "利益 -25.2"),
    ({"小売": {"net_sales": 165, "operating_income": 28}}, r"売上高 \+15"),
    ({"全社": None}, "数値で"), ({"別名": OTHER}, "そろえて"), ({"その他": {"net_sales": 50}}, "数値で")])
def test_forecast_rejects_segments_that_do_not_add_up_or_match_disclosure(change, message):
    q = next_quarter(max(ACTUALS["quarters"]))
    segments = {"小売": RETAIL, "その他": OTHER, "全社": {"net_sales": 0, "operating_income": -5}, **change}
    with pytest.raises(ValueError, match=message):
        forecast_doc(META, ACTUALS["quarters"], {q: {**PL, "segments": segments}}, _disclosed("全社"))


@pytest.mark.parametrize("segments", [{"小売": RETAIL, "その他": OTHER}, None, []])
def test_forecast_rejects_a_missing_adjustment(segments):
    q = next_quarter(max(ACTUALS["quarters"]))
    with pytest.raises(ValueError, match="全社 をそろえて"):
        forecast_doc(META, ACTUALS["quarters"], {q: {**PL, "segments": segments}}, _disclosed("全社"))


def test_forecast_rejects_segments_without_disclosure():
    q = next_quarter(max(ACTUALS["quarters"]))
    with pytest.raises(ValueError, match="事業別の実績が無い"):
        forecast_doc(META, ACTUALS["quarters"], {q: {**PL, "segments": {"小売": RETAIL}}})
