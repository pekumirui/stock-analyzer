from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import holder_tools
import log_mcp as m


def _holder(name: str | None, ratio: float | None, prev: float | None, purpose: str | None = "純投資") -> dict[str, Any]:
    return {"filer_edinet_code": "E12345", "filer_name": name, "holding_ratio": ratio, "holding_ratio_prev": prev,
            "obligation_date": "2026-12-01", "file_date": "2026-12-08", "purpose": purpose,
            "history": [{"date": "2020-01-01", "ratio": 0.3}]}


TREASURY = {"report_month": "2026-11", "issued_shares": 10_000_000, "treasury_shares": 250_000, "treasury_ratio": 0.025,
            "active": [{"resolution_date": "2026-08-07", "acquire_to": "2027-03-31", "limit_shares": 500_000,
                        "cumulative_shares": 125_000, "progress_shares": 0.25}]}


def _filing(doc_id: str, as_of: str) -> dict[str, Any]:
    return {"doc_id": doc_id, "doc_type": "annual", "is_amendment": True, "as_of": as_of,
            "submitted_date": "2026-06-25", "recorded": False}


def _text(holders: list[dict[str, Any]], treasury: dict[str, Any] | None, major: dict[str, Any] | None = None) -> str:
    def get_json(path: str, params: Any, _timeout: int) -> Any:
        assert (path, params) == ("/api/stock/72030/holders", None)
        return {"code": "72030", "large_holders": holders, "major_shareholders": major, "treasury": treasury}

    return holder_tools.tool_stock_holders(get_json, "72030")


def test_lists_holders_buybacks_and_treasury_shares() -> None:
    text = _text([_holder("甲投資", 0.0812, 0.0705), _holder(None, 0.0523, None, None), _holder("乙銀行", 0.0421, 0.0533)], TREASURY)
    assert text == (
        "7203 大量保有報告 3 件（提出者ごとの最新。保有割合の大きい順で、5% を下回った提出者は後ろ）\n"
        "提出者\t保有割合%\t前回との差\t義務発生日\t提出日\t5%未満\t保有目的\n"
        "甲投資\t8.12\t+1.07\t2026-12-01\t2026-12-08\t\t純投資\n"
        "E12345\t5.23\t\t2026-12-01\t2026-12-08\t\t\n"
        "乙銀行\t4.21\t-1.12\t2026-12-01\t2026-12-08\tはい\t純投資\n"
        "\n"
        "## 大株主\n"
        "有価証券報告書・半期報告書は無い\n"
        "\n"
        "## 自己株（2026-11 の自己株券買付状況報告書）\n"
        "発行済 10,000,000 株 / 自己株 250,000 株（2.50%）\n"
        "\n"
        "## 取得期間中の自社株買い\n"
        "決議日\t取得の期限\t取得枠の株数\t累計の取得株数\t進み具合%\n"
        "2026-08-07\t2027-03-31\t500,000\t125,000\t25.0"
    )


def test_says_when_there_is_nothing() -> None:
    text = _text([], None)
    assert "大量保有報告 0 件" in text and "提出者\t" not in text
    assert "自己株券買付状況報告書は無い" in text
    assert "取得期間中の自社株買いは無い" in _text([], {**TREASURY, "active": []})


def test_says_when_no_filing_has_major_shareholders() -> None:
    major = {"latest": None, "newer_unrecorded": [_filing("S100AAAA", "2026-03-31"), _filing("S100BBBB", "2025-03-31")],
             "previous": None, "holders": [], "dropped": [], "splits": []}
    assert ("## 大株主\n大株主は未収録: 2026-03-31 時点の訂正有価証券報告書 S100AAAA（2026-06-25 提出） など 2 件\n"
            in _text([], None, major))


def test_code_is_checked_and_analysts_can_use_it() -> None:
    text, err = m.call_tool("stock_holders", {"code": "../etc"})
    assert err and "code" in text
    assert "stock_holders" in m.ANALYST_TOOLS
