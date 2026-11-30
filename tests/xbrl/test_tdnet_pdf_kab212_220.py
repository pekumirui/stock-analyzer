from __future__ import annotations

import gzip
import hashlib
import html
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.db import SessionLocal
from app.models import Statement, Stock, TdnetPdfDocument, XbrlFiling, XbrlFinancial, XbrlStdItem
from app.xbrl.mappings import apply_mappings
from app.xbrl.pdf import (
    PdfDisclosure,
    SyncOutcome,
    format_garbled_pages,
    garbled_page_indexes,
    label_key,
    read_pages,
    read_tdnet_pdf,
    sync_pdf_filing,
)

MILLION = Decimal(10) ** 6


def _fail(msg: str) -> None:
    raise AssertionError(msg)


def _dt(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc).replace(tzinfo=None)


def _text(x: float, y: float, text: str, width: float) -> str:
    body = html.escape(text, quote=False)
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="10.0" '
        f'textLength="{width:.1f}" lengthAdjust="spacingAndGlyphs">{body}</text>'
    )


def _cell(x1: float, y: float, text: str, width: float = 50) -> str:
    return _text(x1 - width, y, text, width)


def _pages(*pages: list[str]) -> str:
    svgs = "".join(
        f'<svg xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg>' for parts in pages
    )
    return f"<html><body>{svgs}</body></html>"


def _disclosure(**kwargs) -> PdfDisclosure:
    base = {
        "disclosure_no": "20240801512345",
        "code": "72030",
        "disclosed_date": date(2024, 8, 1),
        "disclosed_time": "15:00",
        "type_of_period": "1Q",
        "type_of_document": "1QFinancialStatements_Consolidated_IFRS",
        "period_start": date(2024, 4, 1),
        "period_end": date(2024, 6, 30),
        "fiscal_year_start": date(2024, 4, 1),
        "fiscal_year_end": date(2025, 3, 31),
    }
    base.update(kwargs)
    parsed = PdfDisclosure.parse(SimpleNamespace(**base))
    assert isinstance(parsed, PdfDisclosure), parsed
    return parsed


def _facts(pkg) -> dict[tuple[str, str], Decimal]:
    return {(fact.local_name, fact.context_ref): fact.value_num for fact in pkg.facts}


def _values(pkg) -> set[Decimal]:
    return {fact.value_num for fact in pkg.facts}


def _stock(db, code: str) -> None:
    if db.get(Stock, code) is None:
        db.add(Stock(
            code=code, name=code, sector17="x", sector33="x",
            market="プライム", scale_category="", margin_type="", product_category="011",
        ))


def _seed(db, no: str, html_text: str, statement: SimpleNamespace, *, title: str | None = None) -> None:
    _stock(db, statement.code)
    db.merge(Statement(
        disclosure_no=no,
        code=statement.code,
        disclosed_date=statement.disclosed_date,
        disclosed_time=statement.disclosed_time,
        type_of_period=statement.type_of_period,
        type_of_document=statement.type_of_document,
        period_start=statement.period_start,
        period_end=statement.period_end,
        fiscal_year_start=statement.fiscal_year_start,
        fiscal_year_end=statement.fiscal_year_end,
    ))
    raw = html_text.encode("utf-8")
    db.merge(TdnetPdfDocument(
        disclosure_no=no,
        code=statement.code,
        disclosed_date=statement.disclosed_date,
        disclosed_time=statement.disclosed_time,
        title=title if title is not None else statement.type_of_document,
        status="ok",
        html_gz=gzip.compress(raw),
        bytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        created_at=_dt(2024, 8, 1, 15, 0),
    ))
    db.commit()


def _rows(db, no: str) -> dict[tuple, Decimal]:
    filing = db.query(XbrlFiling).filter_by(source="tdnet_pdf", doc_id=no).one_or_none()
    if filing is None:
        return {}
    found = {}
    query = (
        db.query(XbrlFinancial, XbrlStdItem)
        .join(XbrlStdItem, XbrlFinancial.std_item_id == XbrlStdItem.id)
        .filter(XbrlFinancial.filing_id == filing.id)
    )
    for row, item in query:
        found[(item.code, row.value_kind, row.range_side, row.target_period)] = Decimal(str(row.value))
    return found


def test_kab212_correction_keeps_after_table_not_before() -> None:
    parts = [
        _text(40, 40, "（訂正前）", 60),
        _text(40, 58, "要約中間連結損益計算書", 160),
        _text(40, 76, "（単位：百万円）", 120),
        _cell(400, 94, "当中間連結会計期間", 140),
        _text(40, 112, "売上収益", 80),
        _cell(400, 112, "1,366", 50),
        _text(40, 140, "（訂正後）", 60),
        _text(40, 158, "要約中間連結損益計算書", 160),
        _text(40, 176, "（単位：百万円）", 120),
        _cell(400, 194, "当中間連結会計期間", 140),
        _text(40, 212, "売上収益", 80),
        _cell(400, 212, "1,336", 50),
        _text(40, 240, "マスコミの方のお問合せ先：℡：03-6776-7449", 280),
    ]
    d = _disclosure(
        disclosure_no="20250522561281", code="99830",
        type_of_period="2Q",
        type_of_document="2QFinancialStatements_Consolidated_IFRS",
        disclosed_date=date(2025, 5, 22),
        period_start=date(2024, 9, 1), period_end=date(2025, 2, 28),
        fiscal_year_start=date(2024, 9, 1), fiscal_year_end=date(2025, 8, 31),
    )
    pkg = read_tdnet_pdf(_pages(parts), d)
    facts = _facts(pkg)
    sales = {value for (name, _ref), value in facts.items() if name == "売上収益"}
    if sales != {MILLION * 1336}:
        _fail(f"after sales missing or before kept {facts}")
    if MILLION * 3 in _values(pkg) or Decimal(3) in _values(pkg):
        _fail("phone 3 leaked")


def test_kab212_cf_only_correction_and_is_amendment() -> None:
    parts = [
        _text(40, 40, "（訂正前）", 60),
        _text(40, 58, "連結キャッシュ・フロー計算書", 180),
        _text(40, 76, "（単位：百万円）", 100),
        _cell(400, 94, "当連結会計年度", 100),
        _text(40, 112, "定期預金の預入による支出", 180),
        _cell(400, 112, "△530,484", 60),
        _text(40, 140, "（訂正後）", 60),
        _text(40, 158, "連結キャッシュ・フロー計算書", 180),
        _text(40, 176, "（単位：百万円）", 100),
        _cell(400, 194, "当連結会計年度", 100),
        _text(40, 212, "定期預金の預入による支出", 180),
        _cell(400, 212, "△212,182", 60),
        _text(40, 230, "定期預金の払出による収入", 180),
        _cell(400, 230, "207,052", 50),
    ]
    no = "20240703543410"
    statement = SimpleNamespace(
        disclosure_no=no, code="99830", disclosed_date=date(2024, 7, 3),
        disclosed_time="15:00", type_of_period="FY",
        type_of_document="FYFinancialStatements_Consolidated_IFRS",
        period_start=date(2023, 9, 1), period_end=date(2024, 8, 31),
        fiscal_year_start=date(2023, 9, 1), fiscal_year_end=date(2024, 8, 31),
    )
    db = SessionLocal()
    try:
        _seed(db, no, _pages(parts), statement, title="2024年8月期決算短信の一部訂正について")
        apply_mappings(db)
        if sync_pdf_filing(db, no) is not SyncOutcome.PARSED:
            _fail("amendment sync")
        filing = db.query(XbrlFiling).filter_by(source="tdnet_pdf", doc_id=no).one()
        if filing.is_amendment is not True:
            _fail("is_amendment")
        names = {
            (fact.local_name, fact.value_num)
            for fact in read_tdnet_pdf(_pages(parts), _disclosure(
                disclosure_no=no, code="99830", type_of_period="FY",
                type_of_document="FYFinancialStatements_Consolidated_IFRS",
                disclosed_date=date(2024, 7, 3),
                period_start=date(2023, 9, 1), period_end=date(2024, 8, 31),
                fiscal_year_start=date(2023, 9, 1), fiscal_year_end=date(2024, 8, 31),
            )).facts
        }
        if ("定期預金の預入による支出", MILLION * Decimal("-212182")) not in names:
            _fail(f"after cf {names}")
        if ("定期預金の払出による収入", MILLION * Decimal("207052")) not in names:
            _fail(f"after inflow {names}")
        if any(value == MILLION * Decimal("-530484") for _, value in names):
            _fail("before cf kept")
    finally:
        db.close()


def test_kab213_flash_results_are_absent() -> None:
    no = "20250509537810"
    statement = SimpleNamespace(
        disclosure_no=no, code="85110", disclosed_date=date(2025, 5, 9),
        disclosed_time="15:00", type_of_period="FY",
        type_of_document="EarnForecastRevision",
        period_start=date(2024, 4, 1), period_end=date(2025, 3, 31),
        fiscal_year_start=date(2024, 4, 1), fiscal_year_end=date(2025, 3, 31),
    )
    html_text = _pages([_text(40, 40, "連結決算速報値", 120), _cell(200, 80, "1,000", 40)])
    db = SessionLocal()
    try:
        _seed(db, no, html_text, statement, title="連結決算速報値に関するお知らせ")
        apply_mappings(db)
        if sync_pdf_filing(db, no) is not SyncOutcome.ABSENT:
            _fail("flash should be absent")
        if db.query(XbrlFiling).filter_by(source="tdnet_pdf", doc_id=no).count() != 0:
            _fail("flash filing created")
    finally:
        db.close()


def test_listed_other_standard_supplement_is_absent() -> None:
    no = "20260427511384"
    statement = SimpleNamespace(
        disclosure_no=no, code="21300", disclosed_date=date(2026, 4, 28),
        disclosed_time="15:00", type_of_period="3Q",
        type_of_document="3QFinancialStatements_NonConsolidated_IFRS",
        period_start=date(2025, 4, 1), period_end=date(2025, 12, 31),
        fiscal_year_start=date(2025, 4, 1), fiscal_year_end=date(2026, 3, 31),
    )
    html_text = _pages([_text(40, 40, "四半期貸借対照表", 120), _cell(200, 80, "1,000", 40)])
    db = SessionLocal()
    try:
        _seed(db, no, html_text, statement, title="「2026年３月期 第３四半期決算短信〔ＩＦＲＳ〕（非連結）」の一部追加のお知らせ")
        apply_mappings(db)
        if sync_pdf_filing(db, no) is not SyncOutcome.ABSENT:
            _fail("supplement should be absent")
        if db.query(XbrlFiling).filter_by(source="tdnet_pdf", doc_id=no).count() != 0:
            _fail("supplement filing created")
    finally:
        db.close()


def test_kab214_note_marks_are_not_amounts() -> None:
    parts = [
        _text(40, 40, "連結損益計算書", 120),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "前連結会計年度", 100),
        _cell(560, 76, "当連結会計年度", 100),
        _text(40, 112, "売上原価 ※1", 90),
        _cell(400, 112, "1,530,025", 55),
        _text(405, 112, "※1", 20),
        _cell(560, 112, "1,676,814", 55),
        _text(40, 140, "その他の包括利益合計 ※", 160),
        _cell(400, 140, "△1,023", 45),
        _text(405, 140, "※", 12),
        _cell(560, 140, "15,248", 45),
        _text(40, 180, "連結貸借対照表", 120),
        _text(40, 198, "（単位：百万円）", 100),
        _cell(400, 216, "前連結会計年度", 100),
        _cell(560, 216, "当連結会計年度", 100),
        _text(40, 234, "１年内返済予定の長期借入金 ※７", 200),
        _cell(400, 234, "56,375", 45),
        _cell(560, 234, "32,998", 45),
    ]
    d = _disclosure(
        disclosure_no="20260809515913", code="75320",
        type_of_period="FY",
        type_of_document="FYFinancialStatements_Consolidated_JP",
        disclosed_date=date(2026, 8, 9),
        period_start=date(2025, 7, 1), period_end=date(2026, 6, 30),
        fiscal_year_start=date(2025, 7, 1), fiscal_year_end=date(2026, 6, 30),
    )
    pkg = read_tdnet_pdf(_pages(parts), d)
    facts = _facts(pkg)
    if facts.get(("売上原価", "CurrentYearDuration")) != MILLION * 1676814:
        _fail(f"cogs {facts}")
    if facts.get(("売上原価", "Prior1YearDuration")) != MILLION * 1530025:
        _fail(f"cogs prior {facts}")
    if MILLION * 7 in _values(pkg) or MILLION * 2 in _values(pkg) or MILLION * 3 in _values(pkg):
        _fail("note number leaked")
    if facts.get(("その他の包括利益合計", "Prior1YearDuration")) != MILLION * Decimal("-1023"):
        _fail(f"oci prior {facts}")


def test_kab216_cf_class_head_does_not_glue() -> None:
    parts = [
        _text(40, 40, "連結キャッシュ・フロー計算書", 180),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "当中間連結会計期間", 120),
        _text(40, 94, "投資活動によるキャッシュ・フロー", 200),
        _text(40, 112, "有形固定資産の取得による支出", 180),
        _cell(400, 112, "△66,649", 55),
    ]
    d = _disclosure(
        disclosure_no="20260813519681", code="25020",
        type_of_period="2Q",
        type_of_document="2QFinancialStatements_Consolidated_IFRS",
        disclosed_date=date(2026, 8, 13),
        period_start=date(2026, 1, 1), period_end=date(2026, 6, 30),
        fiscal_year_start=date(2026, 1, 1), fiscal_year_end=date(2026, 12, 31),
    )
    pkg = read_tdnet_pdf(_pages(parts), d)
    names = {fact.local_name for fact in pkg.facts}
    if "有形固定資産の取得による支出" not in names:
        _fail(names)
    if any("投資活動によるキャッシュ・フロー有形" in name for name in names):
        _fail(names)


def test_kab217_ifrs_depreciation_aliases() -> None:
    if label_key("減価償却費及びその他の償却費") != "減価償却費及びその他の償却費":
        _fail(label_key("減価償却費及びその他の償却費"))
    parts = [
        _text(40, 40, "連結キャッシュ・フロー計算書", 180),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "当連結会計年度", 100),
        _text(40, 94, "減価償却費及びその他の償却費", 180),
        _cell(400, 94, "237,251", 50),
    ]
    no = "20261008547647"
    statement = SimpleNamespace(
        disclosure_no=no, code="99830", disclosed_date=date(2026, 10, 8),
        disclosed_time="15:00", type_of_period="FY",
        type_of_document="FYFinancialStatements_Consolidated_IFRS",
        period_start=date(2025, 9, 1), period_end=date(2026, 8, 31),
        fiscal_year_start=date(2025, 9, 1), fiscal_year_end=date(2026, 8, 31),
    )
    db = SessionLocal()
    try:
        _seed(db, no, _pages(parts), statement)
        apply_mappings(db)
        if sync_pdf_filing(db, no) is not SyncOutcome.PARSED:
            _fail("dep sync")
        rows = _rows(db, no)
        if rows.get(("depreciation", "actual", "point", "FY")) != MILLION * 237251:
            _fail(f"{rows}")
        other = [
            _text(40, 40, "連結キャッシュ・フロー計算書", 180),
            _text(40, 58, "（単位：百万円）", 100),
            _cell(400, 76, "当中間連結会計期間", 120),
            _text(40, 94, "減価償却費及び償却費", 140),
            _cell(400, 94, "86,649", 45),
        ]
        other_no = "20260813519681"
        _seed(db, other_no, _pages(other), SimpleNamespace(
            disclosure_no=other_no, code="25020", disclosed_date=date(2026, 8, 13),
            disclosed_time="15:00", type_of_period="2Q",
            type_of_document="2QFinancialStatements_Consolidated_IFRS",
            period_start=date(2026, 1, 1), period_end=date(2026, 6, 30),
            fiscal_year_start=date(2026, 1, 1), fiscal_year_end=date(2026, 12, 31),
        ))
        if sync_pdf_filing(db, other_no) is not SyncOutcome.PARSED:
            _fail("dep amort sync")
        other_rows = _rows(db, other_no)
        if other_rows.get(("depreciation", "actual", "point", "Q2")) != MILLION * 86649:
            _fail(f"{other_rows}")
    finally:
        db.close()


def test_kab218_garbled_statement_pages_stay_parsed() -> None:
    garbled = "\u3e26\u3e27\u3e30" * 40
    page1 = [
        _text(40, 40, "四半期連結損益計算書", 160),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "当第3四半期連結累計期間", 160),
        _text(40, 94, "売上高", 50),
        _cell(400, 94, "1,234,000", 60),
    ]
    page2 = [_text(40, 40, "（2）財政状態の説明", 140)]
    page3 = [_text(40, 40, garbled, 400), _text(40, 80, garbled, 400)]
    page4 = [_text(40, 40, garbled, 400)]
    html_text = _pages(page1, page2, page3, page4)
    pages = read_pages(html_text)
    indexes = garbled_page_indexes(pages)
    if indexes != [2, 3]:
        _fail(f"indexes {indexes}")
    if format_garbled_pages(indexes) != "garbled pages=3-4":
        _fail(format_garbled_pages(indexes))
    no = "20220429532224"
    statement = SimpleNamespace(
        disclosure_no=no, code="75320", disclosed_date=date(2022, 4, 29),
        disclosed_time="15:00", type_of_period="3Q",
        type_of_document="3QFinancialStatements_Consolidated_JP",
        period_start=date(2021, 7, 1), period_end=date(2022, 3, 31),
        fiscal_year_start=date(2021, 7, 1), fiscal_year_end=date(2022, 6, 30),
    )
    db = SessionLocal()
    try:
        _seed(db, no, html_text, statement)
        apply_mappings(db)
        if sync_pdf_filing(db, no) is not SyncOutcome.PARSED:
            _fail("garbled should stay parsed")
        filing = db.query(XbrlFiling).filter_by(source="tdnet_pdf", doc_id=no).one()
        if filing.parse_error != "garbled pages=3-4":
            _fail(filing.parse_error)
        rows = _rows(db, no)
        if rows.get(("net_sales", "actual", "point", "Q3")) != MILLION * 1234000:
            _fail(f"sales {rows}")
    finally:
        db.close()


def test_kab220_dash_104_is_not_a_page_number() -> None:
    parts = [
        _text(40, 40, "連結キャッシュ・フロー計算書", 180),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "前中間連結会計期間", 120),
        _cell(560, 76, "当中間連結会計期間", 120),
        _text(40, 700, "非連結子会社との合併に伴う現金及び現金同等物の", 280),
        _text(370, 719, "-", 8),
        _cell(560, 719, "104", 30),
        _text(40, 735, "増加額", 40),
        _text(40, 760, "現金及び現金同等物の期末残高", 180),
        _cell(400, 760, "177,268", 50),
        _cell(560, 760, "223,770", 50),
        _text(280, 800, "- 6 -", 30),
    ]
    d = _disclosure(
        disclosure_no="20221212577362", code="75320",
        type_of_period="2Q",
        type_of_document="2QFinancialStatements_Consolidated_JP",
        disclosed_date=date(2022, 12, 12),
        period_start=date(2022, 7, 1), period_end=date(2022, 12, 31),
        fiscal_year_start=date(2022, 7, 1), fiscal_year_end=date(2023, 6, 30),
    )
    pkg = read_tdnet_pdf(_pages(parts), d)
    facts = _facts(pkg)
    if facts.get(("現金及び現金同等物の期末残高", "CurrentYearInstant")) != MILLION * 223770:
        _fail(f"cash_end {facts}")
    merged = "非連結子会社との合併に伴う現金及び現金同等物の増加額"
    if facts.get((merged, "CurrentAccumulatedQ2Duration")) != MILLION * 104:
        _fail(f"increase {facts}")
    if any("期末残高" in name and "増加額" in name for name, _ref in facts):
        _fail(f"glued {facts}")


def test_cash_end_tail_gaku_does_not_glue() -> None:
    parts = [
        _text(40, 40, "連結キャッシュ・フロー計算書", 180),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "前中間連結会計期間", 120),
        _cell(560, 76, "当中間連結会計期間", 120),
        _text(40, 112, "現金及び現金同等物の増減", 180),
        _cell(400, 120, "1,000", 40),
        _cell(560, 120, "2,000", 40),
        _text(40, 136, "額（△は減少）", 100),
        _text(40, 160, "現金及び現金同等物の中間期末残高", 200),
        _cell(400, 160, "177,268", 50),
        _cell(560, 160, "180,000", 50),
    ]
    d = _disclosure(
        disclosure_no="20251101585596", code="75320",
        type_of_period="2Q",
        type_of_document="2QFinancialStatements_Consolidated_JP",
        disclosed_date=date(2025, 11, 1),
        period_start=date(2025, 7, 1), period_end=date(2025, 12, 31),
        fiscal_year_start=date(2025, 7, 1), fiscal_year_end=date(2026, 6, 30),
    )
    pkg = read_tdnet_pdf(_pages(parts), d)
    facts = _facts(pkg)
    if facts.get(("現金及び現金同等物の期末残高", "CurrentYearInstant")) != MILLION * 180000:
        _fail(f"cash_end {facts}")
    if any("期末残高" in name and "減少" in name for name, _ref in facts):
        _fail(f"glued {facts}")


def test_bs_section_heads_are_not_row_prefixes() -> None:
    parts = [
        _text(40, 40, "連結財政状態計算書", 160),
        _text(40, 58, "（単位：百万円）", 100),
        _cell(400, 76, "前連結会計年度", 100),
        _cell(560, 76, "当連結会計年度", 100),
        _text(40, 94, "資産", 40),
        _text(40, 112, "流動資産", 60),
        _text(40, 130, "現金及び現金同等物", 140),
        _cell(400, 130, "100,000", 50),
        _cell(560, 130, "110,000", 50),
        _text(40, 148, "現金及び預金", 100),
        _cell(400, 148, "80,000", 50),
        _cell(560, 148, "90,000", 50),
    ]
    d = _disclosure(
        disclosure_no="20210805500000", code="25020",
        type_of_period="FY",
        type_of_document="FYFinancialStatements_Consolidated_IFRS",
        disclosed_date=date(2021, 8, 5),
        period_start=date(2021, 1, 1), period_end=date(2021, 12, 31),
        fiscal_year_start=date(2021, 1, 1), fiscal_year_end=date(2021, 12, 31),
    )
    pkg = read_tdnet_pdf(_pages(parts), d)
    names = {fact.local_name for fact in pkg.facts}
    if "現金及び現金同等物" not in names:
        _fail(names)
    if "現金及び預金" not in names:
        _fail(names)
    if any(name.startswith("資産") or name.startswith("流動資産現金") for name in names):
        _fail(names)


def test_two_words_per_column_period_header_keeps_columns() -> None:
    parts = [
        _text(40, 40, "連結損益計算書", 120),
        _text(40, 58, "（単位：百万円）", 80),
        _text(250, 76, "前連結会計年度", 70),
        _text(400, 76, "当連結会計年度", 70),
        _text(240, 88, "（自", 15),
        _text(258, 88, "2020年4月1日", 60),
        _text(390, 88, "（自", 15),
        _text(408, 88, "2021年4月1日", 60),
        _text(240, 100, "至", 10),
        _text(253, 100, "2021年3月31日）", 70),
        _text(390, 100, "至", 10),
        _text(403, 100, "2022年3月31日）", 70),
        _text(40, 118, "売上収益", 40),
        _cell(320, 118, "3,197,812", 50),
        _cell(470, 118, "3,569,006", 50),
        _text(40, 132, "営業利益", 40),
        _cell(320, 132, "509,269", 50),
        _cell(470, 132, "460,844", 50),
    ]
    d = _disclosure(
        disclosure_no="20220511500002", code="45020",
        type_of_period="FY",
        type_of_document="FYFinancialStatements_Consolidated_IFRS",
        disclosed_date=date(2022, 5, 11),
        period_start=date(2021, 4, 1), period_end=date(2022, 3, 31),
        fiscal_year_start=date(2021, 4, 1), fiscal_year_end=date(2022, 3, 31),
    )
    facts = _facts(read_tdnet_pdf(_pages(parts), d))
    expected = {
        ("売上収益", "CurrentYearDuration"): MILLION * 3569006,
        ("売上収益", "Prior1YearDuration"): MILLION * 3197812,
        ("営業利益", "CurrentYearDuration"): MILLION * 460844,
        ("営業利益", "Prior1YearDuration"): MILLION * 509269,
    }
    if facts != expected:
        _fail(f"{facts}")


