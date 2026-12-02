from __future__ import annotations

import pytest

from app.db import SessionLocal
from app.xbrl import fs_summary
from app.xbrl import three_statements as fst
from app.xbrl.fs_chart import CHART_ITEMS
from tests.xbrl.test_three_statements import M, Seeder, p, x

OWN = "jpcrp030000-asr_E99999-000"
GENERAL = "62601"
IFRS = "62602"
BANK = "62603"
INSURER = "62604"
IFRS_PLAIN = "62605"
PDF = "62606"
USGAAP = "62607"
NO_AOCI_TOTAL = "62608"
SWITCHED = "62609"
ELECTRIC = "62612"
ELECTRIC_TOTAL = "62614"
TELECOM = "62613"
IFRS_FILER_JP_ELEMENTS = "62610"
OWN_ELEMENT = "62611"

ASSET_ROWS = {
    fs_summary.GENERAL: ("cash", "receivables", "inventories", "other_current_assets", "ppe", "goodwill",
                         "investment_securities", "other_noncurrent_assets", "deferred_assets"),
    fs_summary.BANK: ("bank_cash", "loans", "securities", "other_assets"),
    fs_summary.PLAIN: ("total_assets",),
}
CLAIM_ROWS = {
    fs_summary.GENERAL: ("payables", "short_debt", "lease_current", "income_taxes_payable", "contract_liabilities",
                         "current_provisions", "other_current_liabilities", "long_debt", "lease_noncurrent",
                         "retirement_benefits", "deferred_tax_liabilities", "asset_retirement_obligations",
                         "other_noncurrent_liabilities", "special_reserves", "equity", "other_net_assets"),
    fs_summary.BANK: ("deposits", "other_liabilities", "equity", "other_net_assets"),
    fs_summary.PLAIN: ("total_liabilities", "equity", "other_net_assets"),
}


def own(local: str, value: float) -> tuple:
    return x(local, "i", value, OWN)


def ifrs(local: str, value: float) -> tuple:
    return x(local, "i", value, "jpigp_cor")


GENERAL_FY = [
    x("CashAndDeposits", "i", 100), x("NotesAndAccountsReceivableTrade", "i", 50), x("NotesReceivableTrade", "i", 20),
    x("AccountsReceivableTrade", "i", 30), x("ElectronicallyRecordedMonetaryClaimsOperatingCA", "i", 5),
    own("AccountsReceivableTradeOwn", 9), x("Inventories", "i", 40), x("MerchandiseAndFinishedGoods", "i", 25),
    x("WorkInProcess", "i", 15), x("OtherCA", "i", 6), x("CurrentAssets", "i", 210),
    x("PropertyPlantAndEquipment", "i", 80), x("Goodwill", "i", 10), x("InvestmentSecurities", "i", 20),
    x("OtherIOA", "i", 15), x("NoncurrentAssets", "i", 125), x("DeferredAssets", "i", 3), x("Assets", "i", 338),
    x("NotesAndAccountsPayableTrade", "i", 30), x("ElectronicallyRecordedObligationsOperatingCL", "i", 4),
    x("ShortTermLoansPayable", "i", 20), x("CurrentPortionOfLongTermLoansPayable", "i", 5),
    x("CommercialPapersLiabilities", "i", 10), x("LeaseObligationsCL", "i", 2), own("ShortTermBorrowingsOwn", 7),
    x("IncomeTaxesPayable", "i", 3), x("ProvisionForBonuses", "i", 2), x("OtherCL", "i", 7),
    x("CurrentLiabilities", "i", 90), x("LongTermLoansPayable", "i", 40),
    x("BondsPayable", "i", 30), x("LeaseObligationsNCL", "i", 6), x("NetDefinedBenefitLiability", "i", 9),
    x("NoncurrentLiabilities", "i", 85), x("Liabilities", "i", 175), x("ShareholdersEquity", "i", 140),
    x("ValuationDifferenceOnAvailableForSaleSecurities", "i", 13), x("ValuationAndTranslationAdjustments", "i", 13),
    x("SubscriptionRightsToShares", "i", 2), x("NonControllingInterests", "i", 8), x("NetAssets", "i", 163),
    x("LiabilitiesAndNetAssets", "i", 338),
]
GENERAL_Q1 = [
    x("CashAndDeposits", "i", 90), x("AccountsReceivableTrade", "i", 33), x("Inventories", "i", 41),
    x("Assets", "i", 300), x("ShortTermLoansPayable", "i", 22), x("Liabilities", "i", 150),
    x("ShareholdersEquity", "i", 150), x("NetAssets", "i", 150), x("LiabilitiesAndNetAssets", "i", 300),
]
IFRS_FY = [
    ifrs("CashAndCashEquivalentsIFRS", 50), ifrs("TradeAndOtherReceivablesCAIFRS", 30), ifrs("InventoriesCAIFRS", 20),
    ifrs("OtherCurrentAssetsCAIFRS", 5), ifrs("CurrentAssetsIFRS", 105), ifrs("PropertyPlantAndEquipmentIFRS", 60),
    ifrs("GoodwillIFRS", 15), ifrs("OtherFinancialAssetsNCAIFRS", 12), ifrs("NonCurrentAssetsIFRS", 87),
    ifrs("AssetsIFRS", 192), ifrs("TradeAndOtherPayablesCLIFRS", 25), ifrs("BondsAndBorrowingsCLIFRS", 10),
    ifrs("BorrowingsCLIFRS", 10), ifrs("LeaseLiabilitiesCLIFRS", 3), ifrs("OtherCurrentLiabilitiesCLIFRS", 7),
    ifrs("TotalCurrentLiabilitiesIFRS", 45), ifrs("BondsAndBorrowingsNCLIFRS", 40), ifrs("LeaseLiabilitiesNCLIFRS", 8),
    ifrs("OtherNonCurrentLiabilitiesNCLIFRS", 4), ifrs("NonCurrentLabilitiesIFRS", 52), ifrs("LiabilitiesIFRS", 97),
    ifrs("EquityAttributableToOwnersOfParentIFRS", 90), ifrs("NonControllingInterestsIFRS", 5), ifrs("EquityIFRS", 95),
    ifrs("LiabilitiesAndEquityIFRS", 192),
]
BANK_FY = [
    x("CashAndDueFromBanksAssetsBNK", "i", 100), x("LoansAndBillsDiscountedAssetsBNK", "i", 600),
    x("SecuritiesAssetsBNK", "i", 250), x("OtherAssetsAssetsBNK", "i", 50), x("Assets", "i", 1000),
    x("DepositsLiabilitiesBNK", "i", 800), x("OtherLiabilitiesLiabilitiesBNK", "i", 140), x("Liabilities", "i", 940),
    x("ShareholdersEquity", "i", 50), x("ValuationAndTranslationAdjustments", "i", 6),
    x("NonControllingInterests", "i", 4), x("NetAssets", "i", 60), x("LiabilitiesAndNetAssets", "i", 1000),
]
INSURER_FY = [
    x("CashAndDepositsAssetsINS", "i", 30), x("PayablesUnderRepurchaseAgreementsLiabilitiesBNK", "i", 20), x("Assets", "i", 500), x("Liabilities", "i", 450), x("ShareholdersEquity", "i", 40),
    x("ValuationAndTranslationAdjustments", "i", 7), x("NonControllingInterests", "i", 3), x("NetAssets", "i", 50),
    x("LiabilitiesAndNetAssets", "i", 500),
]
IFRS_PLAIN_FY = [
    ifrs("CashAndCashEquivalentsIFRS", 40), ifrs("AssetsIFRS", 300), ifrs("LiabilitiesIFRS", 200),
    ifrs("EquityAttributableToOwnersOfParentIFRS", 90), ifrs("EquityIFRS", 100), ifrs("LiabilitiesAndEquityIFRS", 300),
]
PDF_XBRL = [
    x("CashAndDeposits", "i", 101), x("NotesAndAccountsReceivableTrade", "i", 52), x("OtherCA", "i", 7),
    x("CurrentAssets", "i", 160), x("PropertyPlantAndEquipment", "i", 43), x("NoncurrentAssets", "i", 43),
    x("Assets", "i", 203), x("AccountsPayableTrade", "i", 31), x("ShortTermLoansPayable", "i", 19),
    x("CurrentLiabilities", "i", 50), x("Liabilities", "i", 50), x("ShareholdersEquity", "i", 153),
    x("NetAssets", "i", 153), x("LiabilitiesAndNetAssets", "i", 203),
]
PDF_ROWS = [
    ("現金及び預金", 101), ("受取手形及び売掛金", 52), ("その他", 7), ("流動資産合計", 160), ("有形固定資産合計", 43),
    ("固定資産合計", 43), ("資産合計", 203), ("買掛金", 31), ("短期借入金", 19), ("流動負債合計", 50), ("負債合計", 50),
    ("株主資本合計", 153), ("純資産合計", 153), ("負債純資産合計", 203),
]
PDF_ONLY = [
    ("現金及び預金", 111), ("受取手形及び売掛金", 62), ("前払費用", 3), ("その他", 8), ("流動資産合計", 184),
    ("有形固定資産合計", 46), ("固定資産合計", 46), ("資産合計", 230), ("買掛金", 35), ("短期借入金", 21),
    ("流動負債合計", 56), ("負債合計", 56), ("株主資本合計", 174), ("純資産合計", 174), ("負債純資産合計", 230),
]


def _pdf(rows: list[tuple[str, float]]) -> list[tuple]:
    return [p("bs", name, value) for name, value in rows]


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    s = Seeder()
    s.stock(GENERAL, "一般")
    s.filing(9001, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=GENERAL)
    s.facts(9001, "2025-03-31", GENERAL_FY)
    s.filing(9002, "tdnet", "Q1", "2025-06-30", "2025-08-08 15:00:00", code=GENERAL)
    s.facts(9002, "2025-06-30", GENERAL_Q1)
    s.stock(IFRS, "IFRS")
    s.filing(9011, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=IFRS, standard="IFRS")
    s.facts(9011, "2025-03-31", IFRS_FY)
    s.stock(BANK, "銀行")
    s.filing(9021, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=BANK)
    s.facts(9021, "2025-03-31", BANK_FY)
    s.stock(INSURER, "保険")
    s.filing(9031, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=INSURER)
    s.facts(9031, "2025-03-31", INSURER_FY)
    s.stock(IFRS_PLAIN, "流動区分の無い IFRS")
    s.filing(9041, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=IFRS_PLAIN, standard="IFRS")
    s.facts(9041, "2025-03-31", IFRS_PLAIN_FY)
    s.stock(PDF, "PDF が主の期")
    s.filing(9051, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=PDF)
    s.facts(9051, "2025-03-31", PDF_XBRL)
    s.filing(9052, "tdnet_pdf", "FY", "2025-03-31", "2025-05-10 15:00:00", code=PDF)
    s.facts(9052, "2025-03-31", _pdf(PDF_ROWS))
    s.filing(9053, "tdnet_pdf", "Q1", "2025-06-30", "2025-08-08 15:00:00", code=PDF)
    s.facts(9053, "2025-06-30", _pdf(PDF_ONLY))
    s.stock(USGAAP, "米国基準")
    s.filing(9061, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=USGAAP, standard="USGAAP")
    s.facts(9061, "2025-03-31", [own("TotalAssetsUSGAAP", 500), own("TotalLiabilitiesAndEquityUSGAAP", 500)])
    s.stock(NO_AOCI_TOTAL, "評価・換算差額等の合計が無い")
    s.filing(9071, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=NO_AOCI_TOTAL)
    s.facts(9071, "2025-03-31", [
        x("CashAndDeposits", "i", 10), x("CurrentAssets", "i", 10), x("Assets", "i", 10), x("Liabilities", "i", 3),
        x("ShareholdersEquity", "i", 5), x("ValuationDifferenceOnAvailableForSaleSecurities", "i", 1),
        x("NonControllingInterests", "i", 1), x("NetAssets", "i", 7), x("LiabilitiesAndNetAssets", "i", 10),
    ])
    s.stock(SWITCHED, "日本基準から IFRS へ")
    s.filing(9081, "edinet", "FY", "2024-03-31", "2024-06-20 15:00:00", code=SWITCHED)
    s.facts(9081, "2024-03-31", GENERAL_FY)
    s.filing(9082, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=SWITCHED, standard="IFRS")
    s.facts(9082, "2025-03-31", IFRS_FY)
    s.stock(IFRS_FILER_JP_ELEMENTS, "IFRS の会社の日本基準の表")
    s.filing(9091, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=IFRS_FILER_JP_ELEMENTS, standard="IFRS")
    s.facts(9091, "2025-03-31", GENERAL_FY)
    s.stock(OWN_ELEMENT, "期によって独自の要素")
    s.filing(9101, "edinet", "FY", "2024-03-31", "2024-06-20 15:00:00", code=OWN_ELEMENT)
    s.facts(9101, "2024-03-31", [x("NotesAndAccountsReceivableTrade", "i", 40), x("OtherCA", "i", 10),
                                 x("CurrentAssets", "i", 50), x("Assets", "i", 50)])
    s.filing(9102, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=OWN_ELEMENT)
    s.facts(9102, "2025-03-31", [own("TradeReceivablesOwnCA", 45), x("OtherCA", "i", 12),
                                 x("CurrentAssets", "i", 57), x("Assets", "i", 57)])
    s.stock(ELECTRIC, "電気事業会計規則の様式")
    s.filing(9111, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=ELECTRIC)
    s.facts(9111, "2025-03-31", [
        x("ElectricUtilityPlantAndEquipmentAssetsELE", "i", 500), x("OtherNoncurrentAssetsELE", "i", 40),
        x("ConstructionInProgressELE", "i", 200), x("NuclearFuelNCAELE", "i", 50), x("InvestmentsAndOtherAssets", "i", 210),
        x("NoncurrentAssets", "i", 1000), x("CashAndDeposits", "i", 90), x("OtherCA", "i", 10), x("CurrentAssets", "i", 100),
        x("Assets", "i", 1100), x("BondsPayable", "i", 300), x("OtherNCL", "i", 100), x("NoncurrentLiabilities", "i", 400),
        x("CurrentPortionOfNoncurrentLiabilitiesCLELE", "i", 30), x("ShortTermLoansPayable", "i", 200),
        x("AccruedTaxes", "i", 10), x("OtherCL", "i", 60), x("CurrentLiabilities", "i", 300), x("Liabilities", "i", 700),
        x("ShareholdersEquity", "i", 400), x("NetAssets", "i", 400), x("LiabilitiesAndNetAssets", "i", 1100),
    ])
    s.stock(ELECTRIC_TOTAL, "有形及び無形固定資産の合計で載せる電力")
    s.filing(9131, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=ELECTRIC_TOTAL)
    s.facts(9131, "2025-03-31", [
        x("PlantAndEquipmentAndIntangibleAssetsELE", "i", 700), x("OtherNoncurrentAssetsELE", "i", 60),
        x("ConstructionAndRetirementInProgressNCAInProcessELE", "i", 40), x("NuclearFuelNCAELE", "i", 80),
        x("InvestmentsAndOtherAssets", "i", 120), x("NoncurrentAssets", "i", 900), x("CurrentAssets", "i", 100),
        x("Assets", "i", 1000), x("Liabilities", "i", 600), x("ShareholdersEquity", "i", 400), x("NetAssets", "i", 400),
        x("LiabilitiesAndNetAssets", "i", 1000),
    ])
    s.stock(TELECOM, "電気通信事業会計規則の様式")
    s.filing(9121, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=TELECOM)
    s.facts(9121, "2025-03-31", [
        x("PropertyPlantAndEquipmentNCATelecommunications", "i", 300), x("PropertyPlantAndEquipmentNCAIncidentalELC", "i", 20),
        x("PropertyPlantAndEquipmentGrossNCAIncidentalELC", "i", 35), x("IntangibleAssetsNCATelecommunications", "i", 30),
        x("NoncurrentAssets", "i", 350), x("CashAndDeposits", "i", 50), x("CurrentAssets", "i", 50), x("Assets", "i", 400),
        x("Liabilities", "i", 100), x("ShareholdersEquity", "i", 300), x("NetAssets", "i", 300),
        x("LiabilitiesAndNetAssets", "i", 400),
    ])
    s.close()


def table(code: str) -> dict:
    db = SessionLocal()
    try:
        return fst.financial_table(db, code, statement="BS")
    finally:
        db.close()


def values(t: dict) -> dict[str, list[float | None]]:
    return {r["key"]: [None if c is None else c["value"] / M for c in r["cells"]] for r in t["rows"]}


def _sum(got: dict[str, list[float | None]], keys: tuple[str, ...], n: int) -> float:
    return sum(got[k][n] or 0 for k in keys if k in got)


@pytest.mark.parametrize("code,kind", [
    (GENERAL, fs_summary.GENERAL), (IFRS, fs_summary.GENERAL), (BANK, fs_summary.BANK),
    (INSURER, fs_summary.PLAIN), (IFRS_PLAIN, fs_summary.PLAIN), (PDF, fs_summary.GENERAL),
])
def test_rows_add_up_to_the_grand_totals(code: str, kind: str) -> None:
    t = table(code)
    got = values(t)
    assert t["summary"] == kind
    assert [r["key"] for r in t["rows"]] == [
        line.code for line in fs_summary.LAYOUTS["BS"][kind] if line.code in got
    ]
    for n, total in enumerate(got["total_assets"]):
        if got["other_current_assets" if kind == fs_summary.GENERAL else "total_assets"][n] is None:
            continue
        assert _sum(got, ASSET_ROWS[kind], n) == pytest.approx(total)
        assert _sum(got, CLAIM_ROWS[kind], n) == pytest.approx(got["liabilities_and_net_assets"][n])


def test_general_rows_sum_each_item_once() -> None:
    got = values(table(GENERAL))
    assert {k: v[0] for k, v in got.items()} == {
        "cash": 100, "receivables": 55, "inventories": 40, "other_current_assets": 15, "current_assets": 210,
        "ppe": 80, "goodwill": 10, "investment_securities": 20, "other_noncurrent_assets": 15,
        "noncurrent_assets": 125, "deferred_assets": 3, "total_assets": 338,
        "payables": 34, "short_debt": 35, "lease_current": 2, "income_taxes_payable": 3, "current_provisions": 2,
        "other_current_liabilities": 14, "current_liabilities": 90, "long_debt": 70, "lease_noncurrent": 6,
        "retirement_benefits": 9, "other_noncurrent_liabilities": 0,
        "noncurrent_liabilities": 85, "total_liabilities": 175, "equity": 153, "other_net_assets": 10,
        "net_assets": 163, "liabilities_and_net_assets": 338,
    }
    rows = {r["key"]: r for r in table(GENERAL)["rows"]}
    assert rows["receivables"]["cells"][0]["elements"] == [
        "NotesAndAccountsReceivableTrade", "ElectronicallyRecordedMonetaryClaimsOperatingCA",
    ]
    assert rows["inventories"]["elements"] == ["Inventories"]
    assert "ext:ShortTermBorrowingsOwn" not in rows["short_debt"]["elements"]
    assert rows["other_current_assets"]["kind"] == "rest" and "elements" not in rows["other_current_assets"]["cells"][0]


def test_a_period_without_the_section_total_leaves_its_other_row_empty() -> None:
    got = values(table(GENERAL))
    assert [got[k][1] for k in ("cash", "receivables", "inventories", "other_current_assets", "current_assets")] == [
        90, 33, 41, None, None,
    ]
    assert [got[k][1] for k in ("short_debt", "other_current_liabilities", "current_liabilities")] == [22, None, None]
    assert (got["equity"][1], got["other_net_assets"][1]) == (150, 0)


def test_ifrs_rows() -> None:
    t = table(IFRS)
    got = values(t)
    labels = {r["key"]: r["label"] for r in t["rows"]}
    assert labels["cash"] == "現金及び現金同等物" and labels["lease_current"] == "リース負債（流動）"
    assert (got["receivables"][0], got["payables"][0], got["short_debt"][0], got["long_debt"][0]) == (30, 25, 10, 40)
    assert "investment_securities" not in got
    assert got["other_noncurrent_assets"] == [12]
    assert (got["equity"][0], got["other_net_assets"][0]) == (90, 5)


def test_bank_and_plain_layouts() -> None:
    assert {k: v[0] for k, v in values(table(BANK)).items()} == {
        "bank_cash": 100, "loans": 600, "securities": 250, "other_assets": 50, "total_assets": 1000,
        "deposits": 800, "other_liabilities": 140, "total_liabilities": 940, "equity": 56, "other_net_assets": 4,
        "net_assets": 60, "liabilities_and_net_assets": 1000,
    }
    assert {k: v[0] for k, v in values(table(INSURER)).items()} == {
        "total_assets": 500, "total_liabilities": 450, "equity": 47, "other_net_assets": 3, "net_assets": 50,
        "liabilities_and_net_assets": 500,
    }
    assert values(table(IFRS_PLAIN))["equity"] == [90]


def test_pdf_columns_use_the_elements_of_the_pdf_rows() -> None:
    t = table(PDF)
    assert [c["source"] for c in t["periods"]] == ["edinet", "tdnet_pdf"]
    got = values(t)
    assert [got[k][1] for k in ("cash", "receivables", "other_current_assets", "current_assets", "ppe")] == [
        111, 62, 11, 184, 46,
    ]
    assert [got[k][1] for k in ("payables", "short_debt", "equity", "liabilities_and_net_assets")] == [35, 21, 174, 230]
    rows = {r["key"]: r for r in t["rows"]}
    assert rows["receivables"]["cells"][1] == {
        "value": 62 * M, "source": "tdnet_pdf", "elements": ["NotesAndAccountsReceivableTrade"],
    }


def test_without_aoci_total_equity_adds_its_items() -> None:
    got = values(table(NO_AOCI_TOTAL))
    assert (got["equity"], got["other_net_assets"]) == ([6], [1])


def test_us_gaap_stays_empty() -> None:
    t = table(USGAAP)
    assert t["rows"] == []


def test_chart_keeps_the_bs_series() -> None:
    t = table(GENERAL)
    assert set(t["chart"]["series"]) == set(CHART_ITEMS["BS"])
    assert t["chart"]["series"]["total_assets"] == [338 * M, 300 * M]
    assert t["chart"]["series"]["current_assets"] == [210 * M, None]


def test_greedy_pick_skips_overlapping_elements() -> None:
    raw = {"x": ["Whole", {"name": "AB", "parts": ["a", "b"]}, {"name": "A", "parts": ["a"]},
                 {"name": "C", "parts": ["c"]}]}
    got = fs_summary.load_items(raw)["x"]
    assert [e.key for e in got] == ["Whole", "AB", "A", "C"]
    assert got[0].parts >= got[1].parts | got[3].parts


def test_check_tool_reads_the_db_and_writes_the_others(tmp_path, capsys) -> None:
    from app.db import engine
    from tools.xbrl import bs_summary_check

    others, pdf = tmp_path / "others.tsv", tmp_path / "pdf.tsv"
    path = engine.url.database
    assert bs_summary_check.main(["--db", path, "--others", str(others), "--pdf", str(pdf), GENERAL, BANK]) == 0
    lines = [line.split("\t") for line in others.read_text(encoding="utf-8").splitlines()]
    assert tuple(lines[0]) == bs_summary_check.OTHER_COLUMNS
    got = {(r[0], r[1], r[4], r[7]): (float(r[8]) / M, r[10], r[11]) for r in lines[1:]}
    assert got[(GENERAL, "auto", "2025-03-31", "other_current_assets")] == (15, str(round(15 / 210, 4)), "0")
    assert got[(BANK, "auto", "2025-03-31", "other_assets")] == (50, "0.05", "0")
    assert (GENERAL, "auto", "2025-06-30", "other_current_assets") not in got
    out = capsys.readouterr().out
    assert "stat\tkind_auto_general\t1" in out and "stat\tkind_auto_bank\t1" in out
    assert pdf.read_text(encoding="utf-8").splitlines() == ["\t".join(bs_summary_check.PDF_COLUMNS)]


def test_each_accounting_standard_gets_its_own_summary() -> None:
    t = table(SWITCHED)
    assert (t["summary"], t["accounting_standards"], values(t)["total_assets"]) == ("general", ["IFRS"], [192])
    (old,) = t["earlier"]
    assert (old["summary"], old["accounting_standards"]) == ("general", ["JPGAAP"])
    assert {r["key"]: r["label"] for r in old["rows"]}["cash"] == "現金及び預金"
    assert values(old)["receivables"] == [55]


def test_items_without_a_value_in_any_period_are_not_rows() -> None:
    t = table(GENERAL)
    keys = [r["key"] for r in t["rows"]]
    for gone in ("contract_liabilities", "deferred_tax_liabilities", "asset_retirement_obligations"):
        assert gone not in keys
    for kept in ("goodwill", "other_current_liabilities", "other_noncurrent_liabilities", "current_liabilities"):
        assert kept in keys
    assert values(t)["goodwill"] == [10, None]
    assert "special_reserves" not in keys and "deferred_assets" in keys


def test_new_liability_items_take_their_own_section_only() -> None:
    items = fs_summary.items("BS")
    current = {e.key for code in ("income_taxes_payable", "contract_liabilities", "current_provisions") for e in items[code]}
    noncurrent = {e.key for code in ("retirement_benefits", "deferred_tax_liabilities", "asset_retirement_obligations")
                  for e in items[code]}
    assert not current & noncurrent
    assert not {k for k in current if k.endswith("NCL")} and not {k for k in noncurrent if k.endswith("CL") and not k.endswith("NCL")}
    assert {"ProvisionForDirectorsRetirementBenefits", "ProvisionForWarrantiesForCompletedConstruction",
            "ProvisionForRepairs", "ProvisionsNCLIFRS", "ProvisionForLossOnGuaranteesCL",
            "ProvisionForLossOnLitigationCL"}.isdisjoint(current)


def test_labels_follow_the_elements_not_the_filing_standard() -> None:
    labels = {r["key"]: r["label"] for r in table(IFRS_FILER_JP_ELEMENTS)["rows"]}
    assert (labels["cash"], labels["income_taxes_payable"]) == ("現金及び預金", "未払法人税等")
    ifrs_labels = {r["key"]: r["label"] for r in table(IFRS)["rows"]}
    assert ifrs_labels["cash"] == "現金及び現金同等物"


def test_listed_own_elements_count_as_their_standard_element(monkeypatch) -> None:
    before = values(table(OWN_ELEMENT))
    assert (before["receivables"], before["other_current_assets"]) == ([40, None], [10, 57])
    general = values(table(GENERAL))["receivables"]
    alias = {OWN_ELEMENT: {True: {"ext:TradeReceivablesOwnCA": "NotesAndAccountsReceivableTrade"}}}
    monkeypatch.setattr(fst, "_summary_aliases", lambda statement: alias)
    after = values(table(OWN_ELEMENT))
    assert (after["receivables"], after["other_current_assets"], after["current_assets"]) == ([40, 45], [10, 12], [50, 57])
    assert values(table(GENERAL))["receivables"] == general


def test_electric_utility_and_telecom_formats_fill_ppe_and_short_debt() -> None:
    got = {k: v[0] for k, v in values(table(ELECTRIC)).items()}
    assert (got["ppe"], got["other_noncurrent_assets"], got["noncurrent_assets"]) == (740, 260, 1000)
    assert (got["short_debt"], got["other_current_liabilities"], got["current_liabilities"]) == (230, 70, 300)
    whole = {k: v[0] for k, v in values(table(ELECTRIC_TOTAL)).items()}
    assert (whole["ppe"], whole["other_noncurrent_assets"]) == (700, 200)
    tel = {k: v[0] for k, v in values(table(TELECOM)).items()}
    assert (tel["ppe"], tel["other_noncurrent_assets"]) == (320, 30)


def test_ifrs_investment_securities_only_from_the_same_named_element() -> None:
    from app.xbrl.bs_summary import items
    keys = [e.key for e in items()["investment_securities"]]
    assert "InvestmentSecuritiesNCAIFRS" in keys
    assert not {"OtherFinancialAssetsNCAIFRS", "InvestmentsAccountedForUsingEquityMethodIFRS", "OtherInvestmentsIFRS"} & set(keys)
    assert values(table(IFRS))["other_noncurrent_assets"] == [12]
