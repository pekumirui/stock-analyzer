from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

from app.api.model import MAX_DOC_BYTES, SETTABLE_KEYS
from tests.fin_model.v2_engine import GUIDE, real_v2_engine_or_fake_while_v1, guide_example  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m
import model_tools

CONTRACT_KEYS = {
    "top": ("schemaVersion", "meta", "horizon", "theses", "plAnchors", "actualOverrides", "rows", "scenarios"),
    "meta": ("code", "companyName", "asOfDate", "fiscalYearEndMonth", "consolidation", "sources", "title", "date",
             "url", "note"),
    "horizon": ("startQuarter", "actualThrough", "endQuarter", "currentFy"),
    "theses": ("id", "title", "hypothesis", "evidence", "nextQuarterCheck", "rowIds"),
    "anchor": ("formula", "basis", "value", "reason"),
    "rows": ("label", "block", "parentAnchor", "parentId", "kind", "unit", "agg", "values", "allowNull", "step"),
    "scenarios": ("description", "overrides"),
    "enums": ("consolidated", "non_consolidated", "pl_breakdown", "kpi", "input", "formula", "subtotal", "jpy_m", "jpy",
              "pct", "count", "days", "ratio", "sum", "end", "avg"),
    "market": ("price", "asOfPrice", "netShares", "marketCapM", "cashM", "debtM", "netCashM", "latestBsDate"),
    "actuals": ("quarters", "guidance", "postSaveQuarters", "ranges"),
    "computed": ("annuals", "backfit", "valuations", "isActual", "quarterIds", "hasForecast", "modeled", "diff",
                 "salesRatioDiff", "per", "evM", "evEbit", "guidanceDiff"),
}
PL_ANCHORS = ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
FUNCTIONS = ("prev", "yoy", "lag", "val", "sum", "min", "max", "abs", "round", "if", "and", "or", "not", "coalesce",
             "market")
ISSUE_CODES = ("SCHEMA", "UNKNOWN_ROW", "CYCLE", "NULL_FORECAST", "DIV_ZERO", "BACKFIT_DRIFT", "RULER_FORMULA",
               "MODEL_INVALID", "VERSION_MISMATCH")


def _text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def _names_inside_backticks() -> set[str]:
    return {word for span in re.findall(r"`([^`]+)`", _text()) for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", span)}


@pytest.mark.parametrize("group", sorted(CONTRACT_KEYS))
def test_手引きに契約のキーが全部出てくる(group):
    assert [key for key in CONTRACT_KEYS[group] if key not in _names_inside_backticks()] == []


def test_手引きに_PL_アンカーと関数と_issue_code_が全部出てくる():
    text = _text()
    assert [a for a in PL_ANCHORS if f"`{a}`" not in text] == []
    assert [f for f in FUNCTIONS if f"`{f}(" not in text and f"`{f}`" not in text] == []
    assert [code for code in ISSUE_CODES if f"`{code}`" not in text] == []
    assert [key for key in SETTABLE_KEYS if f"`{key}`" not in text] == []


def test_手引きの上限と識別子の規則は契約と同じ():
    text = _text()
    phrases = ["32 四半期まで", "200 行まで", "2〜4 個", "0〜5 個", "1〜300 字", f"{MAX_DOC_BYTES:,} バイト",
               '`"2027-1Q"`', '`"FY27"`', "2026/8〜10", "`schemaVersion`"]
    assert [phrase for phrase in phrases if phrase not in text] == []


def test_手引きに_7_ツールの全引数が出てくる():
    schemas = {tool["name"]: tool["inputSchema"] for tool in m.tools_list() if tool["name"] in model_tools.TOOL_NAMES}
    assert sorted(schemas) == sorted(model_tools.TOOL_NAMES)
    text = _text()
    assert [name for name in model_tools.TOOL_NAMES if f"### {name}" not in text] == []
    missing = [(name, prop) for name, schema in schemas.items() for prop in schema.get("properties") or {}
               if f"| `{prop}` |" not in text.split(f"### {name}\n", 1)[1].split("\n### ", 1)[0]]
    assert missing == []
    assert "sensitivity" not in text


def test_手引きは定規当てを避けドライバー分解とバックフィットと外部の根拠を求める():
    text = _text()
    phrases = ["定規当て", "前年比", "一定の利益率", "発生", "認識", "固定費", "変動費", "限界利益", "バックフィット残差",
               "同業他社", "外部", "nextQuarterCheck"]
    assert [phrase for phrase in phrases if phrase not in text] == []


def test_手引きの例は_error_無しで_check_model_を通り_定規当ての警告も出ない(engine):
    example = guide_example()
    assert set(example) == set(CONTRACT_KEYS["top"]) - {"actualOverrides"}
    for market in (None, {"price": 1500.0, "asOfPrice": 1450.0, "netShares": 2_000_000.0, "marketCapM": 3000.0,
                          "cashM": 500.0, "debtM": 100.0, "netCashM": 400.0, "latestBsDate": "2026-09-30"}):
        result = engine.check_model(example, market=market, actuals=None)
        assert result.saveable, [issue.to_dict() for issue in result.issues]
        codes = {issue.code for issue in result.issues}
        assert not codes & {"RULER_FORMULA", "NULL_FORECAST", "SCHEMA"}
    assert len(example["theses"]) in range(2, 5)
    assert all(anchor in example["plAnchors"] for anchor in PL_ANCHORS)
