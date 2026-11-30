from __future__ import annotations

from datetime import date

from app.xbrl import three_statements as fst
from app.xbrl.bs_summary import LAYOUTS, GENERAL, column_values
from tools.xbrl import bs_summary_pdf_items as tool

M = 1e6
END = date(2025, 3, 31)


def _filing(source: str, rows: list[tuple[str, str, float]], fid: int = 1, end: date = END) -> fst.Filing:
    facts = [fst.Fact(i, key, local, local, True, "JPY", value * M) for i, (key, local, value) in enumerate(rows)]
    return fst.Filing(fid, f"D{fid}", source, "FY", end, "2025-05-10", "JPGAAP", by_statement={"BS": facts})


def _column(source: str, values: dict[str, float], rows: list[tuple[str, str, float]]) -> fst.Column:
    return fst.Column(_filing(source, rows), {k: v * M for k, v in values.items()}, list(values), {})


def _classify(item: str, full: fst.Column, hidden: fst.Column) -> list[dict]:
    lines = LAYOUTS[GENERAL]
    xv, pv = column_values(full, lines), column_values(hidden, lines)
    return tool.classify(item, full, hidden, xv.get(item), pv.get(item))


def test_pdf_row_on_another_key_and_xbrl_own_element() -> None:
    full = _column("edinet", {"NotesAndAccountsReceivableTradeAndContractAssets": 100},
                   [("NotesAndAccountsReceivableTradeAndContractAssets", "受取手形、売掛金及び契約資産", 100)])
    hidden = _column("tdnet_pdf", {"ext:TradeReceivablesOwn": 100}, [("x", "受取手形、売掛金及び契約資産", 100)])
    (got,) = _classify("receivables", full, hidden)
    assert (got["class"], got["pdf_key"], got["truth_key"]) == (
        tool.PDF_OTHER_KEY, "ext:TradeReceivablesOwn", "NotesAndAccountsReceivableTradeAndContractAssets",
    )
    assert got["pdf_label"] == got["truth_label"] == "受取手形、売掛金及び契約資産"
    own = _column("edinet", {"ext:TradeReceivablesOwn": 100}, [])
    pdf = _column("tdnet_pdf", {"NotesAndAccountsReceivableTrade": 100}, [("x", "受取手形及び売掛金", 100)])
    (back,) = _classify("receivables", own, pdf)
    assert (back["class"], back["truth_key"]) == (tool.XBRL_EXT, "ext:TradeReceivablesOwn")


def test_missing_row_sum_row_and_equal_items() -> None:
    parts = {"MerchandiseAndFinishedGoods": 30, "WorkInProcess": 20}
    full = _column("edinet", {**parts, "InvestmentSecurities": 7}, [])
    hidden = _column("tdnet_pdf", {"pdf:棚卸資産": 50}, [("pdf:棚卸資産", "棚卸資産", 50)])
    (summed,) = _classify("inventories", full, hidden)
    assert (summed["class"], summed["pdf_key"], summed["truth_key"]) == (tool.PDF_SUM_ROW, "pdf:棚卸資産", "Inventories")
    (missing,) = _classify("investment_securities", full, hidden)
    assert (missing["class"], missing["truth_key"]) == (tool.PDF_NO_ROW, "InvestmentSecurities")
    same = _column("tdnet_pdf", {"InvestmentSecurities": 7}, [])
    assert _classify("investment_securities", full, same) == []
    assert _classify("goodwill", full, hidden) == []


def test_sum_row_needs_an_unmatched_pdf_row() -> None:
    full = _column("edinet", {"ProvisionForBonuses": 12, "ProvisionForProductWarranties": 7}, [])
    hidden = _column("tdnet_pdf", {"NetDefinedBenefitLiability": 19}, [("x", "退職給付に係る負債", 19)])
    assert [r["class"] for r in _classify("current_provisions", full, hidden)] == [tool.PDF_NO_ROW, tool.PDF_NO_ROW]


def _match(doc: int, local: str, key: str | None, value: float) -> fst.PdfMatch:
    filing = _filing("tdnet_pdf", [], fid=doc, end=date(2025, 6, 30))
    fact = fst.Fact(doc, local, local, local, True, "JPY", value * M)
    return fst.PdfMatch(filing, True, "BS", fact, None if key is None else fst.Mapped(key, 1))


def test_fixes_only_for_named_or_summed_rows_seen_again_in_pdf_only_periods() -> None:
    found = [
        {"item": "receivables", "class": tool.PDF_OTHER_KEY, "period_end": "2024-03-31", "pdf_label": "売掛金#2",
         "pdf_key": "ext:Own", "truth_key": "AccountsReceivableTrade", "truth_label": "売掛金"},
        {"item": "payables", "class": tool.PDF_OTHER_KEY, "period_end": "2024-03-31", "pdf_label": "その他",
         "pdf_key": "OtherCL", "truth_key": "AccountsPayableTrade", "truth_label": "その他"},
        {"item": "investment_securities", "class": tool.PDF_OTHER_KEY, "period_end": "2024-03-31",
         "pdf_label": "為替換算調整勘定", "pdf_key": "ForeignCurrencyTranslationAdjustment",
         "truth_key": "InvestmentSecurities", "truth_label": "投資有価証券"},
        {"item": "inventories", "class": tool.PDF_SUM_ROW, "period_end": "2024-03-31", "pdf_label": "棚卸資産",
         "pdf_key": "pdf:棚卸資産", "truth_key": "Inventories", "truth_label": ""},
    ]
    matches = [
        _match(11, "売掛金", "ext:Own", 40), _match(12, "売掛金", "AccountsReceivableTrade", 41),
        _match(13, "その他", "OtherCL", 5), _match(14, "為替換算調整勘定", "ForeignCurrencyTranslationAdjustment", 9),
        _match(15, "棚卸資産", None, 60),
    ]
    got = {(r["doc_id"], r["row"], r["key"]) for r in tool.fixes("12345", True, found, matches)}
    assert got == {("D11", "売掛金", "AccountsReceivableTrade"), ("D15", "棚卸資産", "Inventories")}


def _total(full: fst.Column, hidden: fst.Column, code: str) -> list[dict]:
    lines = LAYOUTS[GENERAL]
    xv, pv = column_values(full, lines), column_values(hidden, lines)
    return tool.classify_total(full, hidden, xv.get(code), pv.get(code))


def test_section_totals_printed_differently_or_taken_from_another_row() -> None:
    full = _column("edinet", {"CurrentLiabilities": 120}, [("CurrentLiabilities", "流動負債", 120)])
    printed = _column("tdnet_pdf", {"CurrentLiabilities": 110}, [("x", "流動負債合計", 110)])
    (got,) = _total(full, printed, "current_liabilities")
    assert (got["class"], got["value"]) == (tool.TOTAL_PRINTED_DIFFERS, -10 * M)
    wrong = _column("tdnet_pdf", {"CurrentLiabilities": 90, "pdf:流動負債合計": 120},
                    [("a", "固定負債合計", 90), ("b", "流動負債合計", 120)])
    (other,) = _total(full, wrong, "current_liabilities")
    assert (other["class"], other["pdf_label"], other["pdf_key"]) == (tool.TOTAL_OTHER_ROW, "流動負債合計", "pdf:流動負債合計")
    assert _total(full, _column("tdnet_pdf", {"CurrentLiabilities": 120}, []), "current_liabilities") == []
    (missing,) = _total(full, _column("tdnet_pdf", {}, []), "current_liabilities")
    assert missing["class"] == tool.TOTAL_NO_ROW
