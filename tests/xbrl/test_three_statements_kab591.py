from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.config import XBRL_ROW_MERGE_EXCLUSIONS_PATH, XBRL_ROW_PLACE_FIXES_PATH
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
RELOCATION_NCL = """
LiabilitiesAbstract=負債の部
  CurrentLiabilitiesAbstract=流動負債
    AccountsPayableOther
    CurrentLiabilities
  NoncurrentLiabilitiesAbstract=固定負債
    ext:AllowanceForLossOfTransferringHeadquarterNCL
    NoncurrentLiabilities
  Liabilities
"""
RELOCATION_CL = """
LiabilitiesAbstract=負債の部
  CurrentLiabilitiesAbstract=流動負債
    AccountsPayableOther
    ext:{key}
    CurrentLiabilities
  Liabilities
"""
LABELS = {
    "AllowanceForDoubtfulAccountsIOAByGroup": "貸倒引当金", "OtherIOA": "その他", "OtherIA": "その他",
    "InvestmentsAndOtherAssets": "投資その他の資産", "IntangibleAssets": "無形固定資産", "Goodwill": "のれん",
    "AllowanceForLossOfTransferringHeadquarterNCL": "本社移転損失引当金",
    "ProvisionForHeadOfficeRelocationExpenseCL": "本社移転損失引当金",
}
CUSTOM = "x"


def ext(local: str, kind: str, value: float) -> tuple:
    return x(local, kind, value, CUSTOM)


def _filing(s: Seeder, fid: int, doc: str, code: str, period_type: str, end: str, submitted: str, rows: list,
            tree: str, *, consolidated: bool = True) -> None:
    s.filing(fid, "edinet", period_type, end, submitted, code=code)
    s.db.execute(text("UPDATE xbrl_filings SET doc_id = :d WHERE id = :id"), {"d": doc, "id": fid})
    s.facts(fid, end, rows, consolidated=consolidated, dims=None if consolidated else NONCONSOL)
    s.roles(fid, [("rol_BalanceSheet", "BS", consolidated, False, _tree_items(tree))])


def _ioa_tree(*keys: str) -> str:
    return IA_ONE_LINE.format(ioa="\n".join(f"      {k}" for k in keys))


def _other_ia(s: Seeder) -> None:
    s.stock("18660", "第1四半期だけ投資その他の資産のその他を OtherIA で付けた")
    _filing(s, 5931, "S100GP70", "18660", "Q1", "2019-06-30", "2019-08-08 14:24:00", [
        x("IntangibleAssets", "i", 256.501), x("InvestmentSecurities", "i", 6133.829),
        x("LongTermLoansReceivable", "i", 52.383), x("NetDefinedBenefitAsset", "i", 601.953),
        x("DeferredTaxAssets", "i", 46.265), x("OtherIA", "i", 1577.741),
        x("AllowanceForDoubtfulAccountsIOAByGroup", "i", -33.856), x("InvestmentsAndOtherAssets", "i", 8378.315),
        x("NoncurrentAssets", "i", 8634.816), x("Assets", "i", 8634.816),
    ], _ioa_tree("InvestmentSecurities", "LongTermLoansReceivable", "NetDefinedBenefitAsset", "DeferredTaxAssets",
                 "OtherIA", "AllowanceForDoubtfulAccountsIOAByGroup"))
    _filing(s, 5932, "S100Y1866", "18660", "FY", "2026-03-31", "2026-06-26 15:00:00", [
        x("Software", "i", 100), x("OtherIA", "i", 20), x("IntangibleAssets", "i", 120),
        x("InvestmentSecurities", "i", 7000), x("OtherIOA", "i", 1500), x("InvestmentsAndOtherAssets", "i", 8500),
        x("NoncurrentAssets", "i", 8620), x("Assets", "i", 8620),
    ], IA_SPLIT.format(ia="Software"))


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


def _relocation(s: Seeder) -> None:
    s.stock("60370", "本社移転損失引当金の要素が固定負債から流動負債へ")
    _filing(s, 5951, "S1009VPY", "60370", "Q2", "2017-01-31", "2017-03-14 15:06:00", [
        x("AccountsPayableOther", "i", 36.2), x("CurrentLiabilities", "i", 36.2),
        ext("AllowanceForLossOfTransferringHeadquarterNCL", "i", 17.884), x("NoncurrentLiabilities", "i", 17.884),
        x("Liabilities", "i", 54.084),
    ], RELOCATION_NCL, consolidated=False)
    _filing(s, 5952, "S100KYAS", "60370", "Q2", "2021-01-31", "2021-03-12 15:00:00", [
        x("AccountsPayableOther", "i", 50), ext("AllowanceForLossOfTransferringHeadquarterNCL", "i", 32),
        x("CurrentLiabilities", "i", 82), x("Liabilities", "i", 82),
    ], RELOCATION_CL.format(key="AllowanceForLossOfTransferringHeadquarterNCL"), consolidated=False)
    _filing(s, 5953, "S100R6037", "60370", "Q2", "2023-01-31", "2023-03-14 15:00:00", [
        x("AccountsPayableOther", "i", 40), ext("ProvisionForHeadOfficeRelocationExpenseCL", "i", 10),
        x("CurrentLiabilities", "i", 50), x("Liabilities", "i", 50),
    ], RELOCATION_CL.format(key="ProvisionForHeadOfficeRelocationExpenseCL"), consolidated=False)


PROVISION_HEAD = """
LiabilitiesAbstract=負債の部
  NoncurrentLiabilitiesAbstract=固定負債
    LongTermLoansPayable
    ProvisionNCLAbstract=引当金
      ProvisionForDirectorsRetirementBenefits
      ext:ProvisionForExecutiveRetirementBenefitsNCL
      ProvisionNCL
    NoncurrentLiabilities
  Liabilities
"""
PROVISION_FLAT = """
LiabilitiesAbstract=負債の部
  NoncurrentLiabilitiesAbstract=固定負債
    LongTermLoansPayable
    {key}
    NoncurrentLiabilities
  Liabilities
"""
PROVISION_LABELS = {
    "ProvisionForDirectorsRetirementBenefits": "役員退職慰労引当金", "ProvisionNCL": "引当金",
    "ProvisionForExecutiveRetirementBenefitsNCL": "役員退職給付引当金",
}


def _provision(s: Seeder) -> None:
    s.stock("93060", "役員退職慰労引当金を 2023-03 から引当金の外に宣言")
    _filing(s, 5981, "S100LNGO", "93060", "FY", "2021-03-31", "2021-06-25 15:00:00", [
        x("LongTermLoansPayable", "i", 9700.6), x("ProvisionForDirectorsRetirementBenefits", "i", 28.5),
        ext("ProvisionForExecutiveRetirementBenefitsNCL", "i", 1.66), x("ProvisionNCL", "i", 30.16),
        x("NoncurrentLiabilities", "i", 9730.76), x("Liabilities", "i", 9730.76),
    ], PROVISION_HEAD)
    _filing(s, 5982, "S100O8P9", "93060", "FY", "2022-03-31", "2022-06-28 15:00:00", [
        x("LongTermLoansPayable", "i", 10317.0), x("ProvisionForDirectorsRetirementBenefits", "i", 28.5),
        x("ProvisionNCL", "i", 28.5), x("NoncurrentLiabilities", "i", 10345.5), x("Liabilities", "i", 10345.5),
    ], PROVISION_HEAD)
    _filing(s, 5983, "S100Y9SP", "93060", "FY", "2026-03-31", "2026-06-22 15:00:00", [
        x("LongTermLoansPayable", "i", 9856), x("ProvisionForDirectorsRetirementBenefits", "i", 28.5),
        x("NoncurrentLiabilities", "i", 9884.5), x("Liabilities", "i", 9884.5),
    ], PROVISION_FLAT.format(key="ProvisionForDirectorsRetirementBenefits"))
    _filing(s, 5984, "S100ZE35", "93060", "Q2", "2026-09-30", "2026-11-12 15:00:00", [
        x("LongTermLoansPayable", "i", 9414), x("ProvisionNCL", "i", 3.6), x("NoncurrentLiabilities", "i", 9417.6),
        x("Liabilities", "i", 9417.6),
    ], PROVISION_FLAT.format(key="ProvisionNCL"))


def _labels(s: Seeder) -> None:
    for local, label in {**LABELS, **PROVISION_LABELS}.items():
        s.db.execute(text("UPDATE xbrl_elements SET label_ja = :l WHERE local_name = :n"), {"l": label, "n": local})


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    s = Seeder()
    for seed in (_other_ia, _goodwill, _relocation, _provision, _labels):
        seed(s)
    s.close()


def cells(row: dict) -> list[float | None]:
    return [None if c is None else c["value"] for c in row["cells"]]


def _no_fixes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fst, "_place_fixes", dict)


def test_other_ia_of_the_listed_quarters_is_the_other_of_investments(monkeypatch) -> None:
    got = rows(table("18660"))
    assert cells(got["OtherIOA"]) == [1577.741 * M, 1500 * M]
    assert cells(got["OtherIA"]) == [None, 20 * M]
    _no_fixes(monkeypatch)
    assert cells(rows(table("18660"))["OtherIA"]) == [1577.741 * M, 20 * M]


def test_goodwill_printed_in_investments_gets_its_own_row() -> None:
    got = rows(table("43950"))
    split = got["Goodwill#S100MV45"]
    assert split["label"] == "のれん" and cells(split) == [299.367 * M, None]
    assert cells(got["Goodwill"]) == [None, 236.187 * M]


def test_relocation_allowance_of_the_listed_quarter_stays_in_noncurrent_liabilities() -> None:
    got = rows(table("60370", consolidated=False))
    assert cells(got["ext:AllowanceForLossOfTransferringHeadquarterNCL#S1009VPY"]) == [17.884 * M, None, None]
    assert cells(got["ext:AllowanceForLossOfTransferringHeadquarterNCL"]) == [None, 32 * M, None]
    assert cells(got["ext:ProvisionForHeadOfficeRelocationExpenseCL"]) == [None, None, 10 * M]


def test_place_fixes_are_well_formed() -> None:
    raw = json.loads(XBRL_ROW_PLACE_FIXES_PATH.read_text(encoding="utf-8"))
    seen = set()
    for item in raw["fixes"]:
        assert len(item["code"]) == 5 and isinstance(item["consolidated"], bool)
        assert item["statement"] in fst.STATEMENTS and item["doc_id"] and item["key"] and item["evidence"]
        assert item.get("as") != item["key"]
        key = (item["code"], item["consolidated"], item["doc_id"], item["statement"], item["key"])
        assert key not in seen
        seen.add(key)
    assert sum(len(v) for by_doc in fst._place_fixes().values() for v in by_doc.values()) == len(raw["fixes"])


def test_merge_exclusions_are_well_formed() -> None:
    raw = json.loads(XBRL_ROW_MERGE_EXCLUSIONS_PATH.read_text(encoding="utf-8"))
    for item in raw["pairs"]:
        assert len(item["code"]) == 5 and item["statement"] in fst.STATEMENTS and item["evidence"]
        assert len(set(item["keys"])) == 2


def test_directors_retirement_of_the_older_reports_stays_inside_the_provisions(monkeypatch) -> None:
    got = rows(table("93060"))
    inside = got["ProvisionForDirectorsRetirementBenefits#ProvisionNCL"]
    assert inside["label"] == "役員退職慰労引当金" and cells(inside) == [28.5 * M, 28.5 * M, None, None]
    assert cells(got["ProvisionForDirectorsRetirementBenefits"]) == [None, None, 28.5 * M, None]
    _no_fixes(monkeypatch)
    assert cells(rows(table("93060"))["ProvisionForDirectorsRetirementBenefits"]) == [28.5 * M, 28.5 * M, 28.5 * M, None]
