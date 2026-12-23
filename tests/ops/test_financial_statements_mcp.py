from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools as et
import log_mcp as m

M = 1_000_000


def _period(end: str, label: str, source: str, source_label: str) -> dict:
    return {"period_end": end, "label": label, "period_type": "FY", "source": source, "source_label": source_label,
            "doc_id": "D1", "submitted_at": "2025-06-20 15:00", "accounting_standard": "JPGAAP"}


TABLE = {
    "code": "12340", "name": "テスト", "statement": "PL", "consolidated": True, "basis": "連結",
    "accounting_standards": ["IFRS", "JPGAAP"], "cumulative": True, "unit": "JPY",
    "periods": [_period("2025-03-31", "25.03", "edinet", "有報"), _period("2025-06-30", "25.06", "tdnet_pdf", "PDF")],
    "rows": [
        {"key": "NetSales", "label": "売上高", "unit": "money",
         "cells": [{"value": 1234567 * M, "source": "edinet"}, {"value": 120 * M, "source": "tdnet_pdf"}]},
        {"key": "ext:Other", "label": "その他\t収益", "unit": "money",
         "cells": [None, {"value": -4.4 * M, "source": "tdnet"}]},
        {"key": "pdf:前受金", "label": "前受金", "unit": "money",
         "cells": [None, {"value": 4 * M, "source": "tdnet_pdf"}]},
        {"key": "BasicEarningsLossPerShare", "label": "1株当たり当期純利益", "unit": "per_share",
         "cells": [{"value": 1234.5, "source": "edinet"}, None]},
    ],
    "empty": None,
}
EMPTY = {
    "code": "12340", "name": "テスト", "statement": "BS", "consolidated": True, "basis": "連結",
    "accounting_standards": [], "cumulative": False, "unit": "JPY", "periods": [], "rows": [],
    "empty": {"reason": "no_material", "message": "有報・短信 XBRL・短信 PDF の本表が無い。米国基準は PDF を読んでいない",
              "other_basis_available": True},
}


def _getter(payload: dict, seen: list):
    def get_json(path, params, timeout):
        seen.append((path, params, timeout))
        return payload
    return get_json


def test_full_tsv_units_missing_values_and_documents() -> None:
    seen = []
    payload = {**TABLE, "summary": "full", "rows": [
        {"key": "ext:fee", "label": "手数料", "unit": "money", "cells": [{"value": -1234567}, {"value": 0}]},
        {"key": "EPS", "label": "一株利益", "unit": "per_share", "cells": [None, {"value": 1.235}]},
    ]}
    args = {"statement": "PL", "detail": "full", "as_of": "2026-12-10"}
    lines = et.tool_financial_statements(args, _getter(payload, seen), "12340").splitlines()
    assert seen[0][1]["detail"] == "full" and seen[0][1]["as_of"] == "2026-12-10"
    assert "全科目 単位:千円" in lines[0]
    assert lines[2:4] == ["手数料\text:fee\t-1234.567\t0", "一株利益\tEPS\t\t1.235"]
    assert lines[-2] == "主書類ID\t\tD1\tD1"
    with pytest.raises(ValueError, match="detail"):
        et.tool_financial_statements({"detail": "invalid"}, _getter(TABLE, seen), "12340")
    with pytest.raises(ValueError, match="detail=summary"):
        et.tool_financial_statements(args, _getter(TABLE, seen), "12340")


def test_tsv_shape() -> None:
    seen: list = []
    text = et.tool_financial_statements({"statement": "pl", "periods": 3}, _getter(TABLE, seen), "12340")
    assert seen == [("/api/stock/12340/financials", {"statement": "PL", "periods": 3, "consolidated": "true"},
                     et.APP_TIMEOUT)]
    assert text.splitlines() == [
        "12340 テスト PL 連結 単位:百万円（1株当たりは円） 会計基準:IFRS/JPGAAP 期首からの累計",
        "科目\t要素\t25.03\t25.06",
        "売上高\tNetSales\t1,234,567\t120",
        "その他 収益\text:Other\t\t-4",
        "前受金\tpdf:前受金\t\t4",
        "1株当たり当期純利益\tBasicEarningsLossPerShare\t1,234.50\t",
        "出どころ\t\t有報\tPDF",
    ]


def _bs_row(key: str, label: str, *heads: str) -> dict:
    return {"key": key, "label": label, "unit": "money",
            "heads": [{"key": f"h:{h}", "name": h} for h in heads],
            "cells": [{"value": 5 * M, "source": "edinet"}, None]}


def test_tsv_section_lines() -> None:
    payload = {**TABLE, "statement": "BS", "cumulative": False, "rows": [
        _bs_row("CashAndDeposits", "現金及び預金", "資産", "流動資産"),
        _bs_row("CurrentAssets", "流動資産合計", "資産", "流動資産"),
        _bs_row("Assets", "資産合計", "資産"),
        _bs_row("ShortTermLoansPayable", "借入金", "負債", "流動負債"),
        _bs_row("LiabilitiesAndNetAssets", "負債純資産合計"),
    ]}
    text = et.tool_financial_statements({"statement": "BS"}, _getter(payload, []), "12340")
    assert text.splitlines()[1:] == [
        "科目\t要素\t25.03\t25.06",
        "# 資産 > 流動資産",
        "現金及び預金\tCashAndDeposits\t5\t",
        "流動資産合計\tCurrentAssets\t5\t",
        "# 資産",
        "資産合計\tAssets\t5\t",
        "# 負債 > 流動負債",
        "借入金\tShortTermLoansPayable\t5\t",
        "# -",
        "負債純資産合計\tLiabilitiesAndNetAssets\t5\t",
        "出どころ\t\t有報\tPDF",
    ]
    cf = {**payload, "rows": [_bs_row("IncomeBeforeIncomeTaxes", "税引前利益", "営業活動によるキャッシュ・フロー")]}
    lines = et.tool_financial_statements({}, _getter(cf, []), "12340").splitlines()
    assert lines[2] == "# 営業活動によるキャッシュ・フロー"


def test_tsv_appends_tables_of_the_earlier_standard() -> None:
    old = {"consolidated": True, "basis": "連結", "accounting_standards": ["JPGAAP"],
           "periods": [{"label": "23.03", "source_label": "有報", "accounting_standard": "JPGAAP"},
                       {"label": "24.03", "source_label": "有報", "accounting_standard": "JPGAAP"}],
           "rows": [_bs_row("Goodwill", "のれん", "資産の部")]}
    payload = {**TABLE, "statement": "BS", "cumulative": False, "accounting_standards": ["IFRS"],
               "rows": [_bs_row("GoodwillIFRS", "のれん", "資産")], "earlier": [old]}
    lines = et.tool_financial_statements({"statement": "BS"}, _getter(payload, []), "12340").splitlines()
    assert lines[0].endswith("会計基準:IFRS")
    assert lines[1:] == [
        "科目\t要素\t25.03\t25.06", "# 資産", "のれん\tGoodwillIFRS\t5\t", "出どころ\t\t有報\tPDF", "",
        "## 前の会計基準の期 23.03〜24.03 連結 会計基準:JPGAAP",
        "科目\t要素\t23.03\t24.03", "# 資産の部", "のれん\tGoodwill\t5\t", "出どころ\t\t有報\t有報",
    ]


def test_tsv_heads_of_any_depth() -> None:
    payload = {**TABLE, "statement": "BS", "cumulative": False, "rows": [
        _bs_row("PropertyPlantAndEquipment", "有形固定資産", "資産の部"),
        _bs_row("Land", "土地", "資産の部", "固定資産", "有形固定資産", "ext:土地等"),
        _bs_row("Tracks", "線路", "資産の部", "固定資産", "鉄道事業固定資産"),
    ]}
    lines = et.tool_financial_statements({}, _getter(payload, []), "12340").splitlines()
    assert lines[2:8] == [
        "# 資産の部",
        "有形固定資産\tPropertyPlantAndEquipment\t5\t",
        "# 資産の部 > 固定資産 > 有形固定資産 > ext:土地等",
        "土地\tLand\t5\t",
        "# 資産の部 > 固定資産 > 鉄道事業固定資産",
        "線路\tTracks\t5\t",
    ]


def test_standard_line_only_when_columns_differ() -> None:
    periods = [TABLE["periods"][0], {**TABLE["periods"][1], "accounting_standard": "IFRS"}]
    lines = et.tool_financial_statements({}, _getter({**TABLE, "periods": periods}, []), "12340").splitlines()
    assert lines[-2:] == ["会計基準\t\tJPGAAP\tIFRS", "出どころ\t\t有報\tPDF"]
    lines = et.tool_financial_statements({}, _getter(TABLE, []), "12340").splitlines()
    assert not any(line.startswith("会計基準") for line in lines)


def test_bs_head_without_name_and_standard() -> None:
    payload = {**TABLE, "statement": "BS", "name": None, "accounting_standards": [], "cumulative": False}
    head = et.tool_financial_statements({}, _getter(payload, []), "12340").splitlines()[0]
    assert head == "12340 BS 連結 単位:百万円（1株当たりは円） 会計基準:-"


def test_no_material_line() -> None:
    seen: list = []
    text = et.tool_financial_statements({}, _getter(EMPTY, seen), "12340")
    assert seen[0][1] == {"statement": "BS", "periods": 8, "consolidated": "true"}
    assert text == ("12340: BS（連結）の材料がない（有報・短信 XBRL・短信 PDF の本表が無い。米国基準は PDF を読んでいない）"
                    "。個別は consolidated=false")
    single = {**EMPTY, "consolidated": False, "basis": "個別"}
    text = et.tool_financial_statements({"consolidated": False}, _getter(single, seen), "12340")
    assert seen[-1][1]["consolidated"] == "false"
    assert text.startswith("12340: BS（個別）の材料がない") and "consolidated=false" not in text


def test_tool_via_log_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list = []
    monkeypatch.setattr(m, "_earnings_get", lambda: _getter(TABLE, seen))
    text, err = m.call_tool("financial_statements", {"code": "1234", "statement": "pl", "periods": 500})
    assert not err, text
    assert seen[-1][0] == "/api/stock/12340/financials" and seen[-1][1]["periods"] == 20
    for bad in ({"code": "1234", "statement": "XX"}, {"code": "1234", "consolidated": "no"},
                {"code": "1234", "periods": 0}, {"code": "12/4"}):
        msg, err = m.call_tool("financial_statements", bad)
        assert err, msg
    assert len(seen) == 1


def test_tsv_bs_summary_shows_the_summed_elements() -> None:
    rows = [
        {**_bs_row("receivables", "売上債権", "資産", "流動資産"), "kind": "pick",
         "elements": ["NotesAndAccountsReceivableTrade", "ElectronicallyRecordedMonetaryClaimsOperatingCA"]},
        {**_bs_row("other_current_assets", "その他の流動資産", "資産", "流動資産"), "kind": "rest", "elements": []},
        {**_bs_row("investment_securities", "投資有価証券", "資産", "固定資産"), "kind": "pick", "elements": [],
         "cells": [None, None]},
    ]
    payload = {**TABLE, "statement": "BS", "cumulative": False, "rows": rows}
    lines = et.tool_financial_statements({"statement": "BS"}, _getter(payload, []), "12340").splitlines()
    assert lines[2:7] == [
        "# 資産 > 流動資産",
        "売上債権\tNotesAndAccountsReceivableTrade+ElectronicallyRecordedMonetaryClaimsOperatingCA\t5\t",
        f"その他の流動資産\t{et.FS_REST}\t5\t",
        "# 資産 > 固定資産",
        "投資有価証券\t-\t\t",
    ]


def test_tsv_pl_summary_names_the_difference_rows() -> None:
    rows = [
        {**_bs_row("operating_income", "営業利益"), "kind": "pick", "elements": ["OperatingIncome"]},
        {**_bs_row("non_operating", "営業外損益"), "kind": "rest", "elements": []},
        {**_bs_row("ordinary_income", "経常利益"), "kind": "pick", "elements": ["OrdinaryIncome"]},
    ]
    lines = et.tool_financial_statements({"statement": "PL"}, _getter({**TABLE, "rows": rows}, []), "12340").splitlines()
    assert lines[2:5] == [
        "営業利益\tOperatingIncome\t5\t",
        f"営業外損益\t{et.FS_REST_PL}\t5\t",
        "経常利益\tOrdinaryIncome\t5\t",
    ]
    assert et.FS_REST_PL != et.FS_REST
