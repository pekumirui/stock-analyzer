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


@pytest.mark.parametrize(("adjustments", "rest"), [(("全社",), "全社"), ((), "調整額"), (("消去", "全社"), "調整額")])
def test_forecast_keeps_segments_and_puts_the_gap_in_the_adjustment(adjustments, rest):
    actuals = {**ACTUALS, "segments": _disclosed(*adjustments)}
    q = next_quarter(max(ACTUALS["quarters"]))
    forecast = {q: {**PL, "segments": {"小売": RETAIL, "その他": OTHER}}}
    doc = forecast_doc(META, ACTUALS["quarters"], forecast, actuals["segments"])
    result = check_model(doc, market=MARKET, actuals=actuals)
    assert result.saveable, result.issues
    assert not {i.code for i in result.issues} & {"SEGMENT_COVERAGE", "SEGMENT_TOTAL"}
    last = result.model.doc["segments"]["items"][-1]
    assert (last["name"], last["adjustment"]) == (rest, True)
    grid = result.computed["quarters"]
    assert (grid[last["salesRow"]][q], grid[last["profitRow"]][q]) == (0, -5)


@pytest.mark.parametrize("segments", [{"小売": RETAIL}, {"小売": RETAIL, "別名": OTHER},
                                      {"小売": RETAIL, "その他": {"net_sales": 50}}, {"小売": RETAIL, "その他": None}, []])
def test_forecast_rejects_segments_that_do_not_match_disclosure(segments):
    q = next_quarter(max(ACTUALS["quarters"]))
    with pytest.raises(ValueError):
        forecast_doc(META, ACTUALS["quarters"], {q: {**PL, "segments": segments}}, _disclosed())


def test_forecast_rejects_segments_without_disclosure():
    q = next_quarter(max(ACTUALS["quarters"]))
    with pytest.raises(ValueError, match="事業別の実績が無い"):
        forecast_doc(META, ACTUALS["quarters"], {q: {**PL, "segments": {"小売": RETAIL}}})
