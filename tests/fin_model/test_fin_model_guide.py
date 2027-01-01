from __future__ import annotations

import re

import pytest

from app.api.model import MAX_DOC_BYTES
from app.fin_model.patch import SETTABLE_KEYS
from tests.fin_model.sample_model import GUIDE, engine_fixture, guide_example  # noqa: F401

CONTRACT_KEYS = {
    "top": ("schemaVersion", "meta", "horizon", "theses", "plAnchors", "actualOverrides", "rows", "scenarios", "nextQuarter"),
    "meta": ("code", "companyName", "asOfDate", "fiscalYearEndMonth", "consolidation", "sources", "title", "date",
             "url", "note"),
    "horizon": ("startQuarter", "actualThrough", "endQuarter", "currentFy"),
    "theses": ("id", "title", "hypothesis", "evidence", "nextQuarterCheck", "rowIds"),
    "anchor": ("formula", "basis", "value", "reason"),
    "rows": ("label", "block", "parentAnchor", "parentId", "kind", "unit", "agg", "values", "allowNull", "step"),
    "scenarios": ("description", "overrides"),
    "enums": ("consolidated", "non_consolidated", "pl_breakdown", "kpi", "input", "formula", "subtotal", "jpy_m", "jpy",
              "pct", "count", "days", "ratio", "sum", "end", "avg"),
    "db": ("market", "actuals", "quarters", "guidance", "postSaveQuarters", "price", "netShares", "netCashM"),
}
PL_ANCHORS = ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
FUNCTIONS = ("prev", "yoy", "lag", "val", "sum", "min", "max", "abs", "round", "if", "and", "or", "not", "coalesce",
             "market")
ISSUE_CODES = ("SCHEMA", "UNKNOWN_ROW", "CYCLE", "NULL_FORECAST", "DIV_ZERO", "RULER_FORMULA", "FORECAST_JUMP",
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
    phrases = ["32 四半期まで", "200 行まで", "2〜4 個", "2〜5 個", "1〜300 字", f"{MAX_DOC_BYTES:,} バイト",
               '`"2027-1Q"`', '`"FY27"`', "2026/8〜10", "`schemaVersion`"]
    assert [phrase for phrase in phrases if phrase not in text] == []


def test_手引きは_6600_字以下でツールの引数表と画面向けの内部構造を持たない():
    text = _text()
    assert len(text) <= 6600
    assert "## ツールと引数" not in text and "computed." not in text and "plan." not in text


def test_手引きは定規当てを避けドライバー分解と外部の根拠を求める():
    text = _text()
    phrases = ["定規当て", "前年比", "一定の利益率", "発生", "認識", "固定費", "変動費", "限界利益",
               "同業他社", "外部", "nextQuarterCheck"]
    assert [phrase for phrase in phrases if phrase not in text] == []


def _example_actuals() -> dict:
    sales = 823 * 1.03 * 3
    quarter = {"net_sales": sales, "gross_profit": sales * 0.4, "sga": 347.5, "operating_income": sales * 0.4 - 347.5}
    return {"quarters": {"2027-1Q": quarter, "2027-2Q": quarter}, "guidance": None, "postSaveQuarters": []}


def test_手引きの例は_error_も_warning_も無く_check_model_を通る(engine):
    example = guide_example()
    assert set(example) == set(CONTRACT_KEYS["top"]) - {"actualOverrides"}
    db_market = {"price": 1500.0, "asOfPrice": 1450.0, "netShares": 2_000_000.0, "marketCapM": 3000.0,
                 "cashM": 500.0, "debtM": 100.0, "netCashM": 400.0, "latestBsDate": "2026-09-30"}
    for market, actuals in ((None, None), (db_market, _example_actuals())):
        result = engine.check_model(example, market=market, actuals=actuals)
        assert result.saveable
        assert [issue.to_dict() for issue in result.issues] == []
    assert len(example["theses"]) in range(2, 5)
    assert all(anchor in example["plAnchors"] for anchor in PL_ANCHORS)


def test_手引きの例は実績期に仮定を書かず_予想期の人員は純増から連鎖する(engine):
    example = guide_example()
    model = engine.check_model(example).model
    quarters = model.plan["quarters"]
    actual = {q["id"] for q in quarters if q["isActual"]}
    actual |= {year["id"] for year in model.plan["annuals"] if set(year["quarterIds"]) & actual}
    assert [(row["id"], key) for row in example["rows"] if row["kind"] == "input" for key in row["values"] if key in actual] == []
    split = next(i for i, q in enumerate(quarters) if not q["isActual"])
    assert split >= 4
    first, later = quarters[split]["id"], [q["id"] for q in quarters[split + 1:]]
    base = engine.evaluate_model(model).computed["quarters"]["headcount"]
    pinned = engine.evaluate_model(model, overrides={"net_hires": {first: 100}}).computed["quarters"]["headcount"]
    assert all(pinned[q] > base[q] for q in later)


@pytest.mark.parametrize("field,value", [
    ("quarter", "2027-4Q"), ("rowId", "missing"), ("published", "2026-12-12"),
    ("published", "2026-11-31"), ("observed", " "), ("invalidate", ""),
])
def test_次Qの対象期と根拠を検証する(engine, field, value):
    doc = guide_example()
    focus = doc["nextQuarter"]
    item = focus if field == "quarter" else focus["drivers"][0]
    item[field] = value
    assert not engine.check_model(doc).saveable


def test_次Qの弱気強気は対象期の前提を変える(engine):
    doc = guide_example()
    model = engine.check_model(doc).model
    bear, base, bull = [
        engine.evaluate_model(model, scenario_id=s).computed["quarters"]["operating_income"]["2027-3Q"]
        for s in ("bear", None, "bull")
    ]
    assert bear < base < bull
    doc["scenarios"][0]["overrides"] = {"hire_growth": {"2027-4Q": -0.2}}
    assert not engine.check_model(doc).saveable


@pytest.mark.parametrize("field", ["nextQuarter", "scenarios"])
def test_旧形式の文書は受け付けない(engine, field):
    doc = guide_example()
    del doc[field]
    result = engine.check_model(doc)
    assert not result.saveable and any(field in issue.message for issue in result.issues)
