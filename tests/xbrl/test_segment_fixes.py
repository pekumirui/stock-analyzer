from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from itertools import count

import pytest

from app.config import XBRL_PDF_SEGMENT_LABEL_FIXES_PATH, XBRL_SEGMENT_LABEL_FIXES_PATH
from app.db import SessionLocal
from app.models import Stock, XbrlElement, XbrlFiling, XbrlSegment, XbrlStdItem
from app.xbrl.mappings import apply_mappings
from app.xbrl.segments import segment_table

NOW = datetime(2026, 1, 1)
M = 1_000_000
FY25 = (date(2024, 9, 1), date(2025, 8, 31))
FY26 = (date(2025, 9, 1), date(2026, 8, 31))
AXIS = "jpcrp_cor:OperatingSegmentsAxis"
LISTED, OTHER = "99830", "12340"
FACT_IDS = count(1)


def _filing(db, fid, code, period_end, standard="IFRS"):
    db.add(XbrlFiling(id=fid, code=code, source="edinet", doc_id=f"D{fid}", doc_type="annual", period_type="FY",
                      submitted_at=datetime(period_end.year, 11, 20, 15), raw_path=f"x/{fid}", parse_status="parsed",
                      created_at=NOW, accounting_standard=standard))


def _row(db, fid, code, period, item, member, label, kind, value, element=None):
    std = db.query(XbrlStdItem).filter_by(code=item).one()
    db.add(XbrlSegment(
        code=code, filing_id=fid, std_item_id=std.id, axis=AXIS, member=member, member_label_ja=label,
        member_kind=kind, is_consolidated=True, period_type="FY", period_start=period[0], period_end=period[1],
        value=Decimal(value) * M, unit="JPY", source_fact_id=next(FACT_IDS), source_element_id=element,
        generated_at=NOW))


def _member_change(db, code, first_fid):
    for fid, period, member, label, kind in (
        (first_fid, FY25, "jpcrp_cor:ReportableSegmentsMember", "報告セグメント", "subtotal"),
        (first_fid + 1, FY26, "jpcrp_cor:TotalOfReportableSegmentsAndOthersMember", "事業セグメント合計", "total"),
    ):
        _filing(db, fid, code, period[1])
        _row(db, fid, code, period, "seg_net_sales", f"x_{code}:UniqloReportableSegmentMember", "ユニクロ", "segment", 300)
        _row(db, fid, code, period, "seg_net_sales", f"x_{code}:GuReportableSegmentMember", "ジーユー", "segment", 100)
        _row(db, fid, code, period, "seg_net_sales", member, label, kind, 400)
        _row(db, fid, code, period, "seg_net_sales", "jpcrp_cor:OperatingSegmentsNotIncludedInReportableSegmentsAndOtherRevenueGeneratingBusinessActivitiesMember", "その他", "other", 2)


@pytest.fixture(scope="module", autouse=True)
def seeded(_fresh_db_per_file):
    db = SessionLocal()
    apply_mappings(db)
    for code in (LISTED, OTHER, "88880", "40730", "81650", "69710"):
        db.add(Stock(code=code, name=f"株{code}"))
    db.add(XbrlElement(id=1, namespace_uri="ns", namespace_key="jpigp_cor", local_name="ProfitLossAttributableToOwnersOfParentIFRS",
                       label_ja="親会社の所有者", is_custom=False, first_seen_at=NOW))
    _member_change(db, LISTED, 1)
    _member_change(db, OTHER, 3)
    _filing(db, 5, "88880", FY26[1])
    _row(db, 5, "88880", FY26, "seg_profit", "x_88880:MetalsReportableSegmentMember", "金属", "segment", 50, element=1)
    _row(db, 5, "88880", FY26, "seg_profit", "jpcrp_cor:EntityTotalMember", None, "unknown", 45, element=1)
    _filing(db, 6, "40730", FY26[1])
    _row(db, 6, "40730", FY26, "seg_net_sales", "x_40730:LeasingReportableSegmentMember", "リース", "segment", 70)
    _row(db, 6, "40730", FY26, "seg_net_sales", "x_40730:TotalReportableSegmentMember", "報告セグメント合計", "segment", 70)
    _filing(db, 7, "81650", FY26[1])
    for member, label, kind, value in (
        ("MailOrderBusinessReportableSegmentsMember", "通信販売事業", "segment", 360),
        ("CorporatesBusinessReportableSegmentsMember", "法人事業", "reconciling", 40),
        ("CorporateExpensesReportableSegmentsMember", "全社費用", "reconciling", -5),
    ):
        _row(db, 7, "81650", FY26, "seg_net_sales", f"x_81650:{member}", label, kind, value)
    _filing(db, 8, "69710", FY26[1])
    _row(db, 8, "69710", FY26, "seg_net_sales", "x_69710:SolutionsReportableSegmentMember", "ソリューション", "segment", 900)
    _row(db, 8, "69710", FY26, "seg_net_sales", "x_69710:CorporateGainsAndShareOfUsingTheEquityMethodReportableSegmentMember",
         "本社部門損益及び持分法による投資損益", "reconciling", 30)
    db.commit()
    db.close()


def _labels(code, view="annual"):
    with SessionLocal() as db:
        d = segment_table(db, code, view, 20)
    return {s["label"]: (s["kind"], s["values"].get("seg_net_sales") or s["values"].get("seg_profit")) for s in d["segments"]}, d


def test_listed_company_keeps_one_reportable_total_across_the_member_change():
    rows, _ = _labels(LISTED)
    assert rows["報告セグメント"] == ("bottom", [400 * M, 400 * M])
    assert "事業セグメント合計" not in rows
    assert rows["ユニクロ"] == ("segment", [300 * M, 300 * M])


def test_unlisted_company_keeps_its_rows_as_filed():
    rows, _ = _labels(OTHER)
    assert rows["報告セグメント"] == ("bottom", [400 * M, None])
    assert rows["事業セグメント合計"] == ("bottom", [None, 400 * M])


def test_profit_attributable_to_owners_is_named_and_entity_total_is_a_bottom_row():
    rows, d = _labels("88880")
    assert d["item_labels"] == {"seg_profit": "当期利益（親会社の所有者に帰属）"}
    assert rows["連結合計又は会社合計"] == ("bottom", [45 * M])
    assert [s["label"] for s in d["segments"]] == ["金属", "連結合計又は会社合計"]


def test_renamed_custom_total_stays_below_the_segments():
    rows, d = _labels("40730")
    assert rows["報告セグメント"] == ("bottom", [70 * M])
    assert [s["label"] for s in d["segments"]] == ["リース", "報告セグメント"]



def test_custom_segment_named_corporate_is_a_business_segment():
    rows, d = _labels("81650")
    assert rows["法人事業"] == ("segment", [40 * M])
    assert rows["全社費用"] == ("bottom", [-5 * M])
    assert [s["label"] for s in d["segments"] if s["kind"] == "segment"] == ["通信販売事業", "法人事業"]


def test_listed_corporate_reconciling_row_stays_below_the_segments():
    rows, d = _labels("69710")
    assert rows["本社部門損益及び持分法による投資損益"] == ("bottom", [30 * M])
    assert [s["label"] for s in d["segments"] if s["kind"] == "segment"] == ["ソリューション"]


def test_listed_names_are_unique_and_already_final():
    rows = [r for path in (XBRL_SEGMENT_LABEL_FIXES_PATH, XBRL_PDF_SEGMENT_LABEL_FIXES_PATH)
            for r in json.loads(path.read_text(encoding="utf-8"))["rows"]]
    keys = [(r["code"], r["shown"]) for r in rows]
    assert len(keys) == len(set(keys))
    assert not [r for r in rows if (r["code"], r["as"]) in set(keys)]
