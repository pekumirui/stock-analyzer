from __future__ import annotations

import pytest

from app.db import SessionLocal
from app.fin_model import Facts, check_model
from app.models import FinModel, Stock
from tests.fin_model.sample_model import sample_doc


def _doc(code: str) -> dict:
    doc = sample_doc()
    doc["meta"]["code"] = code
    return doc


def _put(c, code: str, doc: dict, **extra):
    return c.put(f"/api/stock/{code}/model", json={"doc": doc, **extra})


def _stored(code5: str) -> list[int]:
    db = SessionLocal()
    try:
        return [r.revision for r in db.query(FinModel).filter(FinModel.code == code5).order_by(FinModel.revision)]
    finally:
        db.close()


def _row_ids(c, code: str) -> list[str]:
    return [row["id"] for row in c.get(f"/api/stock/{code}/model").json()["doc"]["rows"]]


def test_保存した文書を読み戻すと_plan_と_values_が_check_model_と一致する(c):
    r = _put(c, "1001", _doc("1001"))
    assert r.status_code == 200, r.text
    saved = r.json()
    assert (saved["saved"], saved["unchanged"], saved["revision"], saved["dry_run"]) == (True, False, 1, False)

    got = c.get("/api/stock/1001/model").json()
    expected = check_model(_doc("1001"), Facts())
    assert got["code"] == "10010"
    assert got["revision"] == 1
    assert [v["revision"] for v in got["revisions"]] == [1]
    assert got["doc"] == expected.model.doc
    assert got["plan"] == expected.model.plan
    assert got["values"] == expected.computed
    assert got["issues"] == []


def test_保存の返事に_KPI_の値と_check_行の最大の絶対値が入る(c):
    summary = _put(c, "1002", _doc("1002")).json()["summary"]
    values = check_model(_doc("1002"), Facts()).computed
    kpis = {k["rowId"]: k for k in summary["kpis"]}
    assert "terminalShare" not in summary
    assert kpis["share_price"]["value"] == values["share_price"]
    assert kpis["share_price"]["periodId"] is None
    assert kpis["op_income"]["value"] == values["op_income"]["FY27E"]
    assert kpis["bs_balance_check"]["periodId"] == "FY29E"
    [check] = summary["checks"]
    assert check["rowId"] == "bs_balance_check"
    assert check["max_abs"] == max(abs(v) for v in values["bs_balance_check"].values() if v is not None)
    assert (summary["rows"], summary["periods"], summary["scenarios"]) == (len(sample_doc()["rows"]), 5, 3)


def test_同じ文書を保存し直しても版は増えない(c):
    first = _put(c, "1003", _doc("1003")).json()
    again = _put(c, "1003", _doc("1003")).json()
    assert (again["saved"], again["unchanged"], again["revision"]) == (False, True, 1)
    assert again["saved_at"] == first["saved_at"]
    assert _stored("10030") == [1]


def test_検証に落ちた文書は保存せず_issue_を全部返す(c):
    doc = _doc("1004")
    doc["rows"][7]["formula"] = "prev(revenue) * (1 + no_such_row)"
    doc["rows"][0]["values"]["FY99"] = 0.1
    doc["kpiCards"].append({"label": "x", "rowId": "ghost"})
    r = _put(c, "1004", doc)
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "MODEL_INVALID"
    found = {(i["code"], i.get("rowId"), i.get("periodId")) for i in body["issues"]}
    assert {("UNKNOWN_ROW", "revenue", None), ("UNKNOWN_PERIOD", "rev_growth", "FY99"), ("UNKNOWN_ROW", "ghost", None)} <= found
    assert _stored("10040") == []
    assert c.get("/api/stock/1004/model").status_code == 404


def test_形の崩れた文書も_SCHEMA_の_issue_で返す(c):
    r = _put(c, "1005", {"schemaVersion": "1.0", "meta": {"code": "1005"}})
    assert r.status_code == 422
    assert {i["code"] for i in r.json()["error"]["issues"]} == {"SCHEMA"}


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
    assert body["summary"]["kpis"]
    assert _stored("10080") == []


def test_知らないキーと_doc_の無い本文は_400(c):
    assert _put(c, "1009", _doc("1009"), force=True).json()["error"]["code"] == "INVALID_PARAM"
    assert c.put("/api/stock/1009/model", json={"dry_run": True}).status_code == 400


def test_X_Forwarded_For_付きの書き込みは_403(c):
    proxied = {"X-Forwarded-For": "203.0.113.1"}
    r = c.put("/api/stock/1010/model", json={"doc": _doc("1010")}, headers=proxied)
    assert (r.status_code, r.json()["error"]["code"]) == (403, "FORBIDDEN")
    _put(c, "1010", _doc("1010"))
    r = c.patch("/api/stock/1010/model", json={"delete_rows": []}, headers={"X-Real-IP": "203.0.113.1"})
    assert r.status_code == 403
    assert _stored("10100") == [1]


def test_PATCH_で行を置き換えると新しい版になり値が変わる(c):
    _put(c, "1011", _doc("1011"))
    before = c.get("/api/stock/1011/model").json()
    growth = next(row for row in before["doc"]["rows"] if row["id"] == "rev_growth")
    r = c.patch("/api/stock/1011/model", json={"rows": [{**growth, "values": {"FY27E": 0.3, "FY28E": 0.08, "FY29E": 0.05}}]})
    assert r.status_code == 200, r.text
    assert (r.json()["revision"], r.json()["changes"]["replaced"]) == (2, ["rev_growth"])
    after = c.get("/api/stock/1011/model").json()
    assert [v["revision"] for v in after["revisions"]] == [1, 2]
    assert after["values"]["revenue"]["FY27E"] == pytest.approx(1300)
    assert _row_ids(c, "1011") == [row["id"] for row in before["doc"]["rows"]]
    old = c.get("/api/stock/1011/model", params={"revision": 1}).json()
    assert old["values"]["revenue"]["FY27E"] == pytest.approx(1100)


def test_PATCH_の_after_と_before_で途中に足し_無ければ末尾に足す(c):
    _put(c, "1012", _doc("1012"))
    note = {"id": "gross_note", "label": "メモ", "sectionId": "pl", "kind": "input", "unit": "jpy_m"}
    r = c.patch("/api/stock/1012/model", json={"rows": [
        {**note, "after": "revenue"},
        {**note, "id": "top", "sectionId": "drivers", "before": "rev_growth"},
        {**note, "id": "tail"},
    ]})
    assert r.status_code == 200, r.text
    assert r.json()["changes"]["added"] == ["gross_note", "top", "tail"]
    ids = _row_ids(c, "1012")
    assert ids[0] == "top"
    assert ids[ids.index("revenue") + 1] == "gross_note"
    assert ids[-1] == "tail"


def test_PATCH_で既存の行を_after_で動かす(c):
    _put(c, "1013", _doc("1013"))
    rows = c.get("/api/stock/1013/model").json()["doc"]["rows"]
    tax_rate = next(row for row in rows if row["id"] == "tax_rate")
    c.patch("/api/stock/1013/model", json={"rows": [{**tax_rate, "after": "payout"}]})
    ids = _row_ids(c, "1013")
    assert ids.index("tax_rate") == ids.index("payout") + 1
    assert ids.count("tax_rate") == 1


def test_PATCH_で行を消し_上位のキーを置き換える(c):
    _put(c, "1014", _doc("1014"))
    r = c.patch("/api/stock/1014/model", json={
        "delete_rows": ["revenue_yoy"],
        "set": {"scenarios": [{"id": "base", "label": "Base", "overrides": {}}], "sensitivity": None},
    })
    assert r.status_code == 200, r.text
    assert r.json()["changes"] == {"replaced": [], "added": [], "deleted": ["revenue_yoy"], "set": ["scenarios", "sensitivity"]}
    doc = c.get("/api/stock/1014/model").json()["doc"]
    assert "revenue_yoy" not in [row["id"] for row in doc["rows"]]
    assert [s["id"] for s in doc["scenarios"]] == ["base"]
    assert "sensitivity" not in doc


def test_PATCH_の結果が検証に落ちれば保存しない(c):
    _put(c, "1015", _doc("1015"))
    r = c.patch("/api/stock/1015/model", json={"delete_rows": ["revenue"]})
    assert r.status_code == 422
    rows = {i.get("rowId") for i in r.json()["error"]["issues"] if i["code"] == "UNKNOWN_ROW"}
    assert {"revenue", "revenue_yoy", "op_income"} <= rows
    assert _stored("10150") == [1]


def test_PATCH_の版が最新と違えば_409(c):
    _put(c, "1016", _doc("1016"))
    c.patch("/api/stock/1016/model", json={"delete_rows": ["revenue_yoy"]})
    r = c.patch("/api/stock/1016/model", json={"revision": 1, "delete_rows": ["capex"]})
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "VERSION_MISMATCH", "message": r.json()["error"]["message"], "revision": 2}
    assert c.patch("/api/stock/1016/model", json={"revision": 2, "set": {"charts": []}}).json()["revision"] == 3


def test_PATCH_の誤った指定は_400_でモデルが無ければ_404(c):
    assert c.patch("/api/stock/1017/model", json={"delete_rows": []}).status_code == 404
    _put(c, "1017", _doc("1017"))
    bad = [
        {"delete_rows": ["ghost"]},
        {"rows": [{"id": "x", "label": "x", "sectionId": "pl", "kind": "input", "unit": "jpy_m", "after": "ghost"}]},
        {"rows": [{"id": "x", "after": "revenue", "before": "revenue"}]},
        {"set": {"rows": []}},
        {"revision": "1"},
    ]
    for body in bad:
        r = c.patch("/api/stock/1017/model", json=body)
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
    c.patch("/api/stock/1019/model", json={"delete_rows": ["revenue_yoy"]})
    models = {m["code"]: m for m in c.get("/api/models").json()["models"]}
    assert models["10180"]["name"] == "マスタの名前"
    assert (models["10190"]["name"], models["10190"]["revision"], models["10190"]["as_of_date"]) == ("見本株式会社", 2, "2026-12-11")


def test_無い版と無い銘柄は_404(c):
    _put(c, "1020", _doc("1020"))
    assert c.get("/api/stock/1020/model", params={"revision": 9}).json()["error"]["code"] == "NOT_FOUND"
    assert c.get("/api/stock/1021/model").status_code == 404


@pytest.mark.parametrize("name", [None, 1, "", "   ", "x" * 121, "AI\nname", "AI\tname"])
def test_作成AI名の誤りは保存前に断る(c, name):
    r = _put(c, "2816", _doc("2816"), author_ai=name)
    assert r.status_code == 400 and "author_ai" in r.json()["error"]["message"]
    assert not _stored("28160")


def test_初版の作成AIが未記録でも後続の更新者と混同しない(c):
    doc = _doc("2817")
    assert _put(c, "2817", doc).json()["author_ai"] is None
    doc["meta"]["currentPrice"] += 1
    updated = _put(c, "2817", doc, author_ai="  Codex  ").json()
    assert updated["revision"] == 2 and updated["author_ai"] == "Codex"
    latest = c.get("/api/stock/2817/model").json()
    assert latest["creator_ai"] is None and latest["author_ai"] == "Codex"
    assert [r["author_ai"] for r in latest["revisions"]] == [None, "Codex"]
    listed = next(m for m in c.get("/api/models").json()["models"] if m["code"] == "28170")
    assert listed["creator_ai"] is None and listed["author_ai"] == "Codex"
