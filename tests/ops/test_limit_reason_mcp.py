from __future__ import annotations

from datetime import date, datetime
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools as et
import log_mcp as m

from app.db import SessionLocal, init_db, upsert
from app.models import DailyPrice, LimitMoveReason, Stock, TdnetDisclosure


@pytest.fixture(autouse=True)
def _app_over_test_client(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)

    def app_request(base, method, path, params, timeout, body=None):
        r = client.request(method, path, params=params, json=body)
        return r.status_code, r.text

    monkeypatch.setattr(et, "app_request", app_request)


def _body(text: str) -> dict:
    head, _, body = text.partition("\n")
    assert head.startswith("HTTP "), text
    return json.loads(body)


def test_limit_reason_mcp_roundtrip() -> None:
    init_db()
    db = SessionLocal()
    try:
        db.query(LimitMoveReason).delete()
        db.query(TdnetDisclosure).delete()
        db.query(DailyPrice).delete()
        db.query(Stock).delete()
        db.commit()
        upsert(db, Stock, [
            {"code": "44980", "name": "サイバートラスト", "market": "グロース", "sector33": "情報・通信業", "product_category": "011"},
            {"code": "55550", "name": "ストップ安社", "market": "スタンダード", "sector33": "小売業", "product_category": "011"},
        ])
        upsert(db, DailyPrice, [
            {"code": "44980", "date": date(2026, 12, 18), "close": 2226.0, "adj_close": 2226.0},
            {"code": "44980", "date": date(2026, 12, 21), "close": 2726.0, "adj_close": 2726.0, "upper_limit": 1},
            {"code": "55550", "date": date(2026, 12, 18), "close": 1000.0, "adj_close": 1000.0},
            {"code": "55550", "date": date(2026, 12, 21), "close": 800.0, "adj_close": 800.0, "lower_limit": 1},
        ])
        upsert(db, TdnetDisclosure, [{
            "disclosure_no": "20261221009999",
            "code": "44980",
            "disclosed_at": datetime(2026, 12, 21, 15, 30),
            "title": "大型セキュリティ案件の受注に関するお知らせ",
            "origin": "tdnet_list",
        }])
    finally:
        db.close()

    text, err = m.call_tool("limit_reason_list", {"date": "2026-12-21"})
    assert not err
    assert "44980\tサイバートラスト" in text
    assert "20261221009999" in text

    bad_arg, err = m.call_tool("limit_reason_put", {"code": "4498", "date": "2026-12-21", "reason": "x", "author_ai": "Gemini Carbon", "unknown": 1})
    assert err and "知らない引数" in bad_arg

    put_txt, err = m.call_tool("limit_reason_put", {
        "code": "4498",
        "date": "2026-12-21",
        "reason": "官公庁向け大型セキュリティ案件の受注を発表",
        "sources": [{"title": "大型セキュリティ案件の受注に関するお知らせ", "url": "/api/stock/pdf/20261221009999", "date": "2026-12-21"}],
        "author_ai": "Gemini Carbon",
    })
    assert not err
    saved = _body(put_txt)
    assert saved["saved"] is True and saved["code"] == "44980"

    miss_txt, err = m.call_tool("limit_reason_list", {"date": "2026-12-21", "missing_only": True})
    assert not err
    assert "44980" not in miss_txt and "55550" in miss_txt

    del_txt, err = m.call_tool("limit_reason_delete", {"id": saved["id"]})
    assert not err and _body(del_txt)["deleted"] is True
