from __future__ import annotations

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

from app.fin_model import check_model
from tests.fin_model.sample_model import sample_doc


@pytest.fixture(autouse=True)
def _app_over_test_client(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    calls = []

    def app_request(base, method, path, params, timeout, body=None):
        calls.append((method, path))
        r = client.request(method, path, params=params, json=body)
        return r.status_code, r.text

    monkeypatch.setattr(et, "app_request", app_request)
    return calls


def _doc(code: str) -> dict:
    doc = sample_doc()
    doc["meta"]["code"] = code
    return doc


def _call(name: str, args: dict) -> tuple[str, bool]:
    return m.call_tool(name, args)


def _body(text: str) -> dict:
    head, _, body = text.partition("\n")
    assert head.startswith("HTTP "), text
    return json.loads(body)


def test_model_put_で保存して_model_get_で読み戻す(_app_over_test_client):
    text, err = _call("model_put", {"code": "2001", "doc": _doc("2001")})
    assert not err, text
    assert _body(text)["revision"] == 1
    assert ("PUT", "/api/stock/20010/model") in _app_over_test_client

    text, err = _call("model_get", {"code": "2001"})
    assert not err, text
    got = json.loads(text)
    assert got["doc"] == check_model(_doc("2001")).model.doc
    assert (got["revision"], got["revisions"], got["rows_shown"]) == (1, [1], len(sample_doc()["rows"]))

    got = json.loads(_call("model_get", {"code": "2001", "section": "dcf"})[0])
    assert {row["sectionId"] for row in got["doc"]["rows"]} == {"dcf"}
    assert got["rows_total"] == len(sample_doc()["rows"])
    got = json.loads(_call("model_get", {"code": "2001", "rows": ["wacc", "revenue"]})[0])
    assert [row["id"] for row in got["doc"]["rows"]] == ["revenue", "wacc"]


def test_model_put_の検証落ちは_isError_で_issue_を全部返す():
    doc = _doc("2002")
    doc["rows"][7]["formula"] = "prev(revenue) * (1 + nothing)"
    doc["kpiCards"][0]["rowId"] = "ghost"
    text, err = _call("model_put", {"code": "2002", "doc": doc})
    assert err
    assert text.startswith("HTTP 422")
    rows = {i.get("rowId") for i in _body(text)["error"]["issues"]}
    assert {"revenue", "ghost"} <= rows
    assert _call("model_get", {"code": "2002"})[1]


def test_model_put_の_dry_run_は保存しない():
    text, err = _call("model_put", {"code": "2003", "doc": _doc("2003"), "dry_run": True})
    assert not err
    assert (_body(text)["saved"], _body(text)["revision"]) == (False, None)
    text, err = _call("model_get", {"code": "2003"})
    assert err and text.startswith("HTTP 404")


def test_model_compute_は行と期の表と_scenario_と_overrides_を返す():
    _call("model_put", {"code": "2004", "doc": _doc("2004")})
    base = check_model(_doc("2004")).computed
    text, err = _call("model_compute", {"code": "2004", "rows": ["revenue", "share_price"]})
    assert not err, text
    lines = text.splitlines()
    assert lines[2].split("\t") == ["id", "label", "unit", "FY25", "FY26", "FY27E", "FY28E", "FY29E"]
    revenue = next(line for line in lines if line.startswith("revenue\t")).split("\t")
    assert float(revenue[5]) == pytest.approx(base["revenue"]["FY27E"])
    price = next(line for line in lines if line.startswith("share_price\t")).split("\t")
    assert float(price[3]) == pytest.approx(base["share_price"])
    assert lines[-1] == "なし"

    bull = _call("model_compute", {"code": "2004", "rows": ["revenue"], "scenario": "bull"})[0]
    assert "シナリオ bull" in bull
    assert float(next(line for line in bull.splitlines() if line.startswith("revenue\t")).split("\t")[5]) == pytest.approx(1150)

    pinned = _call("model_compute", {"code": "2004", "rows": ["revenue"], "overrides": {"revenue": {"FY27E": 5000}}})[0]
    assert next(line for line in pinned.splitlines() if line.startswith("revenue\t")).split("\t")[5] == "5000"

    text, err = _call("model_compute", {"code": "2004", "overrides": {"ghost": 1}})
    assert not err
    assert "UNKNOWN_ROW\tghost" in text
    assert _call("model_compute", {"code": "2004", "scenario": "nope"})[1]


def test_model_patch_で行を直し_model_list_に最新の版が出る():
    _call("model_put", {"code": "2005", "doc": _doc("2005")})
    text, err = _call("model_patch", {"code": "2005", "delete_rows": ["revenue_yoy"], "revision": 1})
    assert not err, text
    assert (_body(text)["revision"], _body(text)["changes"]["deleted"]) == (2, ["revenue_yoy"])
    text, err = _call("model_patch", {"code": "2005", "delete_rows": ["capex"], "revision": 1})
    assert err and text.startswith("HTTP 409")
    listed = _call("model_list", {})[0].splitlines()
    assert listed[0] == "code\tname\tas_of_date\trevision\tsaved_at"
    row = next(line for line in listed if line.startswith("20050\t")).split("\t")
    assert row[1:4] == ["見本株式会社", "2026-12-11", "2"]


def test_model_guide_は手引きの本文を返す():
    text, err = _call("model_guide", {})
    assert not err
    assert text.startswith("# 財務モデルの書き方")
    assert "NULL_FORECAST" in text


def test_書き込みのツールの引数の誤りは呼ぶ前に断る(_app_over_test_client):
    assert _call("model_put", {"code": "2006", "doc": "{}"})[1]
    assert _call("model_patch", {"code": "2006"})[1]
    assert _call("model_put", {"code": "2006", "doc": {}, "dry_run": "yes"})[1]
    assert _app_over_test_client == []
