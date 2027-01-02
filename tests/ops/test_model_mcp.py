from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import get_args

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import draft_store
import earnings_tools as et
import log_mcp as m
import model_tools

from app.fin_model.authors import AUTHOR_AI_CHOICES
from app.fin_model.report import SECTION_TITLES, Report

from tests.fin_model.test_fin_model_actuals import CODE as JULY, seed_company
from tests.fin_model.sample_model import core_cases, retarget, engine_fixture, report_doc, v2_doc  # noqa: F401

pytestmark = pytest.mark.usefixtures("engine")


@pytest.fixture(autouse=True)
def _drafts_in_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(draft_store, "db_path", lambda _dir: tmp_path / "drafts.db")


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


AUTHOR = {"author_ai": "GPT Astra", "author_version": "6.2"}
LABEL = "GPT Astra 6.2"


def _doc(code: str) -> dict:
    return v2_doc(code)


def _call(name: str, args: dict) -> tuple[str, bool]:
    return m.call_tool(name, args)


def _body(text: str) -> dict:
    head, _, body = text.partition("\n")
    assert head.startswith("HTTP "), text
    return json.loads(body)


def _section(text: str, title: str) -> list[str]:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"## {title}"))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start + 1:end]


@pytest.mark.parametrize("name, payload", [
    ("model_put", {"doc": {}}),
    ("model_patch", {"set": {"scenarios": core_cases()}}),
])
def test_作成AIは共通の必須選択肢で未指定と候補外を送信しない(name, payload, _app_over_test_client):
    schema = m.TOOLS[name][1]
    assert "author_ai" in schema["required"] and "author_version" not in schema["required"]
    assert schema["properties"]["author_ai"]["enum"] == list(AUTHOR_AI_CHOICES)
    for args in ({}, {"author_ai": "example/test-model"}, {"author_ai": "default"}):
        text, err = _call(name, {"code": "2001", **payload, **args})
        assert err and "author_ai" in text and "GPT Astra" in text
    for args in ({"author_ai": "Grok"}, {**AUTHOR, "author_version": "6.2-high"},
                 {"author_ai": "Gemini Neon", "author_version": "4"}):
        text, err = _call(name, {"code": "2001", **payload, **args})
        assert err and "author_version" in text
    assert not _app_over_test_client


def test_Geminiは番号なしで保存し同じ名前で更新できる():
    for name in ("Gemini Neon", "Gemini Carbon"):
        args = {"code": "2823", "author_ai": name}
        saved = _body(_call("model_put", {**args, "doc": _doc("2823")})[0])
        assert saved["model_key"] == saved["author_ai"] == name
        patch = {**args, "model_key": name, "revision": 1, "set": {"scenarios": core_cases()}}
        updated = _body(_call("model_patch", patch)[0])
        assert updated["model_key"] == name and updated["revision"] == 2
    got = json.loads(_call("model_get", {"code": "2823", "model_key": "Gemini Neon"})[0])
    assert set(got["series"]) == {"Gemini Neon", "Gemini Carbon"}


def test_model_put_で保存して_model_get_で読み戻す(_app_over_test_client, engine):
    text, err = _call("model_put", {**AUTHOR, "code": "2001", "doc": _doc("2001")})
    assert not err, text
    assert _body(text)["revision"] == 1
    assert ("PUT", "/api/stock/20010/model") in _app_over_test_client

    text, err = _call("model_get", {"code": "2001"})
    assert not err, text
    got = json.loads(text)
    assert got["doc"] == engine.check_model(_doc("2001"), market=None, actuals=None).model.doc
    assert (got["revision"], got["revisions"], got["rows_shown"]) == (1, [1], len(_doc("2001")["rows"]))

    got = json.loads(_call("model_get", {"code": "2001", "rows": ["tax_rate", "headcount"]})[0])
    assert [row["id"] for row in got["doc"]["rows"]] == ["headcount", "tax_rate"]
    assert got["rows_total"] == len(_doc("2001")["rows"])
    assert got["doc"]["plAnchors"] == _doc("2001")["plAnchors"]
    assert _call("model_get", {"code": "2001", "rows": ["ghost"]})[1]


def test_model_put_の検証落ちは_isError_で_issue_を全部返す():
    doc = _doc("2002")
    doc["theses"][0]["rowIds"] = ["ghost"]
    text, err = _call("model_put", {**AUTHOR, "code": "2002", "doc": doc})
    assert err
    assert text.startswith("HTTP 422")
    assert any(i["level"] == "error" for i in _body(text)["error"]["issues"])
    assert _call("model_get", {"code": "2002"})[1]


def test_model_put_の_dry_run_は保存しない():
    text, err = _call("model_put", {**AUTHOR, "code": "2003", "doc": _doc("2003"), "dry_run": True})
    assert not err
    assert (_body(text)["saved"], _body(text)["revision"]) == (False, None)
    assert _body(text)["summary"]["currentFy"] == "FY27"
    text, err = _call("model_get", {"code": "2003"})
    assert err and text.startswith("HTTP 404")


def _cells(text: str, title: str, row_id: str) -> list[str]:
    return next(line for line in _section(text, title) if line.strip().split("\t")[0] == row_id).split("\t")


def test_model_compute_は論点_PLアンカー_四半期と通期の表_バリュエーションを返す(engine):
    _call("model_put", {**AUTHOR, "code": "2004", "doc": _doc("2004")})
    text, err = _call("model_compute", {"code": "2004"})
    assert not err, text
    check = engine.check_model(_doc("2004"), market=None, actuals=None)
    plan, computed = check.model.plan, engine.evaluate_model(check.model, market=None, actuals=None).computed
    assert text.splitlines()[0].startswith("20040 見本株式会社 版 1 シナリオ 上書きなし 金額は百万円（eps は円）")
    assert [line.split("\t")[0] for line in _section(text, "論点")[1:]] == ["hiring", "outsourcing"]
    assert [line.split("\t")[0] for line in _section(text, "PL アンカー")[1:]] == list(engine.PL_ANCHOR_ORDER)

    quarters = _section(text, "四半期")
    assert quarters[0].split("\t") == ["id", "label", "unit", *(q["id"] for q in plan["quarters"])]
    assert quarters[1].split("\t")[3:] == ["A" if q["isActual"] else "E" for q in plan["quarters"]]
    ids = [line.split("\t")[0] for line in quarters[2:]]
    assert ids[:4] == ["net_sales", "gross_profit", "  cogs_var", "  cogs_fixed"]
    assert ids.index("sga") < ids.index("  sga_fixed") < ids.index("operating_income") < ids.index("eps") < ids.index("headcount")
    last = plan["quarters"][-1]["id"]
    sales = _cells(text, "四半期", "net_sales")
    assert float(sales[-1]) == pytest.approx(computed["quarters"]["net_sales"][last])

    annual = _section(text, "通期")
    assert annual[0].split("\t")[3:] == [a["id"] for a in plan["annuals"]]
    fy = plan["annuals"][-1]["id"]
    assert float(_cells(text, "通期", "net_sales")[-1]) == pytest.approx(computed["annuals"][fy]["net_sales"])
    assert _section(text, "会社計画差") == ["会社の通期予想が無い"]
    assert [line.split("\t")[0] for line in _section(text, "バリュエーション")[1:]] == list(computed["valuations"])
    assert "残差" not in text
    assert _section(text, "issues") in (["なし"], [*map(model_tools._issue_line, (i.to_dict() for i in check.issues))])

    slow = _call("model_compute", {"code": "2004", "scenario": "slow"})[0]
    assert "シナリオ slow" in slow
    assert _cells(slow, "四半期", "net_sales") != sales
    pinned = _call("model_compute", {"code": "2004", "overrides": {"headcount": {"2028-4Q": 2000}}})[0]
    assert "+ overrides" in pinned.splitlines()[0]
    assert _cells(pinned, "四半期", "net_sales")[-1] != sales[-1]
    narrowed = _call("model_compute", {"code": "2004", "rows": ["headcount"]})[0]
    assert [line.split("\t")[0] for line in _section(narrowed, "四半期")[2:]] == [*engine.PL_ANCHOR_ORDER, "headcount"]

    assert _call("model_compute", {"code": "2004", "scenario": "nope"})[1]
    assert _call("model_compute", {"code": "2004", "overrides": {"headcount": 5}})[1]


def _headings(text: str) -> list[str]:
    return [line.split("（")[0].split(" ")[1] for line in text.splitlines() if line.startswith("## ")]


def test_model_compute_の_scenarios_は全シナリオの通期を_1_回で出す():
    doc = _doc("2012")
    text, err = _call("model_compute", {"doc": doc, "sections": ["scenarios"]})
    assert not err, text
    rows = [line.split("\t") for line in _section(text, "シナリオ別の通期")[1:]]
    years = list(dict.fromkeys(r[1] for r in rows))
    assert [r[0] for r in rows[::len(years)]] == ["基本", *(s["label"] for s in doc["scenarios"])]
    for scenario in (None, *doc["scenarios"]):
        args = {"doc": doc, "sections": ["annuals", "valuation"], **({"scenario": scenario["id"]} if scenario else {})}
        one = _call("model_compute", args)[0]
        mine = [r for r in rows if r[0] == (scenario["label"] if scenario else "基本")]
        for i, key in enumerate(("net_sales", "operating_income", "net_income", "eps"), 2):
            assert [r[i] for r in mine] == _cells(one, "通期", key)[-len(years):]
        per = {r[0]: r[1] for r in (line.split("\t") for line in _section(one, "バリュエーション")[1:])}
        assert [r[6] for r in mine] == [per[r[1]] for r in mine]


def test_model_compute_は説明の欄が無くても計算し_保存は止める():
    full = _doc("2013")
    bare = json.loads(json.dumps(full))
    del bare["theses"], bare["nextQuarter"]
    for item in (*bare["rows"], *bare["plAnchors"].values()):
        del item["basis"]
    wanted = {"sections": ["quarters", "annuals", "valuation"]}
    text, err = _call("model_compute", {"doc": bare, **wanted})
    assert not err, text
    want = _call("model_compute", {"doc": full, **wanted})[0]
    for title in ("四半期", "通期", "バリュエーション"):
        assert _section(text, title) == _section(want, title)
    note = _section(text, "issues")[-1]
    assert note.startswith(f"保存の前に直す説明の欄 {2 + len(bare['rows']) + len(bare['plAnchors'])} 件")
    assert not _call("model_compute", {"doc": bare})[1]
    text, err = _call("model_put", {**AUTHOR, "code": "2013", "doc": bare, "dry_run": True})
    assert err and text.startswith("HTTP 422")
    bare["rows"][0]["unit"] = "yen"
    assert "計算できない" in _call("model_compute", {"doc": bare})[0]


def test_model_compute_の_sections_は指定した節だけを決まった順で出し_issues_はいつも出す():
    _call("model_put", {**AUTHOR, "code": "2011", "doc": _doc("2011")})
    full = _call("model_compute", {"code": "2011"})[0]
    assert _headings(full) == ["次Q", "市場", "論点", "PL", "四半期", "通期", "会社計画差", "バリュエーション", "シナリオ別の通期", "issues"]

    text, err = _call("model_compute", {"code": "2011", "sections": ["valuation", "annuals"]})
    assert not err, text
    assert _headings(text) == ["通期", "バリュエーション", "issues"]
    assert text.splitlines()[0] == full.splitlines()[0]
    assert _section(text, "通期") == _section(full, "通期")
    assert _section(text, "バリュエーション") == _section(full, "バリュエーション")
    assert _section(text, "issues") == _section(full, "issues")
    assert len(text) < len(full)


@pytest.mark.parametrize(("sections", "named"), [
    (["annuals", "pl", "dcf"], "['pl', 'dcf']"),
    ([], "1 つ以上"),
    ("annuals", "配列"),
    ([1], "配列"),
])
def test_model_compute_の_sections_の誤りは名指しして使える名前を出す(sections, named):
    _call("model_put", {**AUTHOR, "code": "2012", "doc": _doc("2012")})
    text, err = _call("model_compute", {"code": "2012", "sections": sections})
    assert err
    assert named in text
    assert "market, theses, anchors, quarters, annuals, guidance, valuation" in text


def test_model_compute_は_DB_の会社計画との差と保存後に入った実績を出す(engine):
    seed_company(with_revision=False)
    doc = _doc(JULY)
    doc["meta"].update({"fiscalYearEndMonth": 7, "asOfDate": "2026-12-10"})
    doc["horizon"] = {"startQuarter": "2026-1Q", "actualThrough": "2026-4Q", "endQuarter": "2028-4Q", "currentFy": "FY27"}
    retarget(doc, "2027-1Q")
    _call("model_put", {**AUTHOR, "code": JULY, "doc": doc})
    saved = _call("model_compute", {"code": JULY})[0]
    unsaved = _call("model_compute", {"doc": doc})[0]
    assert unsaved.splitlines()[1:] == saved.splitlines()[1:]
    assert "保存後に決算実績が入った四半期: 2027-1Q" in saved
    market = _section(saved, "市場")
    assert market[0].split("\t")[:3] == ["price", "asOfPrice", "netShares"]
    assert market[1].split("\t")[:3] == ["510", "1000", "19200000"]
    plan = _section(saved, "会社計画差 FY27")
    assert plan[0] == "id\tmodel\tguidance\trange\tdiff\tpct"
    sales = next(line for line in plan if line.startswith("net_sales\t")).split("\t")
    assert (sales[2], sales[3]) == ("520", "500〜540")


def test_model_patch_で行を直し_model_list_に最新の版が出る():
    _call("model_put", {**AUTHOR, "code": "2005", "doc": _doc("2005")})
    text, err = _call("model_patch", {**AUTHOR, "code": "2005", "set": {"scenarios": core_cases()}, "revision": 1})
    assert not err, text
    assert (_body(text)["revision"], _body(text)["changes"]["set"]) == (2, ["scenarios"])
    text, err = _call("model_patch", {**AUTHOR, "code": "2005", "set": {"scenarios": core_cases()}, "revision": 1})
    assert err and text.startswith("HTTP 409")
    listed = _call("model_list", {})[0].splitlines()
    assert listed[0] == "code\tmodel_key\tname\tas_of_date\trevision\tsaved_at\tcreator_ai\tauthor_ai"
    row = next(line for line in listed if line.startswith("20050\t")).split("\t")
    assert row[1:5] == [LABEL, "見本株式会社", "2026-12-11", "2"]


def test_model_guide_は手引きの本文を返す():
    text, err = _call("model_guide", {})
    assert not err
    assert text.startswith("# 財務モデルの書き方")
    assert "schemaVersion" in text and "RULER_FORMULA" in text


def test_書き込みのツールの引数の誤りは呼ぶ前に断る(_app_over_test_client):
    assert _call("model_put", {**AUTHOR, "code": "2006", "doc": "{}"})[1]
    assert _call("model_patch", {**AUTHOR, "code": "2006"})[1]
    assert _call("model_put", {**AUTHOR, "code": "2006", "doc": {}, "dry_run": "yes"})[1]
    assert _app_over_test_client == []


@pytest.mark.parametrize(("tool", "args", "named"), [
    ("model_put", {"code": "2007", "document": {}, "dry_run": True}, "document（近い引数: doc）"),
    ("model_compute", {"code": "2007", "senario": "slow"}, "senario（近い引数: scenario）"),
    ("model_compute", {"code": "2007", "sensitivity": True}, "sensitivity"),
    ("model_patch", {"code": "2007", "deleteRows": ["x"]}, "deleteRows（近い引数: delete_rows）"),
    ("model_get", {"code": "2007", "revison": 1, "zzz": 1}, "revison（近い引数: revision）、zzz"),
    ("model_get", {"code": "2007", "section": "pl"}, "section"),
    ("model_list", {"code": "2007"}, "code"),
])
def test_財務モデルのツールは知らない引数を断り_近い引数と使える引数を名指しする(_app_over_test_client, tool, args, named):
    text, err = _call(tool, args)
    assert err
    assert text.startswith(f"{tool} に知らない引数がある: {named}")
    assert "使える引数: " in text
    assert _app_over_test_client == []


def test_財務モデル以外のツールは知らない引数をこれまでどおり無視する():
    assert not _call("model_guide", {})[1]
    text, _ = _call("db_stats", {"tables": ["fin_models"], "nonsense": 1})
    assert "知らない引数" not in text


def test_model_compute_は_doc_を保存せずに計算し_保存した版と同じ表を返す(_app_over_test_client):
    doc = _doc("2008")
    unsaved, err = _call("model_compute", {"doc": doc, "scenario": "slow"})
    assert not err, unsaved
    assert _app_over_test_client == [("GET", "/api/stock/20080/model/context")]
    assert unsaved.splitlines()[0].startswith("2008 見本株式会社 保存しない文書 シナリオ slow")
    _call("model_put", {**AUTHOR, "code": "2008", "doc": doc})
    saved = _call("model_compute", {"code": "2008", "scenario": "slow"})[0]
    assert unsaved.splitlines()[1:] == saved.splitlines()[1:]
    assert saved.splitlines()[0].startswith("20080 見本株式会社 版 1 シナリオ slow")


def test_model_compute_の_doc_が検証を通らなければ表の代わりに_issue_を返す(_app_over_test_client):
    doc = _doc("2009")
    doc["schemaVersion"] = "1.0"
    text, err = _call("model_compute", {"doc": doc})
    assert not err
    assert text.splitlines()[:2] == [f"保存しない文書 下書き {_draft(text)}", "文書に error があるので計算できない。下の issue を直す"]
    assert "\tSCHEMA\t" in text


@pytest.mark.parametrize("args", [{}, {"doc": {}, "code": "2010"}, {"doc": {}, "revision": 1}, {"doc": "x"}])
def test_model_compute_は_code_か_doc_のどちらか_1_つを受ける(_app_over_test_client, args):
    assert _call("model_compute", args)[1]
    assert _app_over_test_client == []


def test_財務モデルの分類のツールは引数を厳しく見るツールと同じ():
    assert next(group[2] for group in m.TOOL_GROUPS if group[0] == "財務モデル") == model_tools.TOOL_NAMES


def test_earnings_detail_は_as_of_時点の販管費だけを読む(_app_over_test_client):
    seed_company(with_revision=False)
    got = {}
    for cut in ("2026-12-10T15:29", "2026-12-10T23:00"):
        text, err = _call("earnings_detail", {"code": JULY, "as_of": cut})
        assert not err, text
        head, *rows = [line.split("\t") for line in _section(text, "3か月") if line]
        assert "販管費" in head
        got[cut] = [r[0] for r in rows][-1]
    assert got["2026-12-10T15:29"] != got["2026-12-10T23:00"]
    assert ("GET", f"/api/stock/{JULY}/model/context") in _app_over_test_client


def test_複数AIが独立系列で保存できmodel_key指定で取得と更新ができる():
    doc = _doc("2815")
    first, second = "Claude Opus 4.6", "GPT Astra 5"
    put = {"code": "2815", "doc": doc, "author_ai": "Claude Opus", "author_version": "4.6"}
    saved = _body(_call("model_put", put)[0])
    assert saved["author_ai"] == first and saved["model_key"] == first and saved["revision"] == 1
    same = _body(_call("model_put", put)[0])
    assert same["unchanged"] and same["author_ai"] == first and same["revision"] == 1

    other = _body(_call("model_put", {**put, "author_ai": "GPT Astra", "author_version": "5"})[0])
    assert other["saved"] and other["model_key"] == second and other["revision"] == 1

    patch = {"code": "2815", "revision": 1, "set": {"scenarios": core_cases()}, "author_ai": "Claude Opus", "author_version": "4.6"}
    preview = _body(_call("model_patch", {**patch, "dry_run": True})[0])
    assert preview["author_ai"] == first and not preview["saved"]
    updated = _body(_call("model_patch", patch)[0])
    assert updated["revision"] == 2 and updated["author_ai"] == first and updated["model_key"] == first

    got = json.loads(_call("model_get", {"code": "2815", "model_key": first, "rows": ["tax_rate"]})[0])
    assert (got["model_key"], got["creator_ai"], got["author_ai"]) == (first, first, first)
    assert got["revisions"] == [1, 2] and got["revision_authors"] == {"1": first, "2": first}
    assert set(got["series"]) == {first, second}
    assert "author_ai" not in got["doc"] and "author_ai" not in got["doc"]["meta"]

    listed = _call("model_list", {})[0].splitlines()
    rows = [line.split("\t") for line in listed if line.startswith("28150\t")]
    assert {r[1] for r in rows} == {first, second}

    old = json.loads(_call("model_get", {"code": "2815", "model_key": first, "revision": 1})[0])
    assert old["creator_ai"] == old["author_ai"] == first
    assert old["revision_authors"] == {"1": first, "2": first}


WRITER = {"author_ai": "Claude Fable", "author_version": "5.2"}


def test_report_put_でモデルの版に付けたレポートを_report_list_と_report_get_で読み戻す(_app_over_test_client):
    _call("model_put", {**AUTHOR, "code": "2101", "doc": _doc("2101")})
    args = {**WRITER, "code": "2101", "model_key": LABEL, "model_revision": 1, "doc": report_doc()}
    text, err = _call("report_put", args)
    assert not err, text
    saved = _body(text)
    assert (saved["saved"], saved["author_ai"], saved["model_key"]) == (True, "Claude Fable 5.2", LABEL)
    assert ("POST", "/api/stock/21010/reports") in _app_over_test_client
    assert _body(_call("report_put", args)[0])["unchanged"] is True

    listed = _call("report_list", {"code": "2101", "model_key": LABEL, "model_revision": 1})[0].splitlines()
    assert listed[0] == "id\tmodel_key\tmodel_revision\tauthor_ai\tsaved_at\tstance\tstance_reason"
    assert len(listed) == 2
    row = listed[1].split("\t")
    assert (row[0], row[1:4], row[5]) == (str(saved["id"]), [LABEL, "1", "Claude Fable 5.2"], "neutral")
    assert _call("report_list", {"code": "2101", "model_revision": 2})[0] == "21010 のレポートはまだ無い"

    text, err = _call("report_get", {"code": "2101", "id": saved["id"]})
    assert not err, text
    got = json.loads(text)
    assert (got["doc"], got["model_revision"], got["author_ai"]) == (report_doc(), 1, "Claude Fable 5.2")


def test_report_delete_は1本を_DELETE_で消し_無い_id_は_isError(_app_over_test_client):
    _call("model_put", {**AUTHOR, "code": "2104", "doc": _doc("2104")})
    saved = _body(_call("report_put", {**WRITER, "code": "2104", "model_key": LABEL, "model_revision": 1,
                                       "doc": report_doc()})[0])
    text, err = _call("report_delete", {"code": "2104", "id": saved["id"]})
    assert not err, text
    gone = _body(text)
    assert (gone["id"], gone["code"], gone["model_key"], gone["deleted"]) == (saved["id"], "21040", LABEL, True)
    assert ("DELETE", f"/api/stock/21040/reports/{saved['id']}") in _app_over_test_client
    assert _call("report_list", {"code": "2104"})[0] == "21040 のレポートはまだ無い"
    text, err = _call("report_delete", {"code": "2104", "id": saved["id"]})
    assert err and text.startswith("HTTP 404")


def test_report_delete_の説明は元に戻せないことと_report_get_で確かめることを書く():
    description = m.TOOLS["report_delete"][0]
    assert "元に戻せない" in description and "report_get" in description


def test_report_put_の誤りは_isError_で返し_無い版と文書の誤りは保存しない():
    _call("model_put", {**AUTHOR, "code": "2102", "doc": _doc("2102")})
    base = {**WRITER, "code": "2102", "model_key": LABEL, "model_revision": 1}
    text, err = _call("report_put", {**base, "model_revision": 9, "doc": report_doc()})
    assert err and text.startswith("HTTP 404")
    doc = report_doc()
    doc["stance"] = "buy"
    doc["sections"]["debate"] = ""
    text, err = _call("report_put", {**base, "doc": doc})
    assert err and text.startswith("HTTP 422")
    assert len(_body(text)["error"]["issues"]) == 2
    assert _call("report_list", {"code": "2102"})[0] == "21020 のレポートはまだ無い"


@pytest.mark.parametrize(("tool", "args", "named"), [
    ("report_put", {"code": "2103", "model_key": LABEL, "model_revision": 1, "doc": "{}", **WRITER}, "doc"),
    ("report_put", {"code": "2103", "model_key": LABEL, "model_revision": 1, "doc": {}, "author_ai": "Grok"}, "author_version"),
    ("report_put", {"code": "2103", "model_key": LABEL, "revision": 1, "doc": {}, **WRITER}, "revision（近い引数: model_revision）"),
    ("report_patch", {"code": "2103", "id": 0, "sections": {"debate": "x"}, **WRITER}, "id"),
    ("report_patch", {"code": "2103", "id": 1, **WRITER}, "sections"),
    ("report_patch", {"code": "2103", "id": 1, "sections": "x", **WRITER}, "sections"),
    ("report_get", {"code": "2103", "id": "1"}, "id"),
    ("report_delete", {"code": "2103", "id": 0}, "id"),
    ("report_delete", {"code": "2103", "report_id": 1}, "report_id"),
    ("report_list", {"code": "2103", "model_revision": 0}, "model_revision"),
])
def test_レポートのツールは引数の誤りを_API_を呼ぶ前に断る(_app_over_test_client, tool, args, named):
    text, err = _call(tool, args)
    assert err and named in text
    assert _app_over_test_client == []


def test_report_put_の説明は文書の節と立場を全部名指しする():
    description = m.TOOLS["report_put"][0]
    for key, title in SECTION_TITLES.items():
        assert f"{key}（{title}）" in description
    for stance in get_args(Report.model_fields["stance"].annotation):
        assert stance in description


def test_report_patch_で指定した節だけ直し元のレポートを残す(_app_over_test_client):
    _call("model_put", {**AUTHOR, "code": "2105", "doc": _doc("2105")})
    saved = _body(_call("report_put", {**WRITER, "code": "2105", "model_key": LABEL, "model_revision": 1,
                                       "doc": report_doc()})[0])
    text, err = _call("report_patch", {
        **WRITER, "code": "2105", "id": saved["id"],
        "sections": {"outlook": "次の決算は受注を見る。"},
        "set": {"stance": "cautious"},
    })
    assert not err, text
    patched = _body(text)
    assert patched["saved"] is True and patched["id"] != saved["id"]
    assert ("PATCH", "/api/stock/21050/reports") in _app_over_test_client
    got = json.loads(_call("report_get", {"code": "2105", "id": patched["id"]})[0])
    assert got["doc"]["stance"] == "cautious" and got["doc"]["sections"]["outlook"] == "次の決算は受注を見る。"
    assert got["doc"]["sections"]["summary"] == report_doc()["sections"]["summary"]


def test_下書きの試算と検証を繰り返しても初回と更新で各一版だけ残る():
    code = "2197"
    args = {**AUTHOR, "code": code}
    ref = {"code": code, "model_key": LABEL}
    doc = _doc(code)
    for rev in (1, 2):
        for check in ("仮の確認条件", f"確定した確認条件 {rev}"):
            doc["theses"][0]["nextQuarterCheck"] = check
            assert not _call("model_compute", {"doc": doc})[1]
            if rev == 1:
                tool, payload = "model_put", {**args, "doc": doc}
            else:
                tool = "model_patch"
                payload = {**args, **ref, "revision": rev - 1, "set": {"theses": doc["theses"]}}
            trial = _body(_call(tool, {**payload, "dry_run": True})[0])
            assert not trial["saved"] and trial["revision"] is None
        saved = _body(_call(tool, payload)[0])
        assert saved["revision"] == rev
        report = {**args, "model_key": saved["model_key"], "model_revision": saved["revision"], "doc": report_doc()}
        assert not _call("report_put", {**report, "dry_run": True})[1]
        assert not _call("report_put", report)[1]
        got = json.loads(_call("model_get", ref)[0])
        assert got["revisions"] == list(range(1, rev + 1))
        assert got["doc"]["theses"] == doc["theses"]
        doc = got["doc"]


def test_次Q単独の増減益と発表実績と前提別の試算():
    from tests.fin_model.sample_model import guide_example

    doc = guide_example()
    actuals = {"quarters": {
        "2026-3Q": {"operating_income": -10, "gross_profit": 90, "sga": 100},
        "2027-2Q": {"operating_income": 0},
        "2027-3Q": {"operating_income": 0},
    }}
    payload = model_tools.unsaved_payload(doc, {"actuals": actuals})
    text = model_tools.compute_text(payload, {"sections": ["nextQuarter"]})
    assert _headings(text) == ["次Q", "issues"]
    assert "営業増減益（対前年同期）" in text and "営業増減益（対前Q）" not in text
    assert all(word in text for word in ("採用難", "基本", "採用加速", "月次人員表", "12月純増2人以下"))
    op = next(line for line in text.splitlines() if line.startswith("営業利益\t"))
    value, year, dy, last, dq, reported, error = map(float, op.split("\t")[1:])
    assert year == -10 and dy == pytest.approx(value + 10)
    assert last == reported == 0 and dq == value and error == -value


def _draft(text: str) -> int:
    return int(re.search(r" 下書き (\d+)$", text.splitlines()[0])[1])


def _tables(text: str) -> list[str]:
    return text.splitlines()[1:]


def test_下書きは変更点だけで直せて_全文を送り直した計算と同じ表を返し_元の下書きは変わらない():
    doc = _doc("2201")
    first = _call("model_compute", {"doc": doc})[0]
    fixed, err = _call("model_compute", {"draft": _draft(first), "patch": {"set": {
        "rows.tax_rate.values.FY28": 0.35, "theses.0.nextQuarterCheck": "受注を見る"}}})
    assert not err, fixed
    assert _draft(fixed) != _draft(first)

    want = json.loads(json.dumps(doc))
    next(r for r in want["rows"] if r["id"] == "tax_rate")["values"]["FY28"] = 0.35
    want["theses"][0]["nextQuarterCheck"] = "受注を見る"
    assert _tables(fixed) == _tables(_call("model_compute", {"doc": want})[0]) != _tables(first)
    assert json.loads(_call("model_get", {"draft": _draft(fixed)})[0])["doc"] == want
    assert json.loads(_call("model_get", {"draft": _draft(first)})[0])["doc"] == doc
    assert _call("model_compute", {"draft": _draft(first)})[0] == first
    assert _draft(_call("model_compute", {"doc": doc})[0]) == _draft(first)


def test_形の誤りがある文書も下書きに残り_変更点だけで直せる():
    doc = _doc("2202")
    doc["rows"][0]["unit"] = "yen"
    broken = _call("model_compute", {"doc": doc})[0]
    assert "計算できない" in broken
    fixed, err = _call("model_compute", {"draft": _draft(broken), "patch": {"set": {
        f"rows.{doc['rows'][0]['id']}.unit": _doc("2202")["rows"][0]["unit"]}}})
    assert not err and "計算できない" not in fixed


def test_下書きのまま検証して番号だけで保存する(_app_over_test_client):
    args = {**AUTHOR, "code": "2203", "draft": _draft(_call("model_compute", {"doc": _doc("2203")})[0])}
    assert _body(_call("model_put", {**args, "dry_run": True})[0])["saved"] is False
    assert _body(_call("model_put", args)[0])["revision"] == 1
    assert _body(_call("model_put", args)[0])["unchanged"] is True

    sent = _body(_call("model_put", {**AUTHOR, "code": "2203", "doc": _doc("2203"), "dry_run": True})[0])
    assert sent["draft"] == args["draft"]


def test_保存した版から作った下書きは_間に版が入ると保存しない():
    _call("model_put", {**AUTHOR, "code": "2204", "doc": _doc("2204")})

    def start(rate: float) -> int:
        text, err = _call("model_compute", {"code": "2204", "patch": {"set": {"rows.tax_rate.values.FY28": rate}}})
        assert not err, text
        return _draft(text)

    mine, other = start(0.31), start(0.32)
    again = _draft(_call("model_compute", {"draft": mine, "patch": {"set": {"rows.tax_rate.values.FY28": 0.33}}})[0])
    assert _body(_call("model_put", {**AUTHOR, "code": "2204", "draft": other})[0])["revision"] == 2
    text, err = _call("model_put", {**AUTHOR, "code": "2204", "draft": again})
    assert err and text.startswith("HTTP 409")
    other_ai = {"author_ai": "Claude Opus", "author_version": "5.5"}
    assert _body(_call("model_put", {**other_ai, "code": "2204", "draft": again})[0])["revision"] == 1


def test_レポートはモデルの保存前に下書きを検証し_節だけ直して番号で保存する(_app_over_test_client):
    base = {**WRITER, "code": "2205"}
    doc = report_doc()
    doc["stance"] = "buy"
    text, err = _call("report_put", {**base, "doc": doc, "dry_run": True})
    assert err and text.startswith("HTTP 422")
    fixed, err = _call("report_put", {**base, "draft": _body(text)["draft"], "dry_run": True,
                                      "set": {"stance": "neutral", "sections.outlook": "受注を見る。"}})
    assert not err, fixed
    draft = _body(fixed)["draft"]
    want = report_doc()
    want["sections"]["outlook"] = "受注を見る。"
    assert json.loads(_call("report_get", {"draft": draft})[0])["doc"] == want

    assert _call("report_put", {**base, "draft": draft})[1]
    _call("model_put", {**AUTHOR, "code": "2205", "doc": _doc("2205")})
    saved = _body(_call("report_put", {**base, "draft": draft, "model_key": LABEL, "model_revision": 1})[0])
    got = json.loads(_call("report_get", {"code": "2205", "id": saved["id"]})[0])
    assert got["doc"] == want


@pytest.mark.parametrize(("tool", "args", "named"), [
    ("model_compute", {"doc": {}, "draft": 1}, "どれか 1 つ"),
    ("model_compute", {"doc": {}, "patch": {"set": {}}}, "patch"),
    ("model_compute", {"draft": 1, "revision": 1}, "revision"),
    ("model_compute", {"draft": 999999}, "下書き 999999 は無い"),
    ("model_compute", {"draft": "1"}, "draft"),
    ("model_put", {"code": "2206", **AUTHOR}, "どれか 1 つ"),
    ("report_put", {"code": "2206", **WRITER, "doc": {}, "set": {"stance": "neutral"}}, "set"),
    ("model_get", {}, "どれか 1 つ"),
    ("report_get", {"code": "2206"}, "どれか 1 つ"),
])
def test_下書きの引数の誤りは_API_を呼ぶ前に断る(_app_over_test_client, tool, args, named):
    text, err = _call(tool, args)
    assert err and named in text
    assert _app_over_test_client == []


@pytest.mark.parametrize(("patch", "named"), [
    ({}, "patch"),
    ({"row": []}, "patch"),
    ({"set": {"schemaVersion": "1.0"}}, "schemaVersion"),
    ({"set": {"rows.ghost.values.FY28": 1}}, "ghost は無い"),
    ({"set": {"rows.tax_rate.values.FY28.x": 1}}, "手前が値"),
])
def test_当てられない変更点は理由を返し_下書きを増やさない(patch, named):
    first = _draft(_call("model_compute", {"doc": _doc("2207")})[0])
    text, err = _call("model_compute", {"draft": first, "patch": patch})
    assert err and named in text
    assert _draft(_call("model_compute", {"doc": _doc("2207"), "sections": ["market"]})[0]) == first


def test_モデルとレポートの下書きは混ざらず_使わない下書きは期限で消える(monkeypatch):
    draft = _draft(_call("model_compute", {"doc": _doc("2208")})[0])
    assert "レポートの下書き" in _call("report_get", {"draft": draft})[0]
    now = time.time()
    monkeypatch.setattr(draft_store.time, "time", lambda: now + (draft_store.KEEP_DAYS + 1) * 86400)
    assert "消える" in _call("model_get", {"draft": draft})[0]


def test_下書きを置けなくても計算は返す(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(draft_store, "db_path", lambda _dir: tmp_path / "file" / "drafts.db")
    text, err = _call("model_compute", {"doc": _doc("2209")})
    assert not err and "下書き" not in text.splitlines()[0] and "## 通期" in text


def test_実績一括取得から翌四半期だけを保存して読み戻せる(_app_over_test_client):
    seed_company(with_revision=False)
    text, err = _call("earnings_detail", {"code": JULY, "years": 5})
    assert not err, text
    q = next(line for line in text.splitlines() if line.startswith("次Q: ")).split()[-1]
    assert q == "2027-2Q"
    head, *rows = [line.split("\t") for line in _section(text, "3か月") if line]
    assert rows[-1][head.index("原価率%")] == "60.0"
    values = {"net_sales": 123, "operating_income": 12, "net_income": 8, "eps": 1.5}
    args = {**AUTHOR, "code": JULY, "forecast": {q: values}}
    text, err = _call("model_put", args)
    assert not err, text
    assert _body(text)["saved"]
    assert _app_over_test_client == [
        ("GET", f"/api/earnings/detail/{JULY}"), ("GET", f"/api/stock/{JULY}/model/context"),
        ("PUT", f"/api/stock/{JULY}/model")]
    doc = json.loads(_call("model_get", {"code": JULY})[0])["doc"]
    assert doc["meta"]["fiscalYearEndMonth"] == 7
    assert doc["horizon"]["endQuarter"] == q
    assert doc["rows"][0]["values"] == {q: 123}
    assert _body(_call("model_put", args)[0])["unchanged"]
    computed, err = _call("model_compute", {"code": JULY})
    assert not err and "123" in computed, computed
    assert _call("model_put", {**args, "doc": {}})[1]
    assert _call("model_put", {**args, "forecast": {q: values, "2027-4Q": values}})[1]
    multi = {k: values for k in ("2028-1Q", "2027-4Q", "2027-3Q", q)}
    result = _body(_call("model_put", {**args, "forecast": multi, "dry_run": True})[0])
    assert not result["saved"] and "FY27" in result["summary"]["valuations"]
    assert "FY28" not in result["summary"]["valuations"]
    for forecast in ({}, {"2027-1Q": values}, {q: {}}, {q: dict(values, eps=None)}):
        assert _call("model_put", {**args, "forecast": forecast})[1]
