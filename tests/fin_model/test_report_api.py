from __future__ import annotations

import json

import pytest

from tests.fin_model.sample_model import core_cases, report_doc, v2_doc

MODEL_AUTHOR = {"author_ai": "GPT Astra", "author_version": "6.2"}
MODEL_KEY = "GPT Astra 6.2"
WRITER = {"author_ai": "Claude Opus", "author_version": "5.5"}


def _model(c, code: str, author: dict = MODEL_AUTHOR, scenarios: list | None = None) -> int:
    doc = v2_doc(code)
    if scenarios is not None:
        doc["scenarios"] = scenarios
    r = c.put(f"/api/stock/{code}/model", json={"doc": doc, **author})
    assert r.status_code == 200, r.text
    return r.json()["revision"]


def _post(c, code: str, doc: dict, *, model_key: str = MODEL_KEY, model_revision: int = 1, headers=None, **extra):
    body = {"model_key": model_key, "model_revision": model_revision, "doc": doc, **WRITER, **extra}
    return c.post(f"/api/stock/{code}/reports", json=body, headers=headers)


def _ids(c, code: str, **params) -> list[int]:
    r = c.get(f"/api/stock/{code}/reports", params=params)
    assert r.status_code == 200, r.text
    return [item["id"] for item in r.json()["reports"]]


def test_保存したレポートを一覧と詳細で読み戻せ_書いたAIはモデルの作成AIと別でよい(c):
    _model(c, "3001")
    r = _post(c, "3001", report_doc())
    assert r.status_code == 200, r.text
    saved = r.json()
    assert (saved["saved"], saved["unchanged"], saved["model_key"], saved["model_revision"], saved["author_ai"]) == (
        True, False, MODEL_KEY, 1, "Claude Opus 5.5")

    listed = c.get("/api/stock/3001/reports").json()
    assert listed["code"] == "30010"
    [item] = listed["reports"]
    assert {k: item[k] for k in ("id", "model_key", "model_revision", "author_ai", "stance", "stance_reason")} == {
        "id": saved["id"], "model_key": MODEL_KEY, "model_revision": 1, "author_ai": "Claude Opus 5.5",
        "stance": "neutral", "stance_reason": report_doc()["stanceReason"]}

    got = c.get(f"/api/stock/3001/reports/{saved['id']}").json()
    assert got["doc"] == report_doc()
    assert list(got["section_titles"]) == list(report_doc()["sections"])
    assert got["section_titles"]["summary"] == "0 要約"
    assert (got["code"], got["model_key"], got["model_revision"], got["author_ai"]) == ("30010", MODEL_KEY, 1, "Claude Opus 5.5")


@pytest.mark.parametrize(("model_key", "model_revision"), [(MODEL_KEY, 2), ("Grok 4", 1)])
def test_無い財務モデルの版には付けられず_404(c, model_key, model_revision):
    _model(c, "3002")
    r = _post(c, "3002", report_doc(), model_key=model_key, model_revision=model_revision)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND")
    assert _ids(c, "3002") == []


def test_別の銘柄の同じ系列と版には付けられない(c):
    _model(c, "3003")
    assert _post(c, "3004", report_doc()).status_code == 404


def test_同じ版_同じAI_同じ文書は行を足さず_文書かAIが違えば新しい行になる(c):
    _model(c, "3005")
    first = _post(c, "3005", report_doc()).json()
    again = _post(c, "3005", report_doc()).json()
    assert (again["saved"], again["unchanged"], again["id"], again["saved_at"]) == (False, True, first["id"], first["saved_at"])
    assert _ids(c, "3005") == [first["id"]]

    changed = report_doc()
    changed["stance"] = "cautious"
    second = _post(c, "3005", changed).json()
    other_ai = c.post("/api/stock/3005/reports", json={
        "model_key": MODEL_KEY, "model_revision": 1, "doc": report_doc(), "author_ai": "Gemini Neon"}).json()
    back = _post(c, "3005", report_doc()).json()
    assert [r["saved"] for r in (second, other_ai, back)] == [True, True, True]
    assert _ids(c, "3005") == [back["id"], other_ai["id"], second["id"], first["id"]]
    assert c.get(f"/api/stock/3005/reports/{first['id']}").json()["doc"]["stance"] == "neutral"


@pytest.mark.parametrize("method", ["put", "patch"])
def test_保存したレポートを書き換える経路は無い(c, method):
    _model(c, "3006")
    rid = _post(c, "3006", report_doc()).json()["id"]
    assert getattr(c, method)(f"/api/stock/3006/reports/{rid}").status_code == 405
    assert c.get(f"/api/stock/3006/reports/{rid}").json()["doc"] == report_doc()


def test_X_Forwarded_For_か_X_Real_IP_付きの書き込みは_403(c):
    _model(c, "3007")
    for header in ("X-Forwarded-For", "X-Real-IP"):
        r = _post(c, "3007", report_doc(), headers={header: "203.0.113.1"})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "FORBIDDEN")
    assert _ids(c, "3007") == []
    assert c.get("/api/stock/3007/reports", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200


def test_消すと1本だけ無くなり_消した行を返し_モデルの版は残る(c):
    _model(c, "3015")
    keep = _post(c, "3015", report_doc()).json()
    changed = report_doc()
    changed["stance"] = "cautious"
    gone = _post(c, "3015", changed).json()

    r = c.delete(f"/api/stock/3015/reports/{gone['id']}")
    assert r.status_code == 200, r.text
    assert r.json() == {"id": gone["id"], "code": "30150", "model_key": MODEL_KEY, "model_revision": 1,
                        "author_ai": "Claude Opus 5.5", "saved_at": gone["saved_at"], "deleted": True}
    assert _ids(c, "3015") == [keep["id"]]
    assert c.get(f"/api/stock/3015/reports/{gone['id']}").status_code == 404
    assert c.get("/api/stock/3015/model").status_code == 200
    assert c.delete(f"/api/stock/3015/reports/{gone['id']}").status_code == 404


def test_ほかの銘柄のレポートの番号と無い番号では消せず_404(c):
    _model(c, "3016")
    rid = _post(c, "3016", report_doc()).json()["id"]
    for path in (f"/api/stock/3017/reports/{rid}", "/api/stock/3016/reports/999999"):
        r = c.delete(path)
        assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND")
    assert _ids(c, "3016") == [rid]


def test_X_Forwarded_For_か_X_Real_IP_付きの削除は_403で消さない(c):
    _model(c, "3018")
    rid = _post(c, "3018", report_doc()).json()["id"]
    for header in ("X-Forwarded-For", "X-Real-IP"):
        r = c.delete(f"/api/stock/3018/reports/{rid}", headers={header: "203.0.113.1"})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "FORBIDDEN")
    assert _ids(c, "3018") == [rid]


def test_文書の誤りは保存せず_422_で_issue_を全部返す(c):
    _model(c, "3008")
    doc = report_doc()
    doc["stance"] = "strong_buy"
    doc["bullSurvived"][0]["note"] = "x"
    doc["sections"]["growth"] = "あ" * 8001
    del doc["sections"]["outlook"]
    r = _post(c, "3008", doc)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "REPORT_INVALID")
    messages = [issue["message"] for issue in r.json()["error"]["issues"]]
    assert len(messages) == 4
    assert all(issue["level"] == "error" for issue in r.json()["error"]["issues"])
    for place in ("stance", "bullSurvived[0] の note", "sections の growth", "sections の outlook"):
        assert any(place in message for message in messages), (place, messages)
    assert _ids(c, "3008") == []


def test_dry_run_は検証だけで保存しない(c):
    _model(c, "3009")
    r = _post(c, "3009", report_doc(), dry_run=True)
    assert (r.json()["dry_run"], r.json()["saved"], r.json()["id"]) == (True, False, None)
    assert _ids(c, "3009") == []
    bad = report_doc()
    bad["stance"] = "x"
    assert _post(c, "3009", bad, dry_run=True).status_code == 422


@pytest.mark.parametrize("body", [
    {"model_revision": 1, "doc": {}, **WRITER},
    {"model_key": MODEL_KEY, "doc": {}, **WRITER},
    {"model_key": MODEL_KEY, "model_revision": "1", "doc": {}, **WRITER},
    {"model_key": MODEL_KEY, "model_revision": 1, **WRITER},
    {"model_key": MODEL_KEY, "model_revision": 1, "doc": {}},
    {"model_key": MODEL_KEY, "model_revision": 1, "doc": {}, "revision": 1, **WRITER},
])
def test_本文の形の誤りは_400(c, body):
    _model(c, "3010")
    r = c.post("/api/stock/3010/reports", json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (400, "INVALID_PARAM")


def test_一覧は新しい順で_系列と版で絞れる(c):
    _model(c, "3011")
    _model(c, "3011", scenarios=core_cases())
    _model(c, "3011", author={"author_ai": "Grok", "author_version": "4"})
    a = _post(c, "3011", report_doc(), model_revision=1).json()["id"]
    b = _post(c, "3011", report_doc(), model_revision=2).json()["id"]
    g = _post(c, "3011", report_doc(), model_key="Grok 4").json()["id"]
    assert _ids(c, "3011") == [g, b, a]
    assert _ids(c, "3011", model_key=MODEL_KEY) == [b, a]
    assert _ids(c, "3011", model_key=MODEL_KEY, model_revision=1) == [a]
    assert _ids(c, "3011", model_revision=1) == [g, a]
    assert _ids(c, "3012") == []


def test_ほかの銘柄のレポートの番号では読めない(c):
    _model(c, "3013")
    rid = _post(c, "3013", report_doc()).json()["id"]
    assert c.get(f"/api/stock/3014/reports/{rid}").status_code == 404
    assert c.get("/api/stock/3013/reports/999999").status_code == 404


def test_上限いっぱいのレポートも保存でき_文字を逃がしたJSONでもMCPで送れる大きさに収まる(c):
    from app.api.model import MAX_DOC_BYTES
    from app.fin_model import report as r

    def text(n: int) -> str:
        return "あ" * n

    point = {"claim": text(r.MAX_CLAIM_CHARS), "evidence": text(r.MAX_REASON_CHARS)}
    doc = {
        "schemaVersion": "1.0", "stance": "cautious", "stanceReason": text(r.MAX_REASON_CHARS),
        "bullSurvived": [point] * r.MAX_POINTS, "bearSurvived": [point] * r.MAX_POINTS,
        "rejected": [{"side": "bear", "claim": text(r.MAX_CLAIM_CHARS), "reason": text(r.MAX_REASON_CHARS)}] * r.MAX_REJECTED,
        "sections": {key: text(r.MAX_SECTION_CHARS) for key in r.SECTION_TITLES},
        "sources": [{"title": text(r.MAX_CLAIM_CHARS), "url": "https://" + "a" * (r.MAX_URL_CHARS - 8),
                     "date": "2026-12-01", "note": text(r.MAX_REASON_CHARS)}] * r.MAX_SOURCES,
    }
    body = {"model_key": MODEL_KEY, "model_revision": 1, "doc": doc, **WRITER}
    assert len(json.dumps(body, separators=(",", ":"))) < MAX_DOC_BYTES
    _model(c, "3015")
    assert _post(c, "3015", doc).status_code == 200
    doc["sources"].append(doc["sources"][0])
    assert _post(c, "3015", doc).status_code == 422


def test_patch_は元レポートを書き換えずに一部の節と項目だけ直して新しい行を足す(c):
    _model(c, "3020")
    _model(c, "3020", scenarios=core_cases())
    first = _post(c, "3020", report_doc()).json()

    r = c.patch("/api/stock/3020/reports", json={
        "id": first["id"],
        "sections": {"debate": "検証で変わった点を追記。"},
        "set": {"stance": "bullish", "stanceReason": "新条件で強気。"},
        "model_revision": 2,
        **WRITER,
    })
    assert r.status_code == 200, r.text
    patched = r.json()
    assert (patched["saved"], patched["unchanged"], patched["model_revision"]) == (True, False, 2)
    assert patched["id"] != first["id"]
    assert patched["changes"] == {"sections": ["debate"], "set": ["stance", "stanceReason"]}

    orig = c.get(f"/api/stock/3020/reports/{first['id']}").json()
    assert orig["doc"] == report_doc() and orig["model_revision"] == 1

    new_doc = c.get(f"/api/stock/3020/reports/{patched['id']}").json()["doc"]
    assert new_doc["stance"] == "bullish"
    assert new_doc["stanceReason"] == "新条件で強気。"
    assert new_doc["sections"]["debate"] == "検証で変わった点を追記。"
    assert new_doc["sections"]["summary"] == report_doc()["sections"]["summary"]

    same = c.patch("/api/stock/3020/reports", json={
        "id": patched["id"],
        "sections": {"debate": "検証で変わった点を追記。"},
        **WRITER,
    })
    assert same.status_code == 200 and same.json()["unchanged"] is True and same.json()["id"] == patched["id"]


def test_patch_の誤りとプロキシ経由の書き込みは保存せず拒む(c):
    _model(c, "3021")
    rid = _post(c, "3021", report_doc()).json()["id"]

    assert c.patch("/api/stock/3021/reports", json={"id": rid, "sections": {"debate": "x"}, **WRITER},
                   headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 403
    assert c.patch("/api/stock/3021/reports", json={"id": 999999, "sections": {"debate": "x"}, **WRITER}).status_code == 404
    assert c.patch("/api/stock/3021/reports", json={"id": rid, "model_revision": 9, **WRITER}).status_code == 404
    assert c.patch("/api/stock/3021/reports", json={"id": rid, **WRITER}).status_code == 400
    assert c.patch("/api/stock/3021/reports", json={"id": rid, "sections": {"unknown": "x"}, **WRITER}).status_code == 400
    assert c.patch("/api/stock/3021/reports", json={"id": rid, "set": {"sections": {}}, **WRITER}).status_code == 400
    bad = c.patch("/api/stock/3021/reports", json={"id": rid, "set": {"stance": "buy"}, **WRITER})
    assert (bad.status_code, bad.json()["error"]["code"]) == (422, "REPORT_INVALID")
    dry = c.patch("/api/stock/3021/reports", json={"id": rid, "sections": {"debate": "試算"}, "dry_run": True, **WRITER})
    assert dry.status_code == 200 and dry.json()["dry_run"] is True and dry.json()["saved"] is False
    assert _ids(c, "3021") == [rid]
