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
import model_tools

from app.fin_model import Facts, check_model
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
    assert got["doc"] == check_model(_doc("2001"), Facts()).model.doc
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
    base = check_model(_doc("2004"), Facts()).computed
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
    assert listed[0] == "code\tname\tas_of_date\trevision\tsaved_at\tcreator_ai\tauthor_ai"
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


def _guide_args() -> dict[str, list[str]]:
    import re

    text = _call("model_guide", {})[0]
    section = text.split("## ツールと引数", 1)[1].split("\n## ", 1)[0]
    parts = re.split(r"^### (model_[a-z]+)$", section, flags=re.M)
    return {name: re.findall(r"^\| `([a-z_]+)` \|", body, flags=re.M) for name, body in zip(parts[1::2], parts[2::2])}


def test_手引きのツールと引数の節はツールの_inputSchema_と同じ引数を並べる():
    listed = _guide_args()
    schemas = {tool["name"]: tool["inputSchema"] for tool in m.tools_list() if tool["name"] in model_tools.TOOL_NAMES}
    assert sorted(listed) == sorted(model_tools.TOOL_NAMES)
    assert {name: sorted(args) for name, args in listed.items()} == {
        name: sorted(schema.get("properties") or {}) for name, schema in schemas.items()}


@pytest.mark.parametrize(("tool", "args", "named"), [
    ("model_put", {"code": "2007", "document": {}, "dry_run": True}, "document（近い引数: doc）"),
    ("model_compute", {"code": "2007", "sensitivty": True}, "sensitivty（近い引数: sensitivity）"),
    ("model_patch", {"code": "2007", "deleteRows": ["x"]}, "deleteRows（近い引数: delete_rows）"),
    ("model_get", {"code": "2007", "revison": 1, "zzz": 1}, "revison（近い引数: revision）、zzz"),
    ("model_list", {"code": "2007"}, "code"),
])
def test_財務モデルのツールは知らない引数を断り_近い引数と使える引数を名指しする(_app_over_test_client, tool, args, named):
    text, err = _call(tool, args)
    assert err
    assert text.startswith(f"{tool} に知らない引数がある: {named}。使える引数: ")
    assert "model_guide の「ツールと引数」" in text
    assert _app_over_test_client == []


def test_財務モデル以外のツールは知らない引数をこれまでどおり無視する():
    assert not _call("model_guide", {})[1]
    text, _ = _call("db_stats", {"tables": ["fin_models"], "nonsense": 1})
    assert "知らない引数" not in text


def test_model_compute_は_doc_を保存せずに計算し_保存した版と同じ表を返す(_app_over_test_client):
    doc = _doc("2008")
    unsaved, err = _call("model_compute", {"doc": doc, "scenario": "bull", "sensitivity": True})
    assert not err, unsaved
    assert _app_over_test_client == [("GET", "/api/stock/20080/financials")]
    assert unsaved.splitlines()[0].startswith("2008 見本株式会社 保存しない文書 シナリオ bull")
    _call("model_put", {"code": "2008", "doc": doc})
    saved = _call("model_compute", {"code": "2008", "scenario": "bull", "sensitivity": True})[0]
    assert unsaved.splitlines()[1:] == saved.splitlines()[1:]
    assert saved.splitlines()[0].startswith("20080 見本株式会社 版 1 シナリオ bull")


def test_model_compute_の_doc_が検証を通らなければ表の代わりに_issue_を返す(_app_over_test_client):
    doc = _doc("2009")
    doc["rows"][0]["notes"] = "x"
    text, err = _call("model_compute", {"doc": doc})
    assert not err
    assert text.splitlines()[:2] == ["保存しない文書", "文書が今のエンジンの検証を通らないので計算できない"]
    assert "行 rev_growth の notes: 決まっていないキーは書けない。近いキー: note" in text
    assert _app_over_test_client == [("GET", "/api/stock/20090/financials")]


@pytest.mark.parametrize("args", [{}, {"doc": {}, "code": "2010"}, {"doc": {}, "revision": 1}, {"doc": "{}"}])
def test_model_compute_は_code_か_doc_のどちらか_1_つを受ける(_app_over_test_client, args):
    text, err = _call("model_compute", args)
    assert err
    assert "doc" in text
    assert _app_over_test_client == []


def test_model_compute_の感度表は画面と同じく今の上書きの上で軸の_2_行を上書きして計算する():
    from app.fin_model import evaluate_model

    doc = _doc("2011")
    overrides = {"rev_growth": {"FY27E": 0.2}, "tax_rate": 0.25}
    text, err = _call("model_compute", {"doc": doc, "scenario": "bull", "overrides": overrides, "sensitivity": True,
                                        "rows": ["share_price"]})
    assert not err, text
    lines = text.splitlines()
    at = lines.index(next(line for line in lines if line.startswith("## 感度表 ")))
    grid = doc["sensitivity"]
    header = lines[at + 2].split("\t")
    assert header[0] == "wacc \\ terminal_growth"
    assert [float(v) for v in header[1:]] == grid["colParam"]["values"]
    model = check_model(doc, Facts()).model
    for i, wacc in enumerate(grid["rowParam"]["values"]):
        cells = lines[at + 3 + i].split("\t")
        assert float(cells[0]) == wacc
        for j, growth in enumerate(grid["colParam"]["values"]):
            moved = {**overrides, "wacc": wacc, "terminal_growth": growth}
            expected = evaluate_model(model, scenario_id="bull", overrides=moved).values["share_price"]
            assert float(cells[1 + j]) == pytest.approx(expected, rel=1e-9)
    now = evaluate_model(model, scenario_id="bull", overrides=overrides).values["share_price"]
    assert lines[at + 1].startswith("いま: wacc = ")
    assert float(lines[at + 1].rsplit("→ share_price = ", 1)[1]) == pytest.approx(now, rel=1e-9)


def test_model_compute_の感度表は文書に無ければ断る():
    doc = _doc("2012")
    del doc["sensitivity"]
    text, err = _call("model_compute", {"doc": doc, "sensitivity": True})
    assert err and "sensitivity" in text


def test_財務モデルの分類のツールは引数を厳しく見るツールと同じ():
    assert next(group[2] for group in m.TOOL_GROUPS if group[0] == "財務モデル") == model_tools.TOOL_NAMES


def test_model_snapshot_は開示時刻と連結区分で直近の一列を選ぶ(_app_over_test_client):
    from tests.market.test_stock_financials import STITCH, _stitched
    from tests.xbrl.test_three_statements import Seeder, x

    s = Seeder()
    _stitched(s)
    s.facts(903, "2025-03-31", [x("CurrentAssets", "i", 30)])
    s.close()
    assert _call("model_snapshot", {"code": STITCH})[1]
    assert _call("model_snapshot", {"code": STITCH, "as_of": "2025-06-20", "consolidated": "false"})[1]
    assert not _app_over_test_client
    assert _call("model_snapshot", {"code": STITCH, "as_of": "2024-10-01"})[1]

    def read(cut, **extra):
        text, err = _call("model_snapshot", {"code": STITCH, "as_of": cut, **extra})
        assert not err, text
        return json.loads(text)

    before = read("2025-06-20T14:59")
    after = read("2025-06-20T15:00")
    assert before["latestBsDate"] == "2024-09-30" and before["rows"]["total_assets"]["value"] == 20
    assert "cash" not in before["rows"]
    assert after["latestBsDate"] == "2025-03-31" and after["rows"]["cash"]["value"] == 30
    assert after["period"]["doc_id"] == "D903" and after["unit"] == "JPY million"
    assert read("2025-06-20T15:00", consolidated=False)["rows"]["total_assets"]["value"] == 25
    assert set(_app_over_test_client) == {("GET", f"/api/stock/{STITCH}/financials")}


def test_継続価値の比率を保存時の集計と試算に返す():
    doc = _doc("2814")
    doc["valuation"] = {"date": "2026-03-31", "cashDate": "2026-03-31",
                        "terminalPvRowId": "pv_terminal", "enterpriseValueRowId": "enterprise_value"}
    rows = {row["id"]: row for row in doc["rows"]}
    rows["pv_terminal"]["scalarValue"] = 75
    rows["enterprise_value"]["scalarValue"] = 100
    for dry_run in (True, False):
        text, err = _call("model_put", {"code": "2814", "doc": doc, "dry_run": dry_run})
        assert not err and _body(text)["issues"] == []
        assert _body(text)["summary"]["terminalShare"] == 0.75
    text, err = _call("model_compute", {"code": "2814", "overrides": {"pv_terminal": 80}, "rows": ["share_price"]})
    assert not err and "継続価値の比率 80.0%" in text and "HIGH_TERMINAL_SHARE" not in text
    rows["enterprise_value"]["scalarValue"] = 0
    text, err = _call("model_put", {"code": "2814", "doc": doc, "dry_run": True})
    assert not err and _body(text)["summary"]["terminalShare"] is None
    text, err = _call("model_compute", {"doc": doc})
    assert not err and "継続価値の比率 算出不可" in text


def test_評価の警告は試算と保存と版に反映される():
    doc = _doc("2813")
    doc["valuation"] = {"date": "2026-09-30", "cashDate": "2026-03-31", "priceRowId": "share_price"}
    for dry_run in (True, False):
        text, err = _call("model_put", {"code": "2813", "doc": doc, "dry_run": dry_run})
        assert not err, text
        assert _body(text)["saved"] == (not dry_run)
        assert [i["code"] for i in _body(text)["issues"]] == ["CASH_DATE_MISMATCH"]
    text, err = _call("model_compute", {"code": "2813", "overrides": {"share_price": -50}})
    assert not err and "NEGATIVE_PRICE" in text and "CASH_DATE_MISMATCH" in text
    text, err = _call("model_patch", {"code": "2813", "revision": 1, "set": {"valuation": None}})
    assert not err and _body(text)["issues"] == [] and _body(text)["revision"] == 2
    assert "CASH_DATE_MISMATCH" in _call("model_compute", {"code": "2813", "revision": 1})[0]


def test_初版と更新版の作成AIを区別し再送と未申告で誤帰属しない():
    doc = _doc("2815")
    first, second = "Claude Code / Claude Opus 4.6", "Codex / GPT-6"
    put = {"code": "2815", "doc": doc, "author_ai": first}
    saved = _body(_call("model_put", put)[0])
    assert saved["author_ai"] == first and saved["revision"] == 1
    same = _body(_call("model_put", {**put, "author_ai": second})[0])
    assert same["unchanged"] and same["author_ai"] == first and same["revision"] == 1

    patch = {"code": "2815", "revision": 1, "set": {"charts": []}, "author_ai": second}
    preview = _body(_call("model_patch", {**patch, "dry_run": True})[0])
    assert preview["author_ai"] == second and not preview["saved"]
    updated = _body(_call("model_patch", patch)[0])
    assert updated["revision"] == 2 and updated["author_ai"] == second
    got = json.loads(_call("model_get", {"code": "2815", "rows": ["wacc"]})[0])
    assert (got["creator_ai"], got["author_ai"]) == (first, second)
    assert got["revisions"] == [1, 2] and got["revision_authors"] == {"1": first, "2": second}
    assert "author_ai" not in got["doc"] and "author_ai" not in got["doc"]["meta"]
    listed = _call("model_list", {})[0].splitlines()
    assert next(line for line in listed if line.startswith("28150\t")).split("\t")[-2:] == [first, second]

    unmarked = _body(_call("model_patch", {"code": "2815", "revision": 2, "set": {"sensitivity": None}})[0])
    assert unmarked["revision"] == 3 and unmarked["author_ai"] is None
    old = json.loads(_call("model_get", {"code": "2815", "revision": 1})[0])
    assert old["creator_ai"] == old["author_ai"] == first
    assert old["revision_authors"] == {"1": first, "2": second, "3": None}
    assert old["doc"] == doc
