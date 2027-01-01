from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.db import SessionLocal
from app.models import Stock, XbrlElement, XbrlFiling, XbrlSegment, XbrlStdItem
from app.xbrl.segments import segment_table

NOW = datetime(2026, 1, 1)
M = 1_000_000
CODE = "12340"
FY23 = (date(2022, 4, 1), date(2023, 3, 31))
FY24 = (date(2023, 4, 1), date(2024, 3, 31))
FY25 = (date(2024, 4, 1), date(2025, 3, 31))
H124 = (date(2024, 4, 1), date(2024, 9, 30))
H125 = (date(2025, 4, 1), date(2025, 9, 30))
ASR = "jpcrp030000-asr_E99999-000"
TDNET = "tse-acediffr-12340"
ITEMS = {"seg_net_sales": 27, "seg_external_sales": 28, "seg_profit": 29, "seg_assets": 30}


def _filing(db, fid, source, doc_type, period_type, submitted, code=CODE, standard="IFRS"):
    db.add(XbrlFiling(id=fid, code=code, source=source, doc_id=f"D{fid}", doc_type=doc_type, period_type=period_type,
                      submitted_at=submitted, raw_path=f"x/{fid}", parse_status="parsed", created_at=NOW,
                      accounting_standard=standard))


def _seg(db, fid, period, period_type, item, member, label, kind, value, fact, code=CODE, consolidated=True, is_prior=False):
    start = None if item == "seg_assets" else period[0]
    db.add(XbrlSegment(
        code=code, filing_id=fid, std_item_id=ITEMS[item], axis="jpcrp_cor:OperatingSegmentsAxis", member=member,
        member_label_ja=label, member_kind=kind, is_consolidated=consolidated, period_type=period_type,
        period_start=start, period_end=period[1], value=Decimal(value) * M, unit="JPY",
        source_fact_id=fact, source_element_id={"seg_net_sales": 1, "seg_external_sales": 1, "seg_profit": 2}.get(item),
        is_prior=is_prior, generated_at=NOW))


def _period(db, fid, period, period_type, prefix, retail, wholesale, labels=True, retail_local="Retail"):
    lab = (lambda s: s) if labels else (lambda s: None)
    rows = [
        ("jpcrp_cor:ReconcilingItemsMember", None, "reconciling", "seg_profit", -50),
        (f"{prefix}:{retail_local}ReportableSegmentMember", lab("小売事業、報告セグメント [メンバー]"), "segment",
         "seg_net_sales", retail[0]),
        (f"{prefix}:{retail_local}ReportableSegmentMember", lab("小売事業、報告セグメント [メンバー]"), "segment",
         "seg_profit", retail[1]),
        (f"{prefix}:WholesaleReportableSegmentMember", lab("卸売事業"), "segment", "seg_net_sales", wholesale[0]),
        (f"{prefix}:WholesaleReportableSegmentMember", lab("卸売事業"), "segment", "seg_profit", wholesale[1]),
    ]
    if len(retail) > 2:
        rows.append((f"{prefix}:{retail_local}ReportableSegmentMember", None, "segment", "seg_assets", retail[2]))
    for n, (member, label, kind, item, value) in enumerate(rows):
        _seg(db, fid, period, period_type, item, member, label, kind, value, fid * 100 + n)


@pytest.fixture(scope="module", autouse=True)
def seeded(_fresh_db_per_file):
    db = SessionLocal()
    for code, name in ((CODE, "テスト"), ("55550", "空"), ("66660", "中間だけ"), ("77770", "個別")):
        db.add(Stock(code=code, name=name))
    for key, sid in ITEMS.items():
        db.add(XbrlStdItem(id=sid, code=key, statement="SEG", section="segment", label_ja=f"std:{key}",
                           display_order=300 + sid, sign="natural", is_required=False))
    for eid, local, label in ((1, "RevenueIFRS", "売上収益"), (2, "OperatingProfitLossIFRS", "営業利益又は営業損失（△）")):
        db.add(XbrlElement(id=eid, namespace_uri="ns", namespace_key="jpigp_cor", local_name=local,
                           label_ja=label, is_custom=False, first_seen_at=NOW))
    _filing(db, 1, "edinet", "annual", "FY", datetime(2023, 6, 20, 15))
    _filing(db, 2, "edinet", "annual", "FY", datetime(2024, 6, 20, 15))
    _filing(db, 3, "edinet", "semiannual", "Q2", datetime(2024, 11, 10, 15))
    _filing(db, 4, "tdnet", "annual", "FY", datetime(2025, 5, 10, 15))
    _filing(db, 5, "edinet", "annual", "FY", datetime(2025, 6, 20, 15))
    _filing(db, 6, "tdnet", "quarterly", "Q2", datetime(2025, 11, 5, 15))
    _period(db, 1, FY23, "FY", ASR, (900, 90), (2000, 10), retail_local="RETAIL")
    _period(db, 2, FY24, "FY", ASR, (1000, 100, 4000), (3000, 5))
    _period(db, 3, H124, "Q2", ASR, (500, 40), (1400, 2))
    _period(db, 4, FY25, "FY", TDNET, (999, 99), (9999, 99), labels=False)
    _period(db, 5, FY25, "FY", ASR, (1100, 120, 5000), (3300, -7))
    _period(db, 6, H125, "Q2", TDNET, (600, 60), (1700, 3), labels=False)
    _filing(db, 7, "tdnet", "quarterly", "Q2", datetime(2025, 11, 5, 15), code="66660")
    _seg(db, 7, H125, "Q2", "seg_net_sales", "tse:AMember", None, "unknown", 10, 1, code="66660")
    _filing(db, 8, "edinet", "annual", "FY", datetime(2025, 6, 20, 15), code="77770", standard="JPGAAP")
    _seg(db, 8, FY25, "FY", "seg_net_sales", f"{ASR}:XReportableSegmentMember", "X事業", "segment", 10, 1,
         code="77770", consolidated=False)
    db.commit()
    db.close()


def _table(code=CODE, view="annual", periods=8):
    with SessionLocal() as db:
        return segment_table(db, code, view, periods)


def _seg_of(d, label):
    return next(s for s in d["segments"] if s["label"] == label)


def test_annual_takes_fy_periods_from_the_newest_filing():
    d = _table()
    assert (d["code"], d["name"], d["view"], d["consolidated"], d["other_view_available"]) == (CODE, "テスト", "annual", True, True)
    assert [(p["label"], p["period_type"], p["source_label"], p["doc_id"]) for p in d["periods"]] == [
        ("23.03", "FY", "有報", "D1"), ("24.03", "FY", "有報", "D2"), ("25.03", "FY", "有報", "D5")]
    assert d["periods"][-1] == {
        "period_start": "2024-04-01", "period_end": "2025-03-31", "label": "25.03", "period_type": "FY",
        "source": "edinet", "source_label": "有報", "doc_id": "D5", "submitted_at": "2025-06-20 15:00",
        "accounting_standard": "IFRS", "restated_by": None}
    assert _seg_of(d, "小売事業")["values"]["seg_net_sales"] == [900 * M, 1000 * M, 1100 * M]


def test_labels_order_kinds_and_renamed_members_merge():
    d = _table()
    assert d["item_labels"] == {"seg_net_sales": "売上収益", "seg_profit": "営業利益", "seg_assets": "std:seg_assets"}
    assert [(s["key"], s["label"], s["kind"]) for s in d["segments"]] == [
        ("小売事業", "小売事業", "segment"), ("卸売事業", "卸売事業", "segment"), ("調整額", "調整額", "bottom")]
    assert set(_seg_of(d, "調整額")["values"]) == {"seg_profit"}


def test_margin_yoy_roa():
    retail = _seg_of(_table(), "小売事業")
    assert retail["values"]["seg_assets"] == [None, 4000 * M, 5000 * M]
    assert retail["margin"] == [10.0, 10.0, 10.9]
    assert retail["yoy"] == {"seg_net_sales": [None, 11.1, 10.0], "seg_profit": [None, 11.1, 20.0]}
    assert retail["roa"] == [None, 2.5, 2.4]
    wholesale = _seg_of(_table(), "卸売事業")
    assert wholesale["yoy"]["seg_profit"] == [None, -50.0, None]
    assert wholesale["roa"] == [None, None, None]


def test_quarterly_labels_by_period_and_compares_same_span():
    d = _table(view="quarterly")
    assert [(p["label"], p["period_type"], p["source_label"]) for p in d["periods"]] == [
        ("23.03", "FY", "有報"), ("24.03", "FY", "有報"), ("24.09", "Q2", "半期報"),
        ("25.03", "FY", "有報"), ("25.09", "Q2", "短信")]
    retail = _seg_of(d, "小売事業")
    assert retail["values"]["seg_net_sales"] == [900 * M, 1000 * M, 500 * M, 1100 * M, 600 * M]
    assert retail["yoy"]["seg_net_sales"] == [None, 11.1, None, 10.0, 20.0]


def test_periods_limit_keeps_yoy_from_earlier_columns():
    d = _table(periods=1)
    assert [p["label"] for p in d["periods"]] == ["25.03"]
    assert _seg_of(d, "小売事業")["yoy"]["seg_net_sales"] == [10.0]


def test_older_filing_wins_when_newer_is_gone():
    with SessionLocal() as db:
        db.query(XbrlSegment).filter_by(filing_id=5).delete()
        db.commit()
    try:
        d = _table()
        assert d["periods"][-1]["doc_id"] == "D4" and d["periods"][-1]["source_label"] == "短信"
        assert _seg_of(d, "小売事業")["values"]["seg_net_sales"][-1] == 999 * M
    finally:
        with SessionLocal() as db:
            _period(db, 5, FY25, "FY", ASR, (1100, 120, 5000), (3300, -7))
            db.commit()


def test_empty_cases():
    empty = _table("55550")
    assert (empty["periods"], empty["segments"], empty["item_labels"], empty["other_view_available"]) == ([], [], {}, False)
    half = _table("66660")
    assert (half["periods"], half["segments"], half["other_view_available"]) == ([], [], True)
    assert _table("66660", view="quarterly")["segments"][0]["label"] == "A"
    single = _table("77770")
    assert single["consolidated"] is False and single["segments"][0]["label"] == "X事業"


def test_api(c):
    r = c.get("/api/stock/1234/segments?view=quarterly&periods=2")
    assert r.status_code == 200
    d = r.json()
    assert [p["label"] for p in d["periods"]] == ["25.03", "25.09"]
    assert d["periods"][-1]["irregular"] is False
    assert c.get("/api/stock/5555/segments").json()["segments"] == []
    assert c.get("/api/stock/9999/segments").status_code == 404
    assert c.get("/api/stock/xx/segments").status_code == 400
    for q in ("view=monthly", "periods=0", "periods=21"):
        assert c.get(f"/api/stock/1234/segments?{q}").status_code == 422


def test_model_basis_respects_cutoff_and_preserves_adjustments():
    with SessionLocal() as db:
        assert not segment_table(db, CODE, "quarterly", 8, datetime(2000, 1, 1), model_basis=True)["segments"]
        rows = segment_table(db, CODE, "quarterly", 8, model_basis=True)["segments"]
        assert {"segment", "reconciling"} <= {s["role"] for s in rows}


MOVED = "88880"
H123 = (date(2023, 4, 1), date(2023, 9, 30))


def _moved(db, fid, period, rows, is_prior=False):
    for n, (local, label, sales, profit) in enumerate(rows):
        for k, (item, value) in enumerate((("seg_net_sales", sales), ("seg_profit", profit))):
            _seg(db, fid, period, "Q2", item, f"{ASR}:{local}ReportableSegmentMember", label, "segment", value,
                 fid * 100 + 20 * is_prior + 2 * n + k, code=MOVED, is_prior=is_prior)


@pytest.fixture(scope="module")
def moved(seeded):
    with SessionLocal() as db:
        db.add(Stock(code=MOVED, name="組み替え"))
        _filing(db, 21, "edinet", "semiannual", "Q2", datetime(2023, 11, 10, 15), code=MOVED)
        _filing(db, 22, "edinet", "semiannual", "Q2", datetime(2024, 11, 10, 15), code=MOVED)
        _filing(db, 23, "tdnet", "quarterly", "Q2", datetime(2025, 11, 5, 15), code=MOVED)
        _moved(db, 21, H123, [("Energy", "エネルギー", 200, 20)])
        _moved(db, 22, H124, [("Energy", "エネルギー", 250, 40)])
        _moved(db, 22, H123, [("Energy", "エネルギー", 200, 20)], is_prior=True)
        _moved(db, 23, H125, [("Energy", "エネルギー", 180, 30), ("Chemical", "ケミカル", 240, 12)])
        _moved(db, 23, H124, [("Energy", "エネルギー", 120, 25), ("Chemical", "ケミカル", 130, 15)], is_prior=True)
        db.commit()


def test_restated_prior_year_replaces_the_column_and_growth_stays_on_one_basis(moved):
    d = _table(MOVED, view="quarterly")
    assert [(p["label"], p["doc_id"], p["restated_by"]) for p in d["periods"]] == [
        ("23.09", "D21", None), ("24.09", "D22", "D23"), ("25.09", "D23", None)]
    energy, chemical = _seg_of(d, "エネルギー"), _seg_of(d, "ケミカル")
    assert energy["values"]["seg_net_sales"] == [200 * M, 120 * M, 180 * M]
    assert chemical["values"]["seg_net_sales"] == [None, 130 * M, 240 * M]
    assert energy["yoy"] == {"seg_net_sales": [None, 25.0, 50.0], "seg_profit": [None, 100.0, 20.0]}
    assert chemical["yoy"]["seg_profit"] == [None, None, -20.0]


def test_restated_values_are_hidden_before_they_were_filed_and_from_the_model(moved):
    with SessionLocal() as db:
        before = segment_table(db, MOVED, "quarterly", 8, datetime(2025, 1, 1))
        model = segment_table(db, MOVED, "quarterly", 8, model_basis=True)
    for d in (before, model):
        assert all(p["restated_by"] is None for p in d["periods"])
        assert _seg_of(d, "エネルギー")["values"]["seg_net_sales"][1] == 250 * M
