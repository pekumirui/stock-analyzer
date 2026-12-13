from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from tests.fin_model.sample_model import sample_doc
from tests.market.test_stock_financials import STITCH, _bs, _stitched
from tests.xbrl.test_three_statements import Seeder

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools as et
import log_mcp as m

LATE = "56560"
DATE_CODES = {"VALUATION_MISSING", "CASH_DATE_MISMATCH", "STALE_BS", "FUTURE_BS"}


@pytest.fixture(scope="module")
def seeder(_fresh_db_per_file):
    s = Seeder()
    _stitched(s)
    s.stock(LATE, "あとから四半期")
    s.filing(951, "edinet", "FY", "2025-03-31", "2025-05-10 15:00:00", code=LATE)
    s.facts(951, "2025-03-31", _bs(40))
    s.db.commit()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _mcp_over_test_client(seeder, c, monkeypatch):
    def app_request(base, method, path, params, timeout, body=None):
        r = c.request(method, path, params=params, json=body)
        return r.status_code, r.text

    monkeypatch.setattr(et, "app_request", app_request)


def _doc(code: str, as_of: str, valuation: dict | None = None) -> dict:
    doc = sample_doc()
    doc["meta"]["code"] = code
    doc["meta"]["asOfDate"] = as_of
    if valuation is not None:
        doc["valuation"] = valuation
    return doc


def _dry_run(c, code: str, doc: dict) -> list[tuple[str, str]]:
    r = c.put(f"/api/stock/{code}/model", json={"doc": doc, "dry_run": True})
    assert r.status_code == 200, r.text
    return [(i["code"], i["message"]) for i in r.json()["issues"] if i["code"] in DATE_CODES]


def _compute(args: dict) -> list[tuple[str, str]]:
    text, err = m.call_tool("model_compute", args)
    assert not err, text
    lines = text.split("## issues\n", 1)[1].splitlines()
    return [(code, message) for _, code, _, message in (line.split("\t") for line in lines if "\t" in line) if code in DATE_CODES]


def test_valuation_が無く読める_BS_があれば直近の期末日を添えて警告する(c):
    [(code, message)] = _dry_run(c, STITCH, _doc(STITCH, "2025-06-20"))
    assert code == "VALUATION_MISSING"
    assert "基準日 2025-06-20 に読める直近 BS は 2025-03-31" in message and "「期中の評価」" in message


@pytest.mark.parametrize(("as_of", "latest"), [
    ("2025-06-20", "2025-03-31"),
    ("2025-06-19", "2024-09-30"),
    ("2024-11-10", "2024-09-30"),
    ("2024-11-09", "2024-03-31"),
    ("2024-06-20", "2024-03-31"),
])
def test_基準日の開示まで含めて読める一番新しい期末日を使い_連結が無ければ個別を使う(c, as_of, latest):
    [(code, message)] = _dry_run(c, STITCH, _doc(STITCH, as_of))
    assert code == "VALUATION_MISSING" and f"直近 BS は {latest}。" in message


def test_BS_が無い銘柄と基準日より前の銘柄では何も言わない(c):
    assert _dry_run(c, "2101", _doc("2101", "2026-12-11")) == []
    assert _dry_run(c, STITCH, _doc(STITCH, "2024-06-19")) == []


def test_latestBsDate_を書かなくても古い現金の時点を_STALE_BS_で知らせる(c):
    old = {"date": "2024-09-30", "cashDate": "2024-09-30"}
    assert _dry_run(c, STITCH, _doc(STITCH, "2025-06-20", old)) == [
        ("STALE_BS", "現金の時点 2024-09-30 より新しい BS（2025-03-31）がある")]
    assert _dry_run(c, STITCH, _doc(STITCH, "2025-06-20", {"date": "2025-03-31", "cashDate": "2025-03-31"})) == []


def test_書いた_latestBsDate_と調べた日付は新しい方と比べる(c):
    written_old = {"date": "2024-09-30", "cashDate": "2024-09-30", "latestBsDate": "2024-03-31"}
    assert [code for code, _ in _dry_run(c, STITCH, _doc(STITCH, "2025-06-20", written_old))] == ["STALE_BS"]
    written_new = {"date": "2025-03-31", "cashDate": "2025-03-31", "latestBsDate": "2025-06-30"}
    assert _dry_run(c, STITCH, _doc(STITCH, "2025-08-20", written_new)) == [
        ("STALE_BS", "現金の時点 2025-03-31 より新しい BS（2025-06-30）がある")]


def test_保存と読み出しと試算で同じ文書なら同じ警告が出る(c):
    doc = _doc(STITCH, "2025-06-20", {"date": "2024-09-30", "cashDate": "2024-06-30"})
    expected = _dry_run(c, STITCH, doc)
    assert [code for code, _ in expected] == ["CASH_DATE_MISMATCH", "STALE_BS"]
    saved = c.put(f"/api/stock/{STITCH}/model", json={"doc": doc}).json()
    assert [(i["code"], i["message"]) for i in saved["issues"] if i["code"] in DATE_CODES] == expected
    patched = c.patch(f"/api/stock/{STITCH}/model", json={"set": {"charts": []}, "dry_run": True}).json()
    assert [(i["code"], i["message"]) for i in patched["issues"] if i["code"] in DATE_CODES] == expected
    got = c.get(f"/api/stock/{STITCH}/model").json()
    assert [(i["code"], i["message"]) for i in got["issues"] if i["code"] in DATE_CODES] == expected
    assert [args[:2] for args in got["plan"]["dateWarnings"]] == [list(pair) for pair in expected]
    assert _compute({"code": STITCH}) == expected
    assert _compute({"doc": doc}) == expected


def test_読み出しは保存のあとに出た_BS_で警告を作り直す(c, seeder):
    doc = _doc(LATE, "2025-09-01", {"date": "2025-03-31", "cashDate": "2025-03-31"})
    assert c.put(f"/api/stock/{LATE}/model", json={"doc": doc}).status_code == 200
    assert c.get(f"/api/stock/{LATE}/model").json()["issues"] == []
    seeder.filing(952, "tdnet", "Q1", "2025-06-30", "2025-08-01 15:00:00", code=LATE)
    seeder.facts(952, "2025-06-30", _bs(45))
    seeder.db.commit()
    issues = c.get(f"/api/stock/{LATE}/model").json()["issues"]
    assert [(i["code"], i["message"]) for i in issues] == [("STALE_BS", "現金の時点 2025-03-31 より新しい BS（2025-06-30）がある")]
    assert _compute({"code": LATE}) == [("STALE_BS", "現金の時点 2025-03-31 より新しい BS（2025-06-30）がある")]
