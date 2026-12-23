from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools as et

from app.db import SessionLocal
from app.main import app
from app.models import Stock
from tests.xbrl.test_customer_table import _customers, _filing, _status


@pytest.fixture(scope="module", autouse=True)
def _seeded() -> None:
    db = SessionLocal()
    try:
        db.add_all([Stock(code="12340", name="テスト"), Stock(code="55550", name="空")])
        _filing(db, 1, 2024, datetime(2024, 6, 25, 15))
        _status(db, 1, "parsed", 2024, sales=1000, guessed=True)
        _customers(db, 1, 2024, [("Apple Inc.", "電子部品", 300), ("トヨタ自動車㈱", None, 150)])
        _filing(db, 2, 2025, datetime(2025, 6, 25, 15))
        _status(db, 2, "none", 2025, reason="該当事項はありません。")
        _filing(db, 3, 2026, datetime(2026, 6, 25, 15))
        _status(db, 3, "parsed", 2026, sales=2000)
        _customers(db, 3, 2026, [("Apple Inc.", "電子部品", 400)])
        db.commit()
    finally:
        db.close()


@pytest.fixture
def get_json():
    client = TestClient(app)

    def get(path, params, timeout):
        r = client.get(path, params=params)
        r.raise_for_status()
        return r.json()
    return get


def test_customers_are_a_tsv_with_each_year_and_its_share(get_json) -> None:
    lines = et.tool_major_customers({}, get_json, "12340").splitlines()
    assert lines[:5] == [
        "1234 テスト 主要な顧客（有報） 百万円・売上比%",
        "列: 24.03=D1 / 25.03=D2 / 26.03=D3",
        "顧客名は書類のまま（書き方が変わると別の行になる）",
        "24.03: 表に単位が無く、売上との比で単位を当てた",
        "25.03: 10% 以上の顧客なし（または記載の省略）（該当事項はありません。）",
    ]
    assert [line.split("\t") for line in lines[5:]] == [
        ["顧客", "セグメント", "24.03", "%", "25.03", "%", "26.03", "%"],
        ["Apple Inc.", "電子部品", "300", "30.0", "", "", "400", "20.0"],
        ["トヨタ自動車㈱", "", "150", "15.0", "", "", "", ""],
    ]


def test_years_with_the_same_note_share_one_line() -> None:
    def period(label, status, reason=None):
        return {"label": label, "doc_id": f"D{label}", "status": status, "reason": reason, "unit_guessed": False}

    none = "該当事項はありません。"
    text = et.tool_major_customers({}, lambda *_: {"consolidated": True, "customers": [], "periods": [
        period("22.03", "none", none), period("23.03", "none", "秘密保持契約のため省略。"), period("24.03", "no_table"),
        period("25.03", "none", none)]}, "12340")
    assert text.splitlines()[3:] == [
        "22.03・25.03: 10% 以上の顧客なし（または記載の省略）（該当事項はありません。）",
        "23.03: 10% 以上の顧客なし（または記載の省略）（秘密保持契約のため省略。）",
        "24.03: 主要な顧客の記載が見つからない",
    ]


def test_years_limit_and_no_filings(get_json) -> None:
    assert et.tool_major_customers({"years": 1}, get_json, "12340").splitlines()[1] == "列: 26.03=D3"
    assert et.tool_major_customers({}, get_json, "55550") == "5555: 有報の主要な顧客を読んだ年が無い"
    with pytest.raises(ValueError):
        et.tool_major_customers({"years": 0}, get_json, "12340")
