from __future__ import annotations

import pytest
from sqlalchemy import text

from app.db import FINANCIAL_TABLE_VERSION, SessionLocal, data_version
from app.xbrl import three_statements as fst
from app.xbrl.store import delete_filing_payload
from tests.xbrl.test_three_statements import (
    CODE, NONCONSOL, SINGLE, M, Seeder, _presentation, seed, x,
)

STITCH = "55550"


def _bs(cash: float, *extra: tuple) -> list[tuple]:
    return [x("CashAndDeposits", "i", cash), x("Assets", "i", cash), *extra, x("LiabilitiesAndNetAssets", "i", cash)]


def _stitched(s: Seeder) -> None:
    s.stock(STITCH, "途中から連結")
    s.filing(901, "edinet", "FY", "2024-03-31", "2024-06-20 15:00:00", code=STITCH)
    s.facts(901, "2024-03-31", _bs(10))
    s.text_fact(901, "jpdei_cor", fst.DEI_CONSOLIDATED, "false")
    s.filing(902, "tdnet", "Q2", "2024-09-30", "2024-11-10 15:00:00", code=STITCH)
    s.facts(902, "2024-09-30", _bs(20, x("NonControllingInterests", "i", 2)))
    s.filing(903, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=STITCH)
    s.facts(903, "2025-03-31", _bs(30, x("NonControllingInterests", "i", 3)))
    s.facts(903, "2025-03-31", _bs(25), consolidated=False, dims=NONCONSOL)
    s.text_fact(903, "jpdei_cor", fst.DEI_CONSOLIDATED, "true")


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    seed(lambda s: (_stitched(s), _presentation(s)))


def test_financials(c) -> None:
    r = c.get("/api/stock/1234/financials")
    assert r.status_code == 200
    d = r.json()
    assert (d["code"], d["name"], d["statement"], d["consolidated"], d["basis"]) == (CODE, "テスト", "BS", True, "連結")
    assert d["unit"] == "JPY" and d["accounting_standards"] == ["JPGAAP"] and d["empty"] is None
    assert [p["label"] for p in d["periods"]] == ["24.09", "25.03", "25.06", "25.09", "25.12"]
    assert d["periods"][-1] == {"period_end": "2025-12-31", "label": "25.12", "period_type": "Q3", "source": "edinet",
                                "source_label": "有報", "doc_id": "D8", "submitted_at": "2026-02-12 15:00",
                                "accounting_standard": "JPGAAP", "consolidated": True, "irregular": False,
                                "mixed_quarter": False}
    assert d["summary"] == "general"
    rows = {row["key"]: row for row in d["rows"]}
    assert rows["goodwill"]["cells"][-1] == {"value": 6 * M, "source": "tdnet", "elements": ["Goodwill"]}
    assert rows["goodwill"]["cells"][2] == {"value": 3 * M, "source": "tdnet_pdf", "elements": ["Goodwill"]}
    assert set(rows["goodwill"]) == {
        "key", "label", "unit", "role", "kind", "elements", "heads", "cells",
    }
    assert (rows["goodwill"]["role"], rows["goodwill"]["kind"], rows["goodwill"]["elements"]) == ("item", "pick", ["Goodwill"])
    assert rows["goodwill"]["heads"] == [{"key": "assets", "name": "資産"}, {"key": "noncurrent_assets", "name": "固定資産"}]
    assert rows["other_current_assets"]["kind"] == "rest"
    assert rows["current_assets"]["role"] == "subtotal" and rows["total_liabilities"]["role"] == "total"
    assert rows["total_assets"]["role"] == "grand" and rows["liabilities_and_net_assets"]["role"] == "grand"
    assert rows["liabilities_and_net_assets"]["heads"] == []
    assert not any(row["key"].startswith(("pdf:", "ext:")) for row in d["rows"])

    d = c.get(f"/api/stock/{CODE}/financials?statement=PL&periods=2").json()
    assert d["cumulative"] is True and [p["label"] for p in d["periods"]] == ["25.06", "25.09"]


def test_financials_consolidated_param(c) -> None:
    d = c.get(f"/api/stock/{SINGLE}/financials").json()
    assert (d["consolidated"], d["basis"], d["empty"]) == (False, "個別", None)
    d = c.get(f"/api/stock/{SINGLE}/financials?consolidated=true").json()
    assert d["consolidated"] is True and d["rows"] == [] and d["periods"] == []
    assert d["empty"]["reason"] == "no_material" and d["empty"]["other_basis_available"] is True
    d = c.get(f"/api/stock/{CODE}/financials?consolidated=false").json()
    assert d["consolidated"] is False and [p["label"] for p in d["periods"]] == ["25.03"]


def test_financials_auto_fills_periods_before_consolidation_with_single(c) -> None:
    d = c.get(f"/api/stock/{STITCH}/financials").json()
    assert (d["consolidated"], d["basis"], d["empty"]) == (None, "連結・個別", None)
    assert [(p["label"], p["consolidated"]) for p in d["periods"]] == [
        ("24.03", False), ("24.09", True), ("25.03", True)]
    rows = {row["key"]: row for row in d["rows"]}
    assert d["summary"] == "plain"
    assert [cell and cell["value"] for cell in rows["total_assets"]["cells"]] == [10 * M, 20 * M, 30 * M]

    d = c.get(f"/api/stock/{STITCH}/financials?periods=2").json()
    assert (d["consolidated"], d["basis"]) == (True, "連結")
    d = c.get(f"/api/stock/{STITCH}/financials?consolidated=true").json()
    assert [p["label"] for p in d["periods"]] == ["24.09", "25.03"]
    d = c.get(f"/api/stock/{STITCH}/financials?consolidated=false").json()
    assert [(p["label"], p["consolidated"]) for p in d["periods"]] == [("24.03", False), ("25.03", False)]


def test_financials_errors(c) -> None:
    assert c.get("/api/stock/9999/financials").status_code == 404
    assert c.get("/api/stock/xx/financials").status_code == 400
    for q in ("statement=SS", "periods=0", "periods=21", "consolidated=yes"):
        assert c.get(f"/api/stock/{CODE}/financials?{q}").status_code == 422


def _version() -> int:
    with SessionLocal() as db:
        return data_version(db, FINANCIAL_TABLE_VERSION)


def test_financials_follows_reparse(c) -> None:
    before = c.get(f"/api/stock/{CODE}/financials")
    assert c.get(f"/api/stock/{CODE}/financials").content == before.content
    assert before.json()["periods"][-1]["doc_id"] == "D8"
    with SessionLocal() as db:
        delete_filing_payload(db, 8)
        db.commit()
    after = c.get(f"/api/stock/{CODE}/financials").json()
    assert after["periods"][-1]["doc_id"] != "D8"


@pytest.mark.parametrize("sql", [
    "UPDATE xbrl_filings SET title = 'x' WHERE id = 1",
    "UPDATE xbrl_elements SET label_ja = label_ja || 'x' WHERE id = (SELECT min(id) FROM xbrl_elements)",
    ("INSERT INTO xbrl_presentation_roles (filing_id, role, seq, statement, is_consolidated, is_ifrs, items_json, "
     "generated_at) VALUES (1, 'rol_x', 99, 'BS', 1, 0, '[]', '2026-01-01')"),
])
def test_financial_inputs_bump_version(sql: str) -> None:
    before = _version()
    with SessionLocal() as db:
        db.execute(text(sql))
        db.commit()
    assert _version() > before
