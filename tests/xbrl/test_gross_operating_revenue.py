from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.db import SessionLocal, init_db
from app.xbrl.mappings import apply_mappings
from app.xbrl.pdf import SyncOutcome, sync_pdf_filing
from tests.xbrl.test_tdnet_pdf_financials import _cell, _rows, _seed, _statement, _svg, _text
from tests.xbrl.test_xbrl_forecast import AXIS_C, NCONS, _context, _one, build_ixbrl, parse_and_normalize

MILLION = Decimal(10) ** 6

WORKMAN = [("営業収入", "14,014"), ("売上高", "37,798"), ("営業総収入", "51,812"), ("売上原価", "30,974"),
           ("営業総利益", "20,837"), ("営業利益", "12,031")]
THREE_F = [("営業収入合計", "4,568"), ("売上高", "1,721"), ("営業総収入", "6,289"), ("売上原価", "1,314"),
           ("売上総利益", "406"), ("営業総利益", "4,975"), ("営業利益", "120")]
POPLAR = [("売上高", "5,548"), ("営業収入", "1,130"), ("営業総収入合計", "6,678"), ("売上原価", "4,384"),
          ("営業総利益", "2,294"), ("営業損失", "△892")]
NO_TOTAL = [("売上高", "1,721"), ("売上原価", "1,314"), ("売上総利益", "406"), ("営業収入", "4,568"),
            ("営業総利益", "4,975"), ("営業利益", "120")]
PLAIN = [("売上高", "9,000"), ("売上原価", "6,000"), ("売上総利益", "3,000"), ("営業利益", "500")]
OPERATING_REVENUE = [("営業収益", "8,000"), ("営業原価", "5,000"), ("営業総利益", "3,000"), ("営業利益", "400")]


def _pl(rows: list[tuple[str, str]]) -> str:
    parts = [
        _text(40, 40, "（２）四半期損益計算書", 200),
        _text(40, 58, "（単位：百万円）", 120),
        _cell(400, 76, "前第１四半期累計期間", 160),
        _cell(580, 76, "当第１四半期累計期間", 160),
    ]
    for n, (label, value) in enumerate(rows):
        y = 94 + 18 * n
        parts += [_text(40, y, label, 14 * len(label)), _cell(400, y, value, 50), _cell(580, y, value, 50)]
    return _svg(parts, "line")


@pytest.mark.parametrize(("no", "rows", "net_sales", "gross_profit"), [
    ("20260731504866", WORKMAN, 51812, 20837),
    ("20260731504867", THREE_F, 6289, 4975),
    ("20260731504868", POPLAR, 6678, 2294),
    ("20260731504869", PLAIN, 9000, 3000),
    ("20260731504870", OPERATING_REVENUE, 8000, 3000),
    ("20260731504871", NO_TOTAL, 1721, 406),
])
def test_pdf_net_sales_is_the_gross_operating_revenue_total_like_the_xbrl(no, rows, net_sales, gross_profit) -> None:
    db = SessionLocal()
    try:
        statement = _statement(
            disclosure_no=no, code="75640", type_of_document="1QFinancialStatements_NonConsolidated_JP",
            disclosed_date=date(2026, 7, 31), period_start=date(2026, 4, 1), period_end=date(2026, 6, 30),
            fiscal_year_start=date(2026, 4, 1), fiscal_year_end=date(2027, 3, 31),
        )
        _seed(db, no, _pl(rows), statement)
        apply_mappings(db)
        assert sync_pdf_filing(db, no) is SyncOutcome.PARSED
        got = _rows(db, no)
        assert got[("net_sales", "actual", "point", "Q1")][0] == net_sales * MILLION
        assert got[("gross_profit", "actual", "point", "Q1")][0] == gross_profit * MILLION
    finally:
        db.close()


@pytest.mark.parametrize(("doc_id", "with_gross_profit", "with_total", "net_sales", "gross_profit"), [
    ("gor-ogp-7564", False, True, 93216, 36240),
    ("gor-gp-7544", True, True, 93216, 36240),
    ("ns-gp-8028", True, False, 67941, 10967),
    ("ns-ogp-9201", False, False, 67941, 36240),
])
def test_xbrl_gross_profit_is_operating_gross_profit_when_sales_is_gross_operating_revenue(
    tmp: Path, doc_id: str, with_gross_profit: bool, with_total: bool, net_sales: int, gross_profit: int,
) -> None:
    init_db()
    db = SessionLocal()
    try:
        ytd = [(AXIS_C, NCONS)]
        ctx = "".join([
            _context("CurrentYTDDuration_NonConsolidatedMember", start="2026-04-01", end="2026-09-30", members=ytd),
            _context("CurrentYearInstant_NonConsolidatedMember", start=None, end="2026-09-30", members=ytd),
        ])
        duration = "CurrentYTDDuration_NonConsolidatedMember"
        facts = [
            ("jppfs_cor", "NetSales", duration, "JPY", "6", "67941", "-6"),
            ("jppfs_cor", "OperatingRevenue2", duration, "JPY", "6", "25274", "-6"),
            ("jppfs_cor", "CostOfSales", duration, "JPY", "6", "56974", "-6"),
            ("jppfs_cor", "OperatingGrossProfit", duration, "JPY", "6", "36240", "-6"),
            ("jppfs_cor", "Assets", "CurrentYearInstant_NonConsolidatedMember", "JPY", "6", "1", "-6"),
        ]
        if with_total:
            facts.append(("jppfs_cor", "GrossOperatingRevenue", duration, "JPY", "6", "93216", "-6"))
        if with_gross_profit:
            facts.append(("jppfs_cor", "GrossProfit", duration, "JPY", "6", "10967", "-6"))
        filing = parse_and_normalize(
            db, tmp, code=doc_id[-4:] + "0", doc_id=doc_id,
            title="2027年3月期 第2四半期（中間期）決算短信〔日本基準〕（非連結）",
            html=build_ixbrl(facts=facts, contexts=ctx),
        )
        assert Decimal(str(_one(db, filing.id, "net_sales", value_kind="actual").value)) == net_sales * MILLION
        assert Decimal(str(_one(db, filing.id, "gross_profit", value_kind="actual").value)) == gross_profit * MILLION
    finally:
        db.close()
