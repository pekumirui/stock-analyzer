from app.fin_model import check_model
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
