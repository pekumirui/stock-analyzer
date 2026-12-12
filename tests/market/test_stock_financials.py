from __future__ import annotations

import pytest

from app.db import SessionLocal
from app.xbrl import three_statements as fst
from app.xbrl.store import delete_filing_payload
from tests.xbrl.test_three_statements import (
    CODE, NONCONSOL, SEGMENT, SINGLE, M, Seeder, _presentation, seed, x,
)

STITCH = "55550"
FULL = "215A0"


def _full(s: Seeder) -> None:
    s.stock(FULL, "明細テスト")
    cash = "CashAndCashEquivalents"
    cf = "NetCashProvidedByUsedInOperatingActivities"
    for fid, end, submitted in [(921, "2026-07-31", "2026-09-10"), (922, "2026-10-31", "2026-12-10")]:
        s.filing(fid, "tdnet", "Q1" if fid == 921 else "Q2", end, submitted + " 15:30:00", code=FULL)
        s.facts(fid, end, [x("AdvancesPaid", "i", 14181.816), x("Assets", "i", 40163.535),
                           x("NetSales", "d", 21986.776), ("jppfs_cor", "EPS", "d", 34.37, "JPYPerShares"),
                           x(cf, "d", 1933.9), x(cash, "i", 16780.143)], start="2026-05-01")
        if fid == 922:
            s.facts(fid, end, [x("RefundLiabilitiesCL", "i", 0, "company")])
            s.facts(fid, "2026-04-30", [x(cash, "i", 16530.413)], relative=None)
        s.facts(fid, "2026-04-30", [x(cash, "i", 8)], relative=None, dims=SEGMENT)
        s.facts(fid, "2026-04-30", [x(cash, "i", 9)], relative=None, consolidated=False, dims=NONCONSOL)
        s.facts(fid, "2025-10-31", [x(cash, "i", 10)], relative="prior1")
        s.roles(fid, [
            ("rol_BalanceSheet", "BS", True, False, ["AdvancesPaid", "Assets", ("RefundLiabilitiesCL", None, "company")]),
            ("rol_StatementOfIncome", "PL", True, False, ["NetSales", "EPS"]),
            ("rol_StatementOfCashFlows", "CF", True, False,
             [cf, (cash, "periodStartLabel"), (cash, "periodEndLabel")]),
        ])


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
    seed(lambda s: (_stitched(s), _presentation(s), _full(s)))


def test_full_statements_keep_values_separate_from_the_summary(c) -> None:
    url = f"/api/stock/{FULL}/financials"
    default = c.get(url).json()
    table = c.get(url, params={"detail": "full"}).json()
    assert table["summary"] == "full" and default["summary"] != "full"
    assert c.get(url + "?detail=summary").json() == default
    assert [r["key"] for r in table["rows"]] == ["AdvancesPaid", "Assets", "ext:RefundLiabilitiesCL"]
    assert table["rows"][0]["cells"][-1] == {"value": 14181816000, "source": "tdnet"}
    assert table["rows"][2]["cells"] == [None, {"value": 0, "source": "tdnet"}]
    assert all(r["kind"] == "pick" for r in table["rows"])
    before = c.get(url + "?detail=full&as_of=2026-12-10T15:29").json()
    assert [r["key"] for r in before["rows"]] == ["AdvancesPaid", "Assets"]
    assert [p["doc_id"] for p in before["periods"]] == ["D921"]
    pl = c.get(url + "?detail=full&statement=PL&periods=1").json()
    assert pl["rows"][1]["unit"] == "per_share"
    assert pl["rows"][1]["cells"] == [{"value": 34.37, "source": "tdnet"}]
    assert c.get(url + "?detail=bad").status_code == 422


def test_full_cf_opening_uses_only_disclosed_start_in_the_same_filing(c) -> None:
    url = f"/api/stock/{FULL}/financials?statement=CF"
    table = c.get(url + "&detail=full").json()
    opening, closing = table["rows"][-2:]
    assert opening["key"] == "CashAndCashEquivalents@start"
    assert opening["cells"] == [None, {"value": 16530413000, "source": "tdnet"}]
    assert closing["key"] == "CashAndCashEquivalents"
    assert closing["cells"][-1]["value"] == 16780143000
    assert not any("@start" in r["key"] for r in c.get(url).json()["rows"])


def test_full_mixed_sources_and_bases(c) -> None:
    table = c.get(f"/api/stock/{CODE}/financials?detail=full").json()
    goodwill = next(r for r in table["rows"] if r["key"] == "Goodwill")
    assert goodwill["cells"][2] == {"value": 3 * M, "source": "tdnet_pdf"}
    assert goodwill["cells"][-1] == {"value": 6 * M, "source": "tdnet"}
    stitched = c.get(f"/api/stock/{STITCH}/financials?detail=full").json()
    assert stitched["basis"] == "連結・個別"
    assert [p["consolidated"] for p in stitched["periods"]] == [False, True, True]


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


def test_financials_shows_commit_after_previous_request(c) -> None:
    before = c.get(f"/api/stock/{CODE}/financials")
    assert c.get(f"/api/stock/{CODE}/financials").content == before.content
    assert before.json()["periods"][-1]["doc_id"] == "D8"
    with SessionLocal() as db:
        delete_filing_payload(db, 8)
        db.commit()
    after = c.get(f"/api/stock/{CODE}/financials").json()
    assert after["periods"][-1]["doc_id"] != "D8"
