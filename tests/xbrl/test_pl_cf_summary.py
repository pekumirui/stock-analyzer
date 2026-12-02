from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.xbrl import three_statements as fst
from tests.xbrl.test_three_statements import M, Seeder, p, x

GENERAL = "66601"
IFRS = "66602"
BANK = "66603"
PDF = "66604"
OWN = "66605"
OWN_NS = "jpcrp030000-asr_E99999-000"


def ifrs(local: str, kind: str, value: float, unit: str = "JPY") -> tuple:
    return ("jpigp_cor", local, kind, value * M, unit)


def own(local: str, kind: str, value: float) -> tuple:
    return x(local, kind, value, OWN_NS)


BS = [x("Assets", "i", 5000), x("Liabilities", "i", 3000), x("NetAssets", "i", 2000)]


def jp_pl(sales: float, op: float | None, ordinary: float, pbt: float, taxes: tuple, profit: float, owners: float) -> list:
    return [
        x("NetSales", "d", sales), x("CostOfSales", "d", sales * 0.6), x("GrossProfit", "d", sales * 0.4),
        x("SellingGeneralAndAdministrativeExpenses", "d", sales * 0.4 - (op or 0)),
        *([x("OperatingIncome", "d", op)] if op is not None else []),
        x("InterestExpensesNOE", "d", 3), x("OrdinaryIncome", "d", ordinary), x("ImpairmentLossEL", "d", 5),
        x("IncomeBeforeIncomeTaxes", "d", pbt), *taxes, x("ProfitLoss", "d", profit),
        x("ProfitLossAttributableToNonControllingInterests", "d", profit - owners),
        x("ProfitLossAttributableToOwnersOfParent", "d", owners),
    ]


def jp_cf(dep: float, op: float, capex: float, inv: float, div: float, fin: float, cash: float) -> list:
    return [
        x("DepreciationAndAmortizationOpeCF", "d", dep), x("NetCashProvidedByUsedInOperatingActivities", "d", op),
        x("PurchaseOfPropertyPlantAndEquipmentInvCF", "d", capex), x("PurchaseOfIntangibleAssetsInvCF", "d", -7),
        x("NetCashProvidedByUsedInInvestmentActivities", "d", inv), x("CashDividendsPaidFinCF", "d", div),
        x("DividendsPaidToNonControllingInterestsFinCF", "d", -2), x("PurchaseOfTreasuryStockFinCF", "d", -10),
        x("NetCashProvidedByUsedInFinancingActivities", "d", fin),
        x("NetIncreaseDecreaseInCashAndCashEquivalents", "d", op + inv + fin), x("CashAndCashEquivalents", "i", cash),
    ]


GENERAL_FY = BS + jp_pl(1000, 100, 110, 100, (x("IncomeTaxesCurrent", "d", 35), x("IncomeTaxesDeferred", "d", -5)),
                        70, 60) + jp_cf(40, 150, -50, -80, -20, -40, 300)
GENERAL_Q1 = BS + jp_pl(300, 30, 33, 33, (x("IncomeTaxes", "d", 10),), 23, 20)
GENERAL_Q2 = BS + jp_pl(650, None, 70, 68, (x("IncomeTaxes", "d", 20),), 48, 41) + jp_cf(20, 70, -25, -30, -10, -20, 290)
IFRS_FY = [
    ifrs("AssetsIFRS", "i", 900),
    ifrs("RevenueIFRS", "d", 800), ifrs("CostOfSalesIFRS", "d", 500), ifrs("GrossProfitIFRS", "d", 300),
    ifrs("SellingGeneralAndAdministrativeExpensesIFRS", "d", 200), ifrs("OperatingProfitLossIFRS", "d", 100),
    ifrs("FinanceIncomeIFRS", "d", 8), ifrs("FinanceCostsIFRS", "d", 3), ifrs("ProfitLossBeforeTaxIFRS", "d", 105),
    ifrs("IncomeTaxExpenseIFRS", "d", 30), ifrs("ProfitLossIFRS", "d", 75),
    ifrs("ProfitLossAttributableToOwnersOfParentIFRS", "d", 72), ifrs("ProfitLossAttributableToNonControllingInterestsIFRS", "d", 3),
    ("jpigp_cor", "BasicEarningsLossPerShareIFRS", "d", 123.45, "JPYPerShares"),
    ifrs("DepreciationAndAmortizationOpeCFIFRS", "d", 60), ifrs("NetCashProvidedByUsedInOperatingActivitiesIFRS", "d", 140),
    ifrs("PurchaseOfPropertyPlantAndEquipmentInvCFIFRS", "d", -45), ifrs("NetCashProvidedByUsedInInvestingActivitiesIFRS", "d", -70),
    ifrs("DividendsPaidToOwnersOfParentFinCFIFRS", "d", -25), ifrs("DividendsPaidToNonControllingInterestsFinCFIFRS", "d", -4),
    ifrs("NetCashProvidedByUsedInFinancingActivitiesIFRS", "d", -50), ifrs("CashAndCashEquivalentsIFRS", "i", 210),
]
BANK_FY = BS + [
    x("InterestOnLoansAndDiscountsOIBNK", "d", 400), x("OrdinaryIncomeBNK", "d", 900), x("OrdinaryExpensesBNK", "d", 700),
    x("OrdinaryIncome", "d", 200), x("ExtraordinaryLoss", "d", 10), x("IncomeBeforeIncomeTaxes", "d", 190),
    x("IncomeTaxes", "d", 60), x("ProfitLoss", "d", 130), x("ProfitLossAttributableToOwnersOfParent", "d", 125),
]
PDF_XBRL = BS + jp_pl(1000, 100, 110, 100, (x("IncomeTaxes", "d", 30),), 70, 60)
PDF_FY_ROWS = [
    ("売上高", 1000), ("売上原価", 600), ("売上総利益", 400), ("販売費及び一般管理費", 300), ("営業利益", 100),
    ("支払利息", 3), ("経常利益", 110), ("減損損失", 5), ("税金等調整前当期純利益", 100), ("法人税等合計", 30),
    ("当期純利益", 70), ("非支配株主に帰属する当期純利益", 10), ("親会社株主に帰属する当期純利益", 60),
]
PDF_Q1_ROWS = [
    ("売上高", 280), ("売上原価", 170), ("売上総利益", 110), ("販売費及び一般管理費", 80), ("営業利益", 30),
    ("支払利息", 1), ("経常利益", 29), ("減損損失", 2), ("税金等調整前当期純利益", 27), ("法人税等合計", 8),
    ("当期純利益", 19), ("非支配株主に帰属する当期純利益", 1), ("親会社株主に帰属する当期純利益", 18),
]
OWN_FY = [ifrs("AssetsIFRS", "i", 900), own("TotalNetRevenuesIFRS", "d", 500), ifrs("CostOfSalesIFRS", "d", 300),
          ifrs("OperatingProfitLossIFRS", "d", 60), ifrs("ProfitLossBeforeTaxIFRS", "d", 65), ifrs("ProfitLossIFRS", "d", 45)]


@pytest.fixture(scope="module", autouse=True)
def _seeded(_fresh_db_per_file):
    s = Seeder()
    s.stock(GENERAL, "日本基準")
    s.filing(9201, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=GENERAL)
    s.facts(9201, "2025-03-31", GENERAL_FY)
    s.filing(9202, "tdnet", "Q1", "2025-06-30", "2025-08-08 15:00:00", code=GENERAL)
    s.facts(9202, "2025-06-30", GENERAL_Q1, start="2025-04-01")
    s.filing(9203, "tdnet", "Q2", "2025-09-30", "2025-11-08 15:00:00", code=GENERAL)
    s.facts(9203, "2025-09-30", GENERAL_Q2, start="2025-04-01")
    s.stock(IFRS, "IFRS")
    s.filing(9211, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=IFRS, standard="IFRS")
    s.facts(9211, "2025-03-31", IFRS_FY)
    s.stock(BANK, "銀行")
    s.filing(9221, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=BANK)
    s.facts(9221, "2025-03-31", BANK_FY)
    s.stock(PDF, "PDF が主の期")
    s.filing(9231, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=PDF)
    s.facts(9231, "2025-03-31", PDF_XBRL)
    s.filing(9232, "tdnet_pdf", "FY", "2025-03-31", "2025-05-10 15:00:00", code=PDF)
    s.facts(9232, "2025-03-31", [p("pl", name, value) for name, value in PDF_FY_ROWS])
    s.filing(9233, "tdnet_pdf", "Q1", "2025-06-30", "2025-08-08 15:00:00", code=PDF)
    s.facts(9233, "2025-06-30", [p("pl", name, value) for name, value in PDF_Q1_ROWS])
    s.stock(OWN, "売上が独自の要素")
    s.filing(9241, "edinet", "FY", "2025-03-31", "2025-06-20 15:00:00", code=OWN, standard="IFRS")
    s.facts(9241, "2025-03-31", OWN_FY)
    s.db.execute(text(
        "INSERT INTO statements (disclosure_no, code, disclosed_date, period_end, raw_json) VALUES (:n, :c, :d, :e, :r)"
    ), {"n": "J1", "c": GENERAL, "d": "2025-05-10", "e": "2025-03-31", "r": json.dumps({
        "DocType": "FYFinancialStatements_Consolidated_JP", "Sales": str(1000 * M), "OP": str(100 * M),
        "OdP": str(110 * M), "NP": str(58 * M), "CFO": str(150 * M)})})
    s.close()


def table(code: str, statement: str) -> dict:
    db = SessionLocal()
    try:
        return fst.financial_table(db, code, statement=statement)
    finally:
        db.close()


def values(t: dict) -> dict[str, list[float | None]]:
    return {r["key"]: [None if c is None else c["value"] / (1 if r["unit"] == "per_share" else M) for c in r["cells"]]
            for r in t["rows"]}


def quarters(t: dict) -> dict[str, list[float | None]]:
    return {r["key"]: [None if c is None or c.get("quarter") is None else c["quarter"] / M for c in r["cells"]]
            for r in t["rows"]}


def test_japanese_gaap_pl_keeps_the_stages_and_their_differences() -> None:
    t = table(GENERAL, "PL")
    assert t["summary"] == "general"
    got = values(t)
    assert list(got) == [
        "net_sales", "cost_of_sales", "gross_profit", "sga", "operating_income", "non_operating", "ordinary_income",
        "extraordinary", "profit_before_tax", "income_taxes", "profit", "non_controlling_profit", "net_income",
    ]
    assert {k: v[0] for k, v in got.items()} == {
        "net_sales": 1000, "cost_of_sales": 600, "gross_profit": 400, "sga": 300, "operating_income": 100,
        "non_operating": 10, "ordinary_income": 110, "extraordinary": -10, "profit_before_tax": 100, "income_taxes": 30,
        "profit": 70, "non_controlling_profit": 10, "net_income": 60,
    }
    rows = {r["key"]: r for r in t["rows"]}
    assert rows["income_taxes"]["cells"][0]["elements"] == ["IncomeTaxesCurrent", "IncomeTaxesDeferred"]
    assert rows["income_taxes"]["cells"][1]["elements"] == ["IncomeTaxes"]
    assert (rows["net_sales"]["label"], rows["profit_before_tax"]["label"]) == ("売上高", "税引前当期純利益")
    assert [rows[k]["role"] for k in ("gross_profit", "operating_income", "net_income")] == ["subtotal", "subtotal", "total"]
    assert rows["non_operating"]["kind"] == "rest" and rows["non_operating"]["elements"] == []


def test_a_period_without_the_upper_stage_leaves_the_difference_empty() -> None:
    got = values(table(GENERAL, "PL"))
    assert (got["operating_income"][2], got["ordinary_income"][2]) == (None, 70)
    assert (got["non_operating"][2], got["extraordinary"][2]) == (None, -2)


def test_pl_cells_carry_the_three_month_value() -> None:
    t = table(GENERAL, "PL")
    assert [p["period_type"] for p in t["periods"]] == ["FY", "Q1", "Q2"]
    q = quarters(t)
    assert q["net_sales"] == [None, 300, 350]
    assert q["ordinary_income"] == [None, 33, 37]
    assert q["non_operating"] == [None, 3, None]
    assert q["net_income"] == [None, 20, 21]


def test_ifrs_pl_has_finance_and_other_instead_of_ordinary_income() -> None:
    t = table(IFRS, "PL")
    assert t["summary"] == "ifrs"
    got = values(t)
    assert list(got) == [
        "net_sales", "cost_of_sales", "gross_profit", "sga", "operating_income", "finance_and_other", "profit_before_tax",
        "income_taxes", "profit", "non_controlling_profit", "net_income", "eps",
    ]
    assert (got["finance_and_other"], got["non_controlling_profit"], got["eps"]) == ([5], [3], [123.45])
    rows = {r["key"]: r for r in t["rows"]}
    assert [rows[k]["label"] for k in ("net_sales", "profit_before_tax", "net_income")] == [
        "売上収益", "税引前利益", "親会社の所有者に帰属する当期利益",
    ]
    assert rows["eps"]["unit"] == "per_share" and "quarter" not in rows["eps"]["cells"][0]


def test_bank_pl_starts_from_ordinary_revenue_and_shows_no_empty_stage() -> None:
    t = table(BANK, "PL")
    assert t["summary"] == "financial"
    got = values(t)
    assert {k: v[0] for k, v in got.items()} == {
        "net_sales": 900, "ordinary_income": 200, "extraordinary": -10, "profit_before_tax": 190, "income_taxes": 60,
        "profit": 130, "non_controlling_profit": 5, "net_income": 125,
    }
    assert {r["key"]: r["label"] for r in t["rows"]}["net_sales"] == "経常収益"


def test_pdf_periods_use_the_elements_of_the_pdf_rows() -> None:
    t = table(PDF, "PL")
    assert [c["source"] for c in t["periods"]] == ["edinet", "tdnet_pdf"]
    got = values(t)
    assert [got[k][1] for k in ("net_sales", "operating_income", "non_operating", "ordinary_income", "extraordinary",
                                "income_taxes", "net_income")] == [280, 30, -1, 29, -2, 8, 18]
    assert {r["key"]: r for r in t["rows"]}["net_sales"]["cells"][1] == {
        "value": 280 * M, "source": "tdnet_pdf", "elements": ["NetSales"], "quarter": 280 * M,
    }


def test_own_elements_count_only_when_listed(monkeypatch) -> None:
    assert "net_sales" not in values(table(OWN, "PL"))
    alias = {OWN: {True: {"ext:TotalNetRevenuesIFRS": "RevenueIFRS"}}}
    monkeypatch.setattr(fst, "_summary_aliases", lambda statement: alias if statement == "PL" else {})
    assert values(table(OWN, "PL"))["net_sales"] == [500]


def test_cf_keeps_the_section_totals_and_the_listed_items_only() -> None:
    t = table(GENERAL, "CF")
    got = values(t)
    assert {k: v[0] for k, v in got.items()} == {
        "depreciation": 40, "operating_cf": 150, "capex": -50, "investing_cf": -80, "dividends_paid": -20,
        "treasury_purchase": -10, "financing_cf": -40, "cash_end": 300,
    }
    rows = {r["key"]: r for r in t["rows"]}
    assert [h["name"] for h in rows["capex"]["heads"]] == ["投資活動"] and rows["cash_end"]["role"] == "grand"
    assert all("quarter" not in c for r in t["rows"] for c in r["cells"] if c)
    ifrs_rows = values(table(IFRS, "CF"))
    assert (ifrs_rows["dividends_paid"], ifrs_rows["cash_end"]) == ([-25], [210])
    assert "treasury_purchase" not in ifrs_rows


def test_check_tool_lists_the_empty_rows_and_the_elements(tmp_path, capsys) -> None:
    from app.db import engine
    from tools.xbrl import pl_cf_summary_check as tool

    gaps, elements, jq = tmp_path / "gaps.tsv", tmp_path / "elements.tsv", tmp_path / "jq.tsv"
    args = ["--db", engine.url.database, "--gaps", str(gaps), "--elements", str(elements), "--jquants", str(jq)]
    assert tool.main([*args, GENERAL, BANK]) == 0
    out = capsys.readouterr().out
    assert "empty\tPL\tfinancial\toperating_income\tauto\tperiods=1\tcodes=1" in out
    assert "stat\tjq_PL_checked\t4" in out and "stat\tjq_PL_off\t1" in out
    rows = [line.split("\t") for line in gaps.read_text(encoding="utf-8").splitlines()]
    bank = next(r for r in rows if r[0] == BANK and r[8] == "operating_income")
    assert "OrdinaryExpensesBNK=OrdinaryExpensesBNK" in bank[9]
    listed = {r[1]: r for r in (line.split("\t") for line in elements.read_text(encoding="utf-8").splitlines())}
    assert (listed["NetSales"][6], listed["ImpairmentLossEL"][6]) == ("net_sales", "")
    assert [line.split("\t")[5] for line in jq.read_text(encoding="utf-8").splitlines()[1:]] == ["net_income"]


def _cash_column(order: list[tuple[str, float]]):
    from types import SimpleNamespace

    return SimpleNamespace(values=dict(order), sources={}, order=[k for k, _ in order], source="edinet")


@pytest.mark.parametrize(("order", "shown"), [
    ([("CashAndCashEquivalentsIFRS", 839608), ("CashAndCashEquivalentsIfDifferentFromBSBalanceIFRS", 959299)], 959299),
    ([("CashAndCashEquivalentsIfDifferentFromBSBalanceIFRS", 144613),
      ("ext:DecreaseInCashAndCashEquivalentsResultingFromTransferToAssetsHeldForSale", -1135),
      ("CashAndCashEquivalentsIFRS", 143478)], 143478),
])
def test_cf_cash_end_is_the_last_cash_row_printed_in_the_statement(order, shown) -> None:
    from app.xbrl import fs_summary

    assert fs_summary.pick(_cash_column(order), "CF", "cash_end").value == shown
