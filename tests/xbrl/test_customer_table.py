from __future__ import annotations

from datetime import date, datetime

import pytest

from app.db import SessionLocal
from app.models import Stock, XbrlFiling, XbrlMajorCustomer, XbrlMajorCustomerStatus
from app.xbrl.customers import customer_table

NOW = datetime(2026, 1, 1)
M = 1_000_000
CODE = "12340"


def _filing(db, fid, end_year, submitted, code=CODE, amendment=False):
    db.add(XbrlFiling(id=fid, code=code, source="edinet", doc_id=f"D{fid}", doc_type="annual", period_type="FY",
                      fiscal_year_end=date(end_year, 3, 31), submitted_at=submitted, raw_path=f"edinet:D{fid}",
                      parse_status="parsed", created_at=NOW, accounting_standard="JPGAAP", is_amendment=amendment))


def _status(db, fid, status, end_year=None, sales=None, code=CODE, consolidated=True, reason=None, guessed=False):
    start, end = (date(end_year - 1, 4, 1), date(end_year, 3, 31)) if end_year else (None, None)
    db.add(XbrlMajorCustomerStatus(code=code, filing_id=fid, status=status, reason=reason, period_start=start,
                                   period_end=end, is_consolidated=consolidated, unit_yen=M if sales else None,
                                   unit_guessed=guessed, sales_yen=sales * M if sales else None, generated_at=NOW))


def _customers(db, fid, end_year, rows, code=CODE):
    for seq, (name, segment, value) in enumerate(rows):
        db.add(XbrlMajorCustomer(code=code, filing_id=fid, seq=seq, name=name, segment=segment, value=value * M,
                                 period_end=date(end_year, 3, 31), is_consolidated=True, generated_at=NOW))


@pytest.fixture(scope="module", autouse=True)
def seeded(_fresh_db_per_file):
    db = SessionLocal()
    for code, name in ((CODE, "テスト"), ("55550", "空"), ("77770", "個別")):
        db.add(Stock(code=code, name=name))
    _filing(db, 1, 2021, datetime(2021, 6, 25, 15))
    _status(db, 1, "no_table", reason="no_element")
    _filing(db, 2, 2022, datetime(2022, 6, 25, 15))
    _status(db, 2, "failed", 2022, reason="table_unread")
    _filing(db, 3, 2023, datetime(2023, 6, 25, 15))
    _status(db, 3, "parsed", 2023, sales=1000)
    _customers(db, 3, 2023, [("Apple Inc.", "電子部品", 300), ("トヨタ自動車㈱", "自動車", 150)])
    _filing(db, 4, 2024, datetime(2024, 6, 25, 15))
    _status(db, 4, "parsed", 2024, sales=1000)
    _customers(db, 4, 2024, [("Apple Inc.", "電子部品", 250)])
    _filing(db, 5, 2024, datetime(2024, 8, 9, 15), amendment=True)
    _status(db, 5, "parsed", 2024, sales=1200, guessed=True)
    _customers(db, 5, 2024, [("Apple Inc.", "電子部品", 360), ("Apple Inc.", "装置", 60), ("トヨタ自動車株式会社", "自動車", 130)])
    _filing(db, 6, 2025, datetime(2025, 6, 25, 15))
    _status(db, 6, "none", 2025, reason="該当事項はありません。")
    _filing(db, 7, 2026, datetime(2026, 6, 25, 15))
    _status(db, 7, "parsed", 2026, sales=2000)
    _customers(db, 7, 2026, [("任天堂㈱", "ゲーム", 200), ("Apple  Inc.", "電子部品", 400)])
    _filing(db, 8, 2026, datetime(2026, 6, 25, 15), code="77770")
    _status(db, 8, "mismatch", 2026, code="77770", consolidated=False, sales=10, reason="A社=20000000 sales=10000000")
    db.commit()
    db.close()


def _table(code=CODE, periods=8):
    with SessionLocal() as db:
        return customer_table(db, code, periods)


def _row(d, name):
    return next(r for r in d["customers"] if r["name"] == name)


def test_one_column_per_year_from_the_newest_filing_with_the_status_of_each_year():
    d = _table()
    assert (d["code"], d["name"], d["consolidated"]) == (CODE, "テスト", True)
    assert [(p["label"], p["status"], p["doc_id"], p["sales"]) for p in d["periods"]] == [
        ("21.03", "no_table", "D1", None), ("22.03", "failed", "D2", None), ("23.03", "parsed", "D3", 1000 * M), ("24.03", "parsed", "D5", 1200 * M),
        ("25.03", "none", "D6", None), ("26.03", "parsed", "D7", 2000 * M)]
    assert d["periods"][3]["unit_guessed"] is True
    assert d["periods"][4] == {
        "period_start": "2024-04-01", "period_end": "2025-03-31", "label": "25.03", "period_type": "FY",
        "status": "none", "reason": "該当事項はありません。", "sales": None, "unit_guessed": False, "source_label": "有報",
        "doc_id": "D6", "submitted_at": "2025-06-25 15:00", "accounting_standard": "JPGAAP"}


def test_customers_are_matched_by_the_name_without_spaces_and_ordered_by_the_latest_sales():
    d = _table()
    assert [(r["name"], r["segment"]) for r in d["customers"]] == [
        ("Apple  Inc.", "電子部品"), ("任天堂㈱", "ゲーム"), ("トヨタ自動車株式会社", "自動車"), ("トヨタ自動車㈱", "自動車")]
    assert _row(d, "Apple  Inc.")["key"] == "AppleInc."
    assert _row(d, "Apple  Inc.")["values"] == [None, None, 300 * M, 420 * M, None, 400 * M]
    assert _row(d, "Apple  Inc.")["share"] == [None, None, 30.0, 35.0, None, 20.0]
    assert _row(d, "トヨタ自動車㈱")["values"] == [None, None, 150 * M, None, None, None]
    assert _table(periods=3)["customers"][0]["segment"] == "電子部品"


def test_periods_limit_and_customers_outside_it_are_dropped():
    d = _table(periods=2)
    assert [p["label"] for p in d["periods"]] == ["25.03", "26.03"]
    assert [r["name"] for r in d["customers"]] == ["Apple  Inc.", "任天堂㈱"]
    assert _row(d, "任天堂㈱") == {"key": "任天堂㈱", "name": "任天堂㈱", "segment": "ゲーム",
                                 "values": [None, 200 * M], "share": [None, 10.0]}


def test_empty_and_mismatch_only():
    assert _table("55550") == {"code": "55550", "name": "空", "consolidated": True, "periods": [], "customers": []}
    d = _table("77770")
    assert [(p["status"], p["reason"], p["sales"]) for p in d["periods"]] == [("mismatch", "A社=20000000 sales=10000000", None)]
    assert (d["customers"], d["consolidated"]) == ([], False)


def test_api(c):
    d = c.get("/api/stock/1234/customers?periods=2").json()
    assert [(p["label"], p["status"], p["irregular"]) for p in d["periods"]] == [("25.03", "none", False), ("26.03", "parsed", False)]
    assert d["customers"][0]["values"] == [None, 400 * M]
    assert c.get("/api/stock/5555/customers").json()["periods"] == []
    assert c.get("/api/stock/9999/customers").status_code == 404
    assert c.get("/api/stock/xx/customers").status_code == 400
    for q in ("periods=0", "periods=21"):
        assert c.get(f"/api/stock/1234/customers?{q}").status_code == 422
