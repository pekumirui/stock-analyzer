from __future__ import annotations

import copy
import json
from datetime import date, datetime

import pytest

from app.db import SessionLocal
from app.fin_model.authors import AUTHOR_AI_CHOICES
from app.models import DailyPrice, FinModel, Stock
from tests.fin_model.test_fin_model_actuals import CODE as JULY, seed_company
from tests.fin_model.sample_model import engine_fixture, v2_doc  # noqa: F401

pytestmark = pytest.mark.usefixtures("engine")


AUTHOR = {"author_ai": "GPT Astra", "author_version": "6.2"}
LABEL = "GPT Astra 6.2"


def _doc(code: str) -> dict:
    return v2_doc(code)


def _put(c, code: str, doc: dict, **extra):
    if "author_ai" not in extra:
        extra = {**AUTHOR, **extra}
    return c.put(f"/api/stock/{code}/model", json={"doc": doc, **extra})


def _stored(code5: str) -> list[int]:
    db = SessionLocal()
    try:
        return [r.revision for r in db.query(FinModel).filter(FinModel.code == code5).order_by(FinModel.revision)]
    finally:
        db.close()


def _row_ids(c, code: str) -> list[str]:
    return [row["id"] for row in c.get(f"/api/stock/{code}/model").json()["doc"]["rows"]]


def _row(doc: dict, row_id: str) -> dict:
    return next(row for row in doc["rows"] if row["id"] == row_id)


def test_DB_に何も無い銘柄は_market_actuals_が_None_で_読み戻した_plan_computed_は_check_model_と一致する(c, engine):
    r = _put(c, "1001", _doc("1001"))
    assert r.status_code == 200, r.text
    saved = r.json()
    assert (saved["saved"], saved["unchanged"], saved["revision"], saved["dry_run"]) == (True, False, 1, False)

    got = c.get("/api/stock/1001/model").json()
    assert set(got) == {"code", "model_key", "revision", "saved_at", "creator_ai", "author_ai", "revisions", "series",
                        "doc", "plan", "market", "actuals", "computed", "issues"}
    assert got["model_key"] == LABEL
    assert [s["model_key"] for s in got["series"]] == [LABEL]
    assert (got["market"], got["actuals"]) == (None, None)
    expected = engine.check_model(_doc("1001"), market=None, actuals=None)
    assert got["code"] == "10010"
    assert got["revision"] == 1
    assert [v["revision"] for v in got["revisions"]] == [1]
    assert got["doc"] == expected.model.doc
    assert got["plan"] == expected.model.plan
    assert got["computed"] == expected.computed
    assert set(got["computed"]) == {"quarters", "annuals", "valuations"}
    assert got["issues"] == [issue.to_dict() for issue in expected.issues]


def test_保存の返事に行数_四半期数_シナリオ数_今期_バリュエーションが入る(c, engine):
    summary = _put(c, "1002", _doc("1002")).json()["summary"]
    expected = engine.check_model(_doc("1002"), market=None, actuals=None)
    assert summary == {"rows": len(_doc("1002")["rows"]), "quarters": len(expected.model.plan["quarters"]),
                       "scenarios": 1, "currentFy": "FY27", "valuations": expected.computed["valuations"]}
    assert summary["quarters"] == 12


def test_同じ文書を保存し直しても版は増えない(c):
    first = _put(c, "1003", _doc("1003")).json()
    again = _put(c, "1003", _doc("1003")).json()
    assert (again["saved"], again["unchanged"], again["revision"]) == (False, True, 1)
    assert again["saved_at"] == first["saved_at"]
    assert _stored("10030") == [1]


def test_検証に落ちた文書は保存せず_issue_を全部返す(c, engine):
    doc = _doc("1004")
    doc["theses"][0]["rowIds"] = ["ghost"]
    r = _put(c, "1004", doc)
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "MODEL_INVALID"
    expected = engine.check_model(doc, market=None, actuals=None)
    assert body["issues"] == [issue.to_dict() for issue in expected.issues]
    assert any(i["level"] == "error" for i in body["issues"])
    assert _stored("10040") == []
    assert c.get("/api/stock/1004/model").status_code == 404


def test_旧版の文書は_SCHEMA_の_issue_で返す(c):
    r = _put(c, "1005", {"schemaVersion": "1.0", "meta": {"code": "1005"}})
    assert r.status_code == 422
    assert "SCHEMA" in {i["code"] for i in r.json()["error"]["issues"]}


def test_meta_code_がパスの銘柄と違えば保存しない(c):
    r = _put(c, "1006", _doc("1007"))
    assert r.status_code == 422
    assert any("meta.code 1007" in i["message"] for i in r.json()["error"]["issues"])
    assert _put(c, "10060", _doc("1006")).status_code == 200


def test_dry_run_は検証と計算だけで保存しない(c):
    r = _put(c, "1008", _doc("1008"), dry_run=True)
    assert r.status_code == 200
    body = r.json()
    assert (body["saved"], body["revision"], body["dry_run"]) == (False, None, True)
    assert body["summary"]["currentFy"] == "FY27"
    assert _stored("10080") == []


def test_知らないキーと_doc_の無い本文は_400(c):
    assert _put(c, "1009", _doc("1009"), force=True).json()["error"]["code"] == "INVALID_PARAM"
    assert c.put("/api/stock/1009/model", json={"dry_run": True}).status_code == 400


def test_X_Forwarded_For_付きの書き込みは_403(c):
    proxied = {"X-Forwarded-For": "203.0.113.1"}
    r = c.put("/api/stock/1010/model", json={"doc": _doc("1010")}, headers=proxied)
    assert (r.status_code, r.json()["error"]["code"]) == (403, "FORBIDDEN")
    _put(c, "1010", _doc("1010"))
    r = c.patch("/api/stock/1010/model", json={**AUTHOR, "delete_rows": []}, headers={"X-Real-IP": "203.0.113.1"})
    assert r.status_code == 403
    assert _stored("10100") == [1]


def test_PATCH_で行を置き換えると新しい版になり計算が変わる(c, engine):
    _put(c, "1011", _doc("1011"))
    before = c.get("/api/stock/1011/model").json()
    headcount = {**_row(before["doc"], "headcount"), "values": {"FY26": 800, "FY27": 850, "FY28": 1000}}
    r = c.patch("/api/stock/1011/model", json={**AUTHOR, "rows": [headcount]})
    assert r.status_code == 200, r.text
    assert (r.json()["revision"], r.json()["changes"]["replaced"]) == (2, ["headcount"])
    after = c.get("/api/stock/1011/model").json()
    assert [v["revision"] for v in after["revisions"]] == [1, 2]
    assert _row(after["doc"], "headcount")["values"]["FY28"] == 1000
    assert after["computed"] == engine.check_model(after["doc"], market=None, actuals=None).computed
    assert _row_ids(c, "1011") == [row["id"] for row in before["doc"]["rows"]]
    old = c.get("/api/stock/1011/model", params={"revision": 1}).json()
    assert old["computed"] == before["computed"]


def test_PATCH_の_after_と_before_で途中に足し_無ければ末尾に足す(c):
    _put(c, "1012", _doc("1012"))
    note = {"id": "orders", "label": "受注", "block": "kpi", "kind": "input", "unit": "jpy_m", "agg": "sum",
            "values": {"FY26": 10, "FY27": 10, "FY28": 10}, "basis": "受注残"}
    r = c.patch("/api/stock/1012/model", json={**AUTHOR, "rows": [
        {**note, "after": "headcount"},
        {**note, "id": "top", "before": "headcount"},
        {**note, "id": "tail"},
    ]})
    assert r.status_code == 200, r.text
    assert r.json()["changes"]["added"] == ["orders", "top", "tail"]
    ids = _row_ids(c, "1012")
    assert ids[0] == "top"
    assert ids[ids.index("headcount") + 1] == "orders"
    assert ids[-1] == "tail"


def test_PATCH_で既存の行を_after_で動かす(c):
    _put(c, "1013", _doc("1013"))
    rows = c.get("/api/stock/1013/model").json()["doc"]["rows"]
    c.patch("/api/stock/1013/model", json={**AUTHOR, "rows": [{**_row({"rows": rows}, "tax_rate"), "after": "recruiting"}]})
    ids = _row_ids(c, "1013")
    assert ids.index("tax_rate") == ids.index("recruiting") + 1
    assert ids.count("tax_rate") == 1


def test_PATCH_で行を消し_上位のキーを置き換える(c):
    _put(c, "1014", _doc("1014"))
    theses = copy.deepcopy(_doc("1014")["theses"])
    theses[1]["title"] = "外注比率だけを見る"
    r = c.patch("/api/stock/1014/model", json={
        **AUTHOR,
        "delete_rows": ["cogs_fixed"],
        "set": {
            "scenarios": [],
            "theses": [theses[0], {**theses[1], "rowIds": ["var_rate"]}],
            "plAnchors": {**_doc("1014")["plAnchors"],
                          "gross_profit": {"formula": "net_sales - cogs_var", "basis": "売上 − 外注原価"}},
            "actualOverrides": {"2026-2Q": {"net_sales": {"value": 2500.0, "reason": "組替値（説明資料 p.30）"}}},
        },
    })
    assert r.status_code == 200, r.text
    assert r.json()["changes"] == {"replaced": [], "added": [], "deleted": ["cogs_fixed"],
                                   "set": ["scenarios", "theses", "plAnchors", "actualOverrides"]}
    doc = c.get("/api/stock/1014/model").json()["doc"]
    assert "cogs_fixed" not in [row["id"] for row in doc["rows"]]
    assert doc["scenarios"] == []
    assert doc["theses"][1]["title"] == "外注比率だけを見る"
    assert doc["actualOverrides"]["2026-2Q"]["net_sales"]["value"] == 2500.0


def test_PATCH_の結果が検証に落ちれば保存しない(c):
    _put(c, "1015", _doc("1015"))
    r = c.patch("/api/stock/1015/model", json={**AUTHOR, "delete_rows": ["headcount"]})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "MODEL_INVALID"
    assert any(i["level"] == "error" for i in r.json()["error"]["issues"])
    assert _stored("10150") == [1]


def test_PATCH_の版が最新と違えば_409(c):
    _put(c, "1016", _doc("1016"))
    c.patch("/api/stock/1016/model", json={**AUTHOR, "delete_rows": ["recruiting"], "set": {"plAnchors": {
        **_doc("1016")["plAnchors"], "sga": {"formula": "sga_fixed", "basis": "固定販管費"}}}})
    r = c.patch("/api/stock/1016/model", json={**AUTHOR, "revision": 1, "set": {"scenarios": []}})
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "VERSION_MISMATCH", "message": r.json()["error"]["message"], "revision": 2}
    assert c.patch("/api/stock/1016/model", json={**AUTHOR, "revision": 2, "set": {"scenarios": []}}).json()["revision"] == 3


def test_PATCH_の誤った指定は_400_でモデルが無ければ_404(c):
    assert c.patch("/api/stock/1017/model", json={**AUTHOR, "delete_rows": []}).status_code == 404
    _put(c, "1017", _doc("1017"))
    bad = [
        {"delete_rows": ["ghost"]},
        {"rows": [{"id": "x", "label": "x", "block": "kpi", "kind": "input", "unit": "jpy_m", "after": "ghost"}]},
        {"rows": [{"id": "x", "after": "headcount", "before": "headcount"}]},
        {"set": {"rows": []}},
        {"set": {"sensitivity": None}},
        {"set": {"periods": []}},
        {"revision": "1"},
    ]
    for body in bad:
        r = c.patch("/api/stock/1017/model", json={**AUTHOR, **body})
        assert (r.status_code, r.json()["error"]["code"]) == (400, "INVALID_PARAM"), body
    assert _stored("10170") == [1]


def test_一覧は銘柄ごとに最新の版だけで_名前は銘柄マスタを先に使う(c):
    db = SessionLocal()
    try:
        db.add(Stock(code="10180", name="マスタの名前"))
        db.commit()
    finally:
        db.close()
    _put(c, "1018", _doc("1018"))
    _put(c, "1019", _doc("1019"))
    c.patch("/api/stock/1019/model", json={**AUTHOR, "set": {"scenarios": []}})
    models = {m["code"]: m for m in c.get("/api/models").json()["models"]}
    assert models["10180"]["name"] == "マスタの名前"
    assert (models["10190"]["name"], models["10190"]["revision"], models["10190"]["as_of_date"]) == ("見本株式会社", 2, "2026-12-11")


def test_無い版と無い銘柄は_404(c):
    _put(c, "1020", _doc("1020"))
    assert c.get("/api/stock/1020/model", params={"revision": 9}).json()["error"]["code"] == "NOT_FOUND"
    assert c.get("/api/stock/1021/model").status_code == 404


@pytest.mark.parametrize("name", AUTHOR_AI_CHOICES)
def test_選択肢はすべて同じ名前で保存して系列を引ける(c, name):
    gemini = name in ("Gemini Neon", "Gemini Carbon")
    expected = name if gemini else f"{name} 6.2"
    args = {} if gemini else {"author_version": "6.2"}
    r = _put(c, "2818", _doc("2818"), author_ai=name, **args)
    assert r.status_code == 200 and r.json()["model_key"] == expected
    got = c.get("/api/stock/2818/model", params={"model_key": r.json()["model_key"]}).json()
    assert got["author_ai"] == got["model_key"] == expected
    with SessionLocal() as db:
        row = db.query(FinModel).filter_by(code="28180", model_key=expected).one()
        vendor, _, model = name.partition(" ")
        assert (row.ai_vendor, row.ai_model, row.ai_version) == (vendor, model or None, args.get("author_version"))


@pytest.mark.parametrize("name", [
    None, 1, "", "   ", "x" * 121, "AI\nname", "AI\tname", "Codex", "Claude Code / Opus",
    "a/b/c", "/model", "vendor/", "example/test-model", "default",
])
def test_作成AI名の誤りは保存前に断る(c, name):
    r = _put(c, "2816", _doc("2816"), author_ai=name)
    assert r.status_code == 400 and "author_ai" in r.json()["error"]["message"]
    assert not _stored("28160")


@pytest.mark.parametrize("version", [None, 5, 5.1, "", "v5", "5.", " 5", "05", "5.01", "5-1", "5..1",
                                     "5-high", "5\n", "５", "1" * 121])
def test_モデル番号には数字とピリオドだけを使う(c, version):
    r = _put(c, "2819", _doc("2819"), author_version=version)
    assert r.status_code == 400 and "author_version" in r.json()["error"]["message"]
    assert not _stored("28190")


@pytest.mark.parametrize("name", ["Gemini Neon", "Gemini Carbon"])
def test_Geminiに番号を付けた別系列は作れない(c, name):
    r = _put(c, "2822", _doc("2822"), author_ai=name, author_version="4")
    assert r.status_code == 400 and "author_version" in r.json()["error"]["message"]
    assert not _stored("28220")


def test_同じモデルの異なる番号は別系列で桁を保つ(c):
    for version in ("5", "5.1", "5.10", "5.1.2"):
        saved = _put(c, "2820", _doc("2820"), author_ai="Grok", author_version=version).json()
        assert saved["model_key"] == saved["author_ai"] == f"Grok {version}"
        assert saved["revision"] == 1
    models = c.get("/api/stock/2820/models").json()["models"]
    assert {m["model_key"] for m in models} == {"Grok 5", "Grok 5.1", "Grok 5.10", "Grok 5.1.2"}


def test_社名付きの旧系列は読み取れるが新規保存には使わない(c):
    key = "google/gemini-2.5-pro"
    with SessionLocal.begin() as db:
        db.add(FinModel(code="28210", model_key=key, revision=1, author_ai=key,
                        doc_json=json.dumps(_doc("2821")), doc_hash="old", saved_at=datetime(2026, 1, 1)))
    assert c.get("/api/stock/2821/model", params={"model_key": key}).json()["model_key"] == key
    assert _put(c, "2821", _doc("2821"), author_ai=key).status_code == 400
    assert _stored("28210") == [1]


def test_作成AIの指定は必須で系列キーだけでは更新できない(c):
    path = "/api/stock/2817/model"
    assert c.put(path, json={"doc": _doc("2817")}).status_code == 400
    assert _put(c, "2817", _doc("2817")).status_code == 200
    for args in ({}, {"model_key": LABEL}, {"author_ai": "example/test-model"},
                 {**AUTHOR, "model_key": "Gemini Neon"}):
        r = c.patch(path, json={"set": {"scenarios": []}, **args})
        assert r.status_code == 400 and "author_ai" in r.json()["error"]["message"]
    assert _stored("28170") == [1]


def test_複数AIが同じ銘柄を独立系列で保存できサマリーAPIで比較できる(c):
    seed_company(with_revision=False)
    doc_a = _july_doc()
    doc_b = _july_doc()
    doc_b["rows"] = [
        {**r, "values": {"FY26": 800, "FY27": 950, "FY28": 1000}} if r["id"] == "headcount" else r
        for r in doc_b["rows"]
    ]
    with SessionLocal.begin() as db:
        db.add(FinModel(code=JULY, model_key="default", revision=1, author_ai="Gemini",
                        doc_json=json.dumps(doc_a), doc_hash="legacy", saved_at=datetime(2026, 1, 1)))
    legacy = c.get(f"/api/stock/{JULY}/model", params={"model_key": "default"}).json()
    assert legacy["model_key"] == "default" and legacy["author_ai"] == "Gemini"

    r_cl = _put(c, JULY, doc_a, author_ai="Claude Opus", author_version="4.6").json()
    assert r_cl["model_key"] == "Claude Opus 4.6" and r_cl["revision"] == 1
    assert r_cl["author_ai"] == "Claude Opus 4.6"

    r_ge = _put(c, JULY, doc_b, author_ai="Gemini Neon").json()
    assert r_ge["model_key"] == "Gemini Neon" and r_ge["revision"] == 1

    cl_got = c.get(f"/api/stock/{JULY}/model", params={"model_key": "Claude Opus 4.6"}).json()
    assert cl_got["revision"] == 1 and cl_got["model_key"] == "Claude Opus 4.6"
    assert [s["model_key"] for s in cl_got["series"]] == [
        "Claude Opus 4.6", "Gemini Neon", "default",
    ]

    assert c.patch(f"/api/stock/{JULY}/model", json={"set": {"scenarios": []}}).status_code == 400
    patched = c.patch(f"/api/stock/{JULY}/model", json={
        "author_ai": "Claude Opus", "author_version": "4.6", "set": {"scenarios": []},
    }).json()
    assert patched["model_key"] == "Claude Opus 4.6" and patched["revision"] == 2

    summary = c.get(f"/api/stock/{JULY}/models").json()
    assert summary["code"] == JULY
    assert summary["currentFy"] == "FY27"
    assert summary["fiscalYearEndMonth"] == 7
    assert summary["nextQuarterId"] == "2027-1Q"
    assert summary["nextQuarterActual"]["net_sales"] == pytest.approx(150.0)
    assert all(q["id"] < "2027-1Q" for q in summary["actualQuarters"])
    assert summary["guidance"]["fy"] == "FY27"
    keys = [m["model_key"] for m in summary["models"]]
    assert keys == ["Claude Opus 4.6", "Gemini Neon", "default"]
    by_key = {m["model_key"]: m for m in summary["models"]}
    assert by_key["Claude Opus 4.6"]["nextQuarter"]["net_sales"] is not None
    assert by_key["Gemini Neon"]["annual"]["net_sales"] > by_key["Claude Opus 4.6"]["annual"]["net_sales"]
    assert by_key["Claude Opus 4.6"]["revision"] == 2

    listed = [m for m in c.get("/api/models").json()["models"] if m["code"] == JULY]
    assert {m["model_key"] for m in listed} == {"Claude Opus 4.6", "Gemini Neon", "default"}

    db = SessionLocal()
    try:
        db.query(FinModel).filter(FinModel.code == JULY).delete()
        db.commit()
    finally:
        db.close()




def _july_doc() -> dict:
    doc = _doc(JULY)
    doc["meta"].update({"fiscalYearEndMonth": 7, "asOfDate": "2026-12-10"})
    doc["horizon"] = {"startQuarter": "2026-1Q", "actualThrough": "2026-4Q", "endQuarter": "2028-4Q", "currentFy": "FY27"}
    return doc


@pytest.fixture
def july(c):
    seed_company(with_revision=False)
    assert _put(c, JULY, _july_doc()).status_code == 200
    return c


def test_GET_は読むたびに_DB_の最新の株価と決算で計算し直す(july, engine, monkeypatch):
    import app.api.model as api

    seen = []
    real = api.check_model

    def spy(raw, *, market=None, actuals=None):
        seen.append((market, actuals))
        return real(raw, market=market, actuals=actuals)

    monkeypatch.setattr(api, "check_model", spy)
    first = july.get(f"/api/stock/{JULY}/model").json()
    market, actuals = first["market"], first["actuals"]
    assert seen == [(market, actuals)]
    assert market["price"] == 510.0 and market["asOfPrice"] == 1000.0
    assert market["netShares"] == pytest.approx(19_200_000)
    assert set(market) == {"price", "asOfPrice", "netShares", "marketCapM", "cashM", "debtM", "netCashM", "latestBsDate"}
    assert list(actuals["quarters"])[-1] == "2027-1Q"
    assert actuals["guidance"]["fy"] == "FY27" and actuals["guidance"]["net_sales"] == pytest.approx(520)
    assert actuals["postSaveQuarters"] == ["2027-1Q"]
    assert first["computed"] == engine.check_model(first["doc"], market=market, actuals=actuals).computed

    db = SessionLocal()
    try:
        db.add(DailyPrice(code=JULY, date=date(2026, 12, 14), close=600.0, adj_factor=1.0))
        db.commit()
    finally:
        db.close()
    second = july.get(f"/api/stock/{JULY}/model").json()
    assert second["market"]["price"] == 600.0
    assert second["market"]["marketCapM"] == pytest.approx(600 * 19_200_000 / 1_000_000)
    assert second["computed"] == engine.check_model(second["doc"], market=second["market"],
                                                       actuals=second["actuals"]).computed


def test_保存と_dry_run_も同じ_market_と_actuals_で検証する(july, monkeypatch):
    import app.api.model as api

    seen = []
    real = api.check_model
    monkeypatch.setattr(api, "check_model", lambda raw, *, market=None, actuals=None: (
        seen.append((market, actuals)), real(raw, market=market, actuals=actuals))[1])
    july.put(f"/api/stock/{JULY}/model", json={**AUTHOR, "doc": _july_doc(), "dry_run": True})
    july.patch(f"/api/stock/{JULY}/model", json={**AUTHOR, "set": {"scenarios": []}, "dry_run": True})
    got = july.get(f"/api/stock/{JULY}/model").json()
    assert len(seen) == 3
    assert all(item == (got["market"], got["actuals"]) for item in seen)


def test_context_は_GET_と同じ_market_と_actuals_を返す(july):
    got = july.get(f"/api/stock/{JULY}/model").json()
    ctx = july.get(f"/api/stock/{JULY}/model/context",
                   params={"as_of_date": "2026-12-10", "actual_through": "2026-4Q"}).json()
    assert (ctx["market"], ctx["actuals"]) == (got["market"], got["actuals"])
    assert ctx["consolidation"] == "consolidated" and ctx["as_of"] is None and "bs" not in ctx
    cut = july.get(f"/api/stock/{JULY}/model/context", params={"as_of": "2026-12-10T23:00", "bs": "true"}).json()
    assert cut["market"]["price"] == 980.0 and cut["as_of"] == "2026-12-10T23:00:00"
    assert cut["bs"] == {"latestBsDate": None, "period": None, "rows": {}}
    empty = july.get("/api/stock/9999/model/context").json()
    assert (empty["market"], empty["actuals"]) == (None, None)
    for bad in ({"actual_through": "2026Q4"}, {"consolidation": "both"}, {"as_of": "昨日"}):
        assert july.get(f"/api/stock/{JULY}/model/context", params=bad).status_code in (400, 422), bad


def test_旧スキーマのfin_modelsをmigrate_fin_models_seriesで移行できる(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    import app.db as dbmod

    db_path = tmp_path / "legacy.db"
    eng = create_engine(f"sqlite:///{db_path}")
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE fin_models ("
            "id INTEGER PRIMARY KEY, code VARCHAR(5) NOT NULL, revision INTEGER NOT NULL, "
            "author_ai VARCHAR(120), doc_json TEXT NOT NULL, doc_hash VARCHAR(64) NOT NULL, "
            "saved_at DATETIME NOT NULL, UNIQUE (code, revision))"
        ))
        conn.execute(text(
            "INSERT INTO fin_models (code, revision, author_ai, doc_json, doc_hash, saved_at) "
            "VALUES ('72030', 1, 'Claude', '{}', 'h1', '2026-12-01 00:00:00')"
        ))
    monkeypatch.setattr(dbmod, "engine", eng)
    assert dbmod.migrate_fin_models_series() is True
    assert dbmod.migrate_fin_models_series() is False
    with eng.begin() as conn:
        rows = conn.execute(text("SELECT code, model_key, revision, author_ai FROM fin_models")).fetchall()
        assert rows == [("72030", "default", 1, "Claude")]
        conn.execute(text(
            "INSERT INTO fin_models (code, model_key, revision, author_ai, doc_json, doc_hash, saved_at) "
            "VALUES ('72030', 'google/gemini-2.5-pro', 1, 'google/gemini-2.5-pro', '{}', 'h2', '2026-12-02 00:00:00')"
        ))
    eng.dispose()
