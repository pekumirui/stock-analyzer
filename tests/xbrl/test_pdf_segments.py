from __future__ import annotations

import gzip
import html
import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.db import SessionLocal
from app.models import (
    Statement,
    Stock,
    TdnetPdfDocument,
    XbrlFiling,
    XbrlFinancial,
    XbrlSegment,
    XbrlStdItem,
)
from app.xbrl.pdf.segment_reader import Reading, SegmentRow, read_segments
from app.xbrl.pdf.segments import load_readings, read_pdf_segments, segment_values
from app.xbrl.segments import normalize_segments, segment_table

NOW = datetime(2026, 1, 1)
M = 1_000_000
CODE = "24680"
PDF_NO = "20250805500001"
FAIL_NO = "20250805500002"
Q1 = (date(2025, 4, 1), date(2025, 6, 30))
H1 = (date(2025, 4, 1), date(2025, 9, 30))
STD = {"net_sales": (1, "PL"), "operating_income": (2, "PL"), "seg_net_sales": (27, "SEG"),
       "seg_external_sales": (28, "SEG"), "seg_profit": (29, "SEG")}


def _text(x: float, y: float, text: str, width: float) -> str:
    body = html.escape(text, quote=False)
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="10.0" textLength="{width:.1f}" '
            f'lengthAdjust="spacingAndGlyphs">{body}</text>')


def _num(x1: float, y: float, text: str) -> str:
    return _text(x1 - 6 * len(text), y, text, 6 * len(text))


def _segment_page(rows: dict[str, list[str]], heads=("食品事業", "外食事業", "計", "調整額", "四半期連結損益計算書計上額")) -> str:
    xs = (250, 320, 390, 460, 540)
    parts = [
        _text(55, 60, "（セグメント情報等）", 100),
        _text(55, 80, "Ⅰ 当第1四半期連結累計期間（自 2025年4月1日 至 2025年6月30日）", 300),
        _text(55, 95, "報告セグメントごとの売上高及び利益の金額に関する情報", 260),
        _text(470, 110, "（単位：百万円）", 70),
        _text(220, 125, "報告セグメント", 120),
    ]
    parts += [_text(x - 60, 140, h, 60) for x, h in zip(xs, heads)]
    y = 160
    for label, values in rows.items():
        parts.append(_text(55, y, label, 10 * len(label)))
        parts += [_num(x, y, v) for x, v in zip(xs, values) if v]
        y += 15
    parts.append(_text(55, y + 20, "（注）セグメント利益の調整額は全社費用です。", 200))
    return f'<html><body><svg xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg></body></html>'


GOOD = _segment_page({
    "売上高": [],
    "外部顧客への売上高": ["700", "300", "1,000", "－", "1,000"],
    "セグメント間の内部売上高又は振替高": ["20", "－", "20", "△20", "－"],
    "計": ["720", "300", "1,020", "△20", "1,000"],
    "セグメント利益": ["70", "40", "110", "△10", "100"],
})
BAD = GOOD.replace(">1,000<", ">1,100<")


def _filing(db, fid, source, period_type, submitted, doc_id, doc_type="quarterly"):
    db.add(XbrlFiling(id=fid, code=CODE, source=source, doc_id=doc_id, doc_type=doc_type, period_type=period_type,
                      submitted_at=submitted, raw_path=f"x/{fid}", parse_status="parsed", created_at=NOW,
                      accounting_standard="JPGAAP"))


def _pdf_disclosure(db, fid, no, body):
    db.add(Statement(disclosure_no=no, code=CODE, type_of_period="1Q",
                     type_of_document="1QFinancialStatements_Consolidated_JP", period_start=Q1[0], period_end=Q1[1],
                     fiscal_year_start=Q1[0], fiscal_year_end=date(2026, 3, 31), net_sales=1000.0 * M,
                     operating_profit=100.0 * M, ordinary_profit=105.0 * M))
    db.add(TdnetPdfDocument(disclosure_no=no, code=CODE, status="ok", html_gz=gzip.compress(body.encode()),
                            created_at=NOW))
    _filing(db, fid, "tdnet_pdf", "Q1", datetime(2025, 8, 5, 15), no)
    for code, value in (("net_sales", 1000), ("operating_income", 100)):
        db.add(XbrlFinancial(code=CODE, filing_id=fid, std_item_id=STD[code][0], is_consolidated=True,
                             period_type="Q1", period_start=Q1[0], period_end=Q1[1], value=Decimal(value) * M,
                             unit="JPY", value_kind="actual", range_side="point", generated_at=NOW))


def _xbrl_seg(db, fid, period, period_type, item, local, label, value, fact):
    db.add(XbrlSegment(
        code=CODE, filing_id=fid, std_item_id=STD[item][0], axis="jpcrp_cor:OperatingSegmentsAxis",
        member=f"jpcrp030000-asr_E1:{local}", member_label_ja=label, member_kind="segment", is_consolidated=True,
        period_type=period_type, period_start=period[0], period_end=period[1], value=Decimal(value) * M,
        unit="JPY", source_fact_id=fact, source_element_id=None, generated_at=NOW))


@pytest.fixture(scope="module", autouse=True)
def seeded(_fresh_db_per_file):
    db = SessionLocal()
    db.add(Stock(code=CODE, name="テスト食品"))
    for code, (sid, statement) in STD.items():
        db.add(XbrlStdItem(id=sid, code=code, statement=statement, section="x", label_ja=f"std:{code}",
                           display_order=sid, sign="natural", is_required=False))
    _filing(db, 1, "edinet", "Q2", datetime(2025, 11, 12, 15), "S100H1", "semiannual")
    for n, (local, label, sales, profit) in enumerate(
            (("FoodReportableSegmentMember", "食品事業", 1450, 150), ("DiningReportableSegmentMember", "外食事業", 610, 70))):
        _xbrl_seg(db, 1, H1, "Q2", "seg_net_sales", local, label, sales, 10 + 2 * n)
        _xbrl_seg(db, 1, H1, "Q2", "seg_profit", local, label, profit, 11 + 2 * n)
    _pdf_disclosure(db, 2, PDF_NO, GOOD)
    _pdf_disclosure(db, 3, FAIL_NO, BAD)
    db.commit()
    db.close()


def _normalize(fid):
    with SessionLocal() as db:
        n = normalize_segments(db, db.get(XbrlFiling, fid), now=NOW)
        db.commit()
        return n


def _quarterly():
    with SessionLocal() as db:
        return segment_table(db, CODE, "quarterly", 8)


def test_reads_segment_columns_and_items_from_the_pdf_table():
    reading = read_segments(GOOD, *Q1)
    assert reading.status == "parsed"
    got = {(r.label, r.item): r.value for r in reading.rows}
    assert got[("食品事業", "external")] == 700 * M
    assert got[("外食事業", "profit")] == 40 * M
    assert got[("調整額", "intersegment")] == -20 * M


def test_pdf_quarter_appears_as_a_short_report_column_beside_xbrl():
    assert _normalize(2) == 11
    d = _quarterly()
    assert [(p["label"], p["source_label"], p["doc_id"]) for p in d["periods"]] == [
        ("25.06", "短信", PDF_NO), ("25.09", "半期報", "S100H1")]
    food = next(s for s in d["segments"] if s["label"] == "食品事業")
    assert food["values"]["seg_net_sales"] == [720 * M, 1450 * M]
    assert food["values"]["seg_profit"] == [70 * M, 150 * M]
    assert [s["label"] for s in d["segments"]] == ["食品事業", "外食事業", "報告セグメント", "調整額"]


def test_rerun_replaces_the_filings_rows():
    _normalize(2)
    with SessionLocal() as db:
        assert db.query(XbrlSegment).filter_by(filing_id=2).count() == 11


def test_table_that_fails_the_reconciliation_writes_nothing():
    assert _normalize(3) == 0
    with SessionLocal() as db:
        assert read_pdf_segments(db, db.get(XbrlFiling, 3)).cause == "gate:internal-sales"


def test_stored_reading_is_gated_the_same_way(tmp_path):
    path = tmp_path / "readings.json"
    reading = {
        "disclosure_no": FAIL_NO, "unit": "YEN_MILLIONS",
        "columns": [{"label": "食品事業", "kind": "segment"}, {"label": "外食事業", "kind": "segment"},
                    {"label": "調整額", "kind": "reconciling"}],
        "rows": {"sales": [720, 300, -20], "profit": [70, 40, -10]},
    }
    path.write_text('{"readings": [' + json.dumps(reading) + "]}", encoding="utf-8")
    good = load_readings(path)
    reading["rows"]["profit"] = [70, 40, -20]
    path.write_text('{"readings": [' + json.dumps(reading) + "]}", encoding="utf-8")
    bad = load_readings(path)
    with SessionLocal() as db:
        filing = db.get(XbrlFiling, 3)
        assert read_pdf_segments(db, filing, good).cause == "readings"
        assert read_pdf_segments(db, filing, bad).cause == "readings-gate:profit-measure"


def test_xbrl_filing_for_the_same_period_wins_over_the_pdf():
    with SessionLocal() as db:
        _filing(db, 4, "edinet", "Q1", datetime(2025, 8, 1, 15), "S100Q1")
        _xbrl_seg(db, 4, Q1, "Q1", "seg_net_sales", "FoodReportableSegmentMember", "食品事業", 721, 30)
        db.commit()
    d = _quarterly()
    assert [(p["label"], p["source_label"]) for p in d["periods"]] == [("25.06", "四半期報"), ("25.09", "半期報")]
    assert next(s for s in d["segments"] if s["label"] == "食品事業")["values"]["seg_net_sales"] == [721 * M, 1450 * M]


PRIOR_ROWS = {
    "売上高": [],
    "外部顧客への売上高": ["500", "400", "900", "－", "900"],
    "セグメント間の内部売上高又は振替高": ["10", "－", "10", "△10", "－"],
    "計": ["510", "400", "910", "△10", "900"],
    "セグメント利益": ["60", "30", "90", "△5", "85"],
}


def _with_prior(rows):
    before = (_segment_page(rows).replace("当第1四半期", "前第1四半期")
              .replace("自 2025年4月1日 至 2025年6月30日", "自 2024年4月1日 至 2024年6月30日"))
    return before.replace("</body></html>", "") + GOOD.removeprefix("<html><body>")


@pytest.mark.parametrize("sales, stored", [(900.0, 11), (880.0, 0)])
def test_prior_year_table_is_stored_only_when_it_ties_to_last_years_totals(sales, stored):
    with SessionLocal() as db:
        db.add(Statement(disclosure_no="20240805000001", code=CODE, type_of_period="1Q",
                         type_of_document="1QFinancialStatements_Consolidated_JP", period_start=date(2024, 4, 1),
                         period_end=date(2024, 6, 30), fiscal_year_start=date(2024, 4, 1),
                         fiscal_year_end=date(2025, 3, 31), net_sales=sales * M, operating_profit=85.0 * M))
        db.get(TdnetPdfDocument, PDF_NO).html_gz = gzip.compress(_with_prior(PRIOR_ROWS).encode())
        db.commit()
    try:
        assert _normalize(2) == 11 + stored
        with SessionLocal() as db:
            prior = db.query(XbrlSegment).filter_by(filing_id=2, is_prior=True).all()
            assert len(prior) == stored
            assert {(s.period_start, s.period_end) for s in prior} <= {(date(2024, 4, 1), date(2024, 6, 30))}
            now = db.query(XbrlSegment).filter_by(filing_id=2, is_prior=False, member="pdf:食品事業").all()
            assert {int(s.value / M) for s in now} == {720, 700, 70}
    finally:
        with SessionLocal() as db:
            db.delete(db.get(Statement, "20240805000001"))
            db.get(TdnetPdfDocument, PDF_NO).html_gz = gzip.compress(GOOD.encode())
            db.commit()
        _normalize(2)


def test_job_dry_run_counts_without_writing_and_run_writes(capsys):
    from jobs.xbrl.pdf_segments import main

    with SessionLocal() as db:
        db.query(XbrlSegment).filter(XbrlSegment.filing_id.in_([2, 3])).delete()
        db.commit()
    assert main(["--codes", CODE[:4], "--since", "2025-08-01", "--until", "2025-08-05", "--dry-run"]) == 0
    assert "filings=2 dry_run=True gate:internal-sales=1 prior_rows=0 rows=11 rules=1" in capsys.readouterr().out
    with SessionLocal() as db:
        assert db.query(XbrlSegment).filter(XbrlSegment.filing_id.in_([2, 3])).count() == 0
    assert main(["--codes", CODE]) == 0
    with SessionLocal() as db:
        assert db.query(XbrlSegment).filter_by(filing_id=2).count() == 11


def _reading(columns: list[tuple[str, str]], sales: list[int]) -> Reading:
    rows = tuple(SegmentRow(label, kind, "sales", Decimal(v) * M, col)
                 for col, ((label, kind), v) in enumerate(zip(columns, sales)))
    return Reading("parsed", "", "YEN_MILLIONS", rows, None, tuple(label for label, _ in columns))


def test_group_subtotals_keep_only_the_reportable_total():
    values = segment_values(_reading(
        [("食品", "segment"), ("外食", "segment"), ("計", "subtotal"), ("物流", "segment"), ("計", "subtotal"),
         ("調整額", "reconciling")],
        [100, 50, 150, 30, 180, -10]))
    assert {v.member: (v.kind, v.value / M) for v in values} == {
        "pdf:食品": ("segment", 100), "pdf:外食": ("segment", 50), "pdf:物流": ("segment", 30),
        "pdf:ReportableSegmentsMember": ("subtotal", 180), "pdf:ReconcilingItemsMember": ("reconciling", -10)}


def test_same_segment_name_twice_cannot_be_stored():
    assert segment_values(_reading([("日本", "segment"), ("日本", "segment"), ("計", "subtotal")], [1, 2, 3])) is None
