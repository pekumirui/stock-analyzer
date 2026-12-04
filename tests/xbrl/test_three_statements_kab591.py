from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.config import XBRL_ROW_PLACE_FIXES_PATH
from app.xbrl import three_statements as fst
from tests.xbrl.test_three_statements import NONCONSOL, M, Seeder, _tree_items, rows, table, x

IA_ONE_LINE = """
AssetsAbstract=資産の部
  NoncurrentAssetsAbstract=固定資産
    IntangibleAssets
    InvestmentsAndOtherAssetsAbstract=投資その他の資産
{ioa}
      InvestmentsAndOtherAssets
    NoncurrentAssets
  Assets
"""
IA_SPLIT = """
AssetsAbstract=資産の部
  NoncurrentAssetsAbstract=固定資産
    IntangibleAssetsAbstract=無形固定資産
      {ia}
      OtherIA
      IntangibleAssets
    InvestmentsAndOtherAssetsAbstract=投資その他の資産
      InvestmentSecurities
      OtherIOA
      InvestmentsAndOtherAssets
    NoncurrentAssets
  Assets
"""

LABELS = {
    "AllowanceForDoubtfulAccountsIOAByGroup": "貸倒引当金", "OtherIOA": "その他", "OtherIA": "その他",
    "InvestmentsAndOtherAssets": "投資その他の資産", "IntangibleAssets": "無形固定資産", "Goodwill": "のれん",
}


def _filing(s: Seeder, fid: int, doc: str, code: str, period_type: str, end: str, submitted: str, rows: list,
            tree: str, *, consolidated: bool = True) -> None:
    s.filing(fid, "edinet", period_type, end, submitted, code=code)
    s.db.execute(text("UPDATE xbrl_filings SET doc_id = :d WHERE id = :id"), {"d": doc, "id": fid})
    s.facts(fid, end, rows, consolidated=consolidated, dims=None if consolidated else NONCONSOL)
    s.roles(fid, [("rol_BalanceSheet", "BS", consolidated, False, _tree_items(tree))])


def _ioa_tree(*keys: str) -> str:
    return IA_ONE_LINE.format(ioa="\n".join(f"      {k}" for k in keys))


def _goodwill(s: Seeder) -> None:
    s.stock("43950", "第3四半期だけのれんを投資その他の資産の中に印字")
    _filing(s, 5941, "S100MV45", "43950", "Q3", "2021-09-30", "2021-11-12 15:24:00", [
        x("IntangibleAssets", "i", 54.008), x("Goodwill", "i", 299.367),
        x("ClaimsProvableInBankruptcyClaimsProvableInRehabilitationAndOther", "i", 0.162), x("OtherIOA", "i", 63.071),
        x("AllowanceForDoubtfulAccountsIOAByGroup", "i", -0.162), x("InvestmentsAndOtherAssets", "i", 362.438),
        x("NoncurrentAssets", "i", 416.446), x("Assets", "i", 416.446),
    ], _ioa_tree("Goodwill", "ClaimsProvableInBankruptcyClaimsProvableInRehabilitationAndOther", "OtherIOA",
                 "AllowanceForDoubtfulAccountsIOAByGroup"))
    _filing(s, 5942, "S100O1BC", "43950", "FY", "2022-03-31", "2022-03-25 15:00:00", [
        x("Goodwill", "i", 236.187), x("OtherIA", "i", 311.518), x("IntangibleAssets", "i", 547.705),
        x("InvestmentSecurities", "i", 0), x("OtherIOA", "i", 52.871), x("InvestmentsAndOtherAssets", "i", 52.871),
        x("NoncurrentAssets", "i", 600.576), x("Assets", "i", 600.576),
    ], IA_SPLIT.format(ia="Goodwill"))


def _labels(s: Seeder) -> None:
    for local, label in LABELS.items():
        s.db.execute(text("UPDATE xbrl_elements SET label_ja = :l WHERE local_name = :n"), {"l": label, "n": local})


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    s = Seeder()
    for seed in (_goodwill, _labels):
        seed(s)
    s.close()


def cells(row: dict) -> list[float | None]:
    return [None if c is None else c["value"] for c in row["cells"]]


def test_goodwill_printed_in_investments_gets_its_own_row() -> None:
    got = rows(table("43950"))
    split = got["Goodwill#S100MV45"]
    assert split["label"] == "のれん" and cells(split) == [299.367 * M, None]
    assert cells(got["Goodwill"]) == [None, 236.187 * M]


def test_place_fixes_are_well_formed() -> None:
    raw = json.loads(XBRL_ROW_PLACE_FIXES_PATH.read_text(encoding="utf-8"))
    seen = set()
    for item in raw["fixes"]:
        assert len(item["code"]) == 5 and isinstance(item["consolidated"], bool)
        assert item["statement"] in fst.STATEMENTS and item["doc_id"] and item["key"] and item["evidence"]
        assert item["as"] and item["as"] != item["key"]
        key = (item["code"], item["consolidated"], item["doc_id"], item["statement"], item["key"])
        assert key not in seen
        seen.add(key)
    assert sum(len(v) for by_doc in fst._place_fixes().values() for v in by_doc.values()) == len(raw["fixes"])
