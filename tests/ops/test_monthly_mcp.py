from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m

NO_VALUES = {str(n): None for n in range(1, 13)}
TABLE = {
    "code": "72030", "year": 2026,
    "elements": [
        {"element": "全店 売上高", "unit": "yoy_index", "values": NO_VALUES | {"4": 101.0, "5": 99.95}},
        {"element": "閉店数", "unit": "number", "values": NO_VALUES | {"4": 0.0, "5": -1.5}},
    ],
}
LISTED = {
    "code": "138A0", "name": "光フードサービス", "years": [2024, 2026], "market": "グロース", "sector33": "小売業", "industry": "外食",
    "last_ingested_at": "2026-12-07T18:30:02", "is_new": True, "ingested_today": False, "all_store_yoy": 103.3,
    "existing_store_yoy": None, "latest_publication": {"date": "2026-12-07", "confidence": "exact", "year": 2026, "month": 11},
}


@pytest.fixture
def answer(monkeypatch):
    def put(payload, status=200):
        monkeypatch.setattr(m, "call_monthly_api", lambda *_: f"HTTP {status}\n{json.dumps(payload, ensure_ascii=False)}")
    return put


def _rows(text: str) -> list[dict[str, str]]:
    head, *rows = [line.split("\t") for line in text.splitlines()[1:]]
    return [dict(zip(head, r, strict=True)) for r in rows]


def test_monthly_get_keeps_zero_apart_from_a_missing_month(answer) -> None:
    answer(TABLE)
    text, is_error = m.call_tool("monthly_get", {"code": "7203", "year": 2026})
    assert not is_error
    blank = dict.fromkeys(NO_VALUES, "")
    assert _rows(text) == [
        {"element": "全店 売上高", "unit": "yoy_index", **blank, "4": "101", "5": "99.95"},
        {"element": "閉店数", "unit": "number", **blank, "4": "0", "5": "-1.5"},
    ]


def test_monthly_get_names_the_months_shown_by_assumption(answer) -> None:
    answer(TABLE)
    assert "仮置き" not in m.call_tool("monthly_get", {"code": "7203", "year": 2026})[0]
    answer({**TABLE, "assumed_months": [4, 5]})
    assert "仮置きで見せた月: 4・5" in m.call_tool("monthly_get", {"code": "7203", "year": 2026})[0]


def test_monthly_list_rows(answer) -> None:
    answer([LISTED, {**LISTED, "code": "72030", "latest_publication": None}])
    first, second = _rows(m.call_tool("monthly_list", {})[0])
    assert first == {
        "code": "138A0", "name": "光フードサービス", "years": "2024,2026", "market": "グロース", "sector33": "小売業", "industry": "外食",
        "all_store_yoy": "103.3", "existing_store_yoy": "", "latest_month": "2026-11", "published_on": "2026-12-07",
        "confidence": "exact",
    }
    assert (second["code"], second["latest_month"], second["published_on"], second["confidence"]) == ("72030", "", "", "")


@pytest.mark.parametrize(("name", "args"), [("monthly_list", {}), ("monthly_get", {"code": "7203", "year": 2026})])
def test_monthly_errors_keep_the_http_status_and_body(answer, name, args) -> None:
    answer({"error": {"code": "TABLE_NOT_FOUND"}}, 404)
    assert m.call_tool(name, args) == ('HTTP 404\n{"error": {"code": "TABLE_NOT_FOUND"}}', True)
