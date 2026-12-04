from __future__ import annotations

from datetime import date, datetime

import pytest

from app.db import SessionLocal
from app.models import Stock, XbrlFiling, XbrlGeoRegion, XbrlGeoStatus
from app.xbrl.regions import region_table

NOW = datetime(2026, 1, 1)
M = 1_000_000
CODE = "12340"


def _year(end_year: int) -> tuple[date, date]:
    return date(end_year - 1, 4, 1), date(end_year, 3, 31)


def _filing(db, fid, end_year, submitted, code=CODE, amendment=False):
    db.add(XbrlFiling(id=fid, code=code, source="edinet", doc_id=f"D{fid}", doc_type="annual", period_type="FY",
                      fiscal_year_end=date(end_year, 3, 31), submitted_at=submitted, raw_path=f"edinet:D{fid}",
                      parse_status="parsed", created_at=NOW, accounting_standard="JPGAAP", is_amendment=amendment))


def _status(db, fid, status, end_year=None, total=None, code=CODE, consolidated=True, metric="revenue"):
    start, end = _year(end_year) if end_year else (None, None)
    db.add(XbrlGeoStatus(code=code, filing_id=fid, metric=metric, status=status, period_start=start, period_end=end,
                         is_consolidated=consolidated, total_yen=total * M if total else None, generated_at=NOW))


def _regions(db, fid, end_year, rows, metric="revenue"):
    start, end = _year(end_year)
    for seq, (label, domestic, in_sum, value) in enumerate(rows):
        total = label in ("合計", "計")
        db.add(XbrlGeoRegion(code=CODE, filing_id=fid, metric=metric, seq=seq, region_label=label, raw_label=label,
                             is_domestic=None if total else domestic, is_total=total, in_sum=in_sum, value=value * M,
                             period_start=start, period_end=end, is_consolidated=True, generated_at=NOW))


@pytest.fixture(scope="module", autouse=True)
def seeded(_fresh_db_per_file):
    db = SessionLocal()
    for code, name in ((CODE, "テスト"), ("55550", "空"), ("77770", "国内"), ("66660", "地域セグメント")):
        db.add(Stock(code=code, name=name))
    _filing(db, 1, 2021, datetime(2021, 6, 25, 15))
    _status(db, 1, "no_table")
    _filing(db, 2, 2022, datetime(2022, 6, 25, 15))
    _status(db, 2, "failed", 2022)
    _filing(db, 3, 2023, datetime(2023, 6, 25, 15))
    _status(db, 3, "parsed", 2023, total=900)
    _regions(db, 3, 2023, [("日本", True, True, 600), ("北米", False, True, 300), ("合計", None, False, 900)])
    _status(db, 3, "parsed", 2023, total=5000, metric="ppe")
    _regions(db, 3, 2023, [("日本", True, True, 5000)], metric="ppe")
    _filing(db, 4, 2024, datetime(2024, 6, 25, 15))
    _status(db, 4, "parsed", 2024, total=1000)
    _regions(db, 4, 2024, [("日本", True, True, 650), ("北米", False, True, 350), ("合計", None, False, 1000)])
    _filing(db, 5, 2024, datetime(2024, 8, 9, 15), amendment=True)
    _status(db, 5, "parsed", 2024, total=1200)
    _regions(db, 5, 2024, [("日本", True, True, 700), ("北米", False, True, 400), ("アジア", False, True, 100),
                           ("計", None, False, 1200)])
    _filing(db, 6, 2025, datetime(2025, 6, 25, 15))
    _status(db, 6, "omitted_domestic_90", 2025)
    _filing(db, 7, 2026, datetime(2026, 6, 25, 15))
    _status(db, 7, "parsed", 2026, total=1300)
    _regions(db, 7, 2026, [("日本", True, True, 800), ("米州", False, True, 500), ("うち米国", False, False, 400)])
    _filing(db, 8, 2026, datetime(2026, 6, 25, 15), code="77770")
    _status(db, 8, "omitted_domestic_90", 2026, code="77770", consolidated=False)
    _filing(db, 9, 2026, datetime(2026, 6, 25, 15), code="66660")
    _status(db, 9, "in_segments", 2026, code="66660")
    db.commit()
    db.close()


def _table(code=CODE, periods=8):
    with SessionLocal() as db:
        return region_table(db, code, periods)


def _row(d, label):
    return next(r for r in d["regions"] if r["label"] == label)


def test_one_column_per_year_from_the_newest_filing_keeping_unread_years():
    d = _table()
    assert (d["code"], d["name"], d["consolidated"]) == (CODE, "テスト", True)
    assert [(p["label"], p["status"], p["doc_id"]) for p in d["periods"]] == [
        ("21.03", "no_table", "D1"), ("22.03", "failed", "D2"), ("23.03", "parsed", "D3"),
        ("24.03", "parsed", "D5"), ("25.03", "omitted_domestic_90", "D6"), ("26.03", "parsed", "D7")]
    assert d["periods"][-1] == {
        "period_start": "2025-04-01", "period_end": "2026-03-31", "label": "26.03", "period_type": "FY",
        "status": "parsed", "source_label": "有報", "doc_id": "D7", "submitted_at": "2026-06-25 15:00",
        "accounting_standard": "JPGAAP"}
    assert d["periods"][0]["period_start"] is None


def test_regions_match_by_label_and_follow_the_latest_order():
    d = _table()
    assert [(r["label"], r["kind"], r["is_domestic"]) for r in d["regions"]] == [
        ("日本", "region", True), ("米州", "region", False), ("うち米国", "subtotal", False),
        ("北米", "region", False), ("アジア", "region", False)]
    assert _row(d, "日本")["values"] == [None, None, 600 * M, 700 * M, None, 800 * M]
    assert _row(d, "北米")["values"] == [None, None, 300 * M, 400 * M, None, None]
    assert _row(d, "米州")["values"] == [None] * 5 + [500 * M]


def test_share_yoy_overseas_and_total():
    d = _table()
    assert _row(d, "日本")["share"] == [None, None, 66.7, 58.3, None, 61.5]
    assert _row(d, "日本")["yoy"] == [None, None, None, 16.7, None, None]
    assert _row(d, "うち米国")["share"][-1] == 30.8
    assert d["overseas"] == {"values": [None, None, 300 * M, 500 * M, None, 500 * M],
                             "share": [None, None, 33.3, 41.7, None, 38.5]}
    assert d["total"] == {"values": [None, None, 900 * M, 1200 * M, None, 1300 * M]}


def test_periods_limit_keeps_yoy_from_earlier_columns():
    d = _table(periods=3)
    assert [p["label"] for p in d["periods"]] == ["24.03", "25.03", "26.03"]
    assert _row(d, "日本")["yoy"] == [16.7, None, None]
    two = _table(periods=2)
    assert [r["label"] for r in two["regions"]] == ["日本", "米州", "うち米国"]


def test_empty_and_omitted_only():
    empty = _table("55550")
    assert (empty["periods"], empty["regions"], empty["overseas"], empty["total"]) == (
        [], [], {"values": [], "share": []}, {"values": []})
    domestic = _table("77770")
    assert [p["status"] for p in domestic["periods"]] == ["omitted_domestic_90"]
    assert (domestic["regions"], domestic["consolidated"], domestic["overseas"]["share"]) == ([], False, [None])


def test_api(c):
    d = c.get("/api/stock/1234/regions?periods=2").json()
    assert [(p["label"], p["irregular"]) for p in d["periods"]] == [("25.03", False), ("26.03", False)]
    assert c.get("/api/stock/5555/regions").json()["periods"] == []
    assert c.get("/api/stock/9999/regions").status_code == 404
    assert c.get("/api/stock/xx/regions").status_code == 400
    for q in ("periods=0", "periods=21"):
        assert c.get(f"/api/stock/1234/regions?{q}").status_code == 422


def test_years_given_in_the_segments_keep_their_status():
    d = _table("66660")
    assert [(p["label"], p["status"]) for p in d["periods"]] == [("26.03", "in_segments")]
    assert (d["regions"], d["total"]["values"], d["overseas"]["share"]) == ([], [None], [None])
