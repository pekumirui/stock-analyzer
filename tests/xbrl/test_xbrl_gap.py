from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.db import SessionLocal, init_db
from app.models import Statement, Stock, TdnetDisclosure, XbrlFiling, XbrlJobRun
from jobs.xbrl import xbrl_gap

NOW = datetime(2026, 12, 25, 23, 45)
DAY = date(2026, 12, 25)
AT = datetime(2026, 12, 25, 15, 30)
UTC_PARSED = datetime(2026, 12, 25, 6, 32)


@pytest.fixture
def db():
    init_db()
    session = SessionLocal()
    for model in (Statement, TdnetDisclosure, XbrlFiling, XbrlJobRun, Stock):
        session.query(model).delete()
    session.add_all([
        Stock(code="72030", name="トヨタ自動車", product_category="011"),
        Stock(code="67580", name="ソニーグループ", product_category="011"),
        Stock(code="92820", name="いちごグリーンインフラ投資法人", product_category="013"),
    ])
    session.commit()
    yield session
    session.close()


def _listed(no: str, code: str = "72030", at: datetime = AT) -> TdnetDisclosure:
    return TdnetDisclosure(
        disclosure_no=no, code=code, disclosed_at=at, title="決算短信", xbrl_name=f"0812{no}", origin="tdnet_list")


def _reported(no: str, code: str = "72030") -> Statement:
    return Statement(disclosure_no=no, code=code, disclosed_date=DAY, disclosed_time="15:30:00",
                     type_of_document="1QFinancialStatements_Consolidated_JP")


def _filing(no: str, **kw) -> XbrlFiling:
    return XbrlFiling(**{
        "code": "72030", "source": "tdnet", "doc_id": f"0812{no}", "disclosure_no": no, "doc_type": "quarterly",
        "submitted_at": AT, "raw_path": "x.zip", "parse_status": "parsed", "parsed_at": UTC_PARSED,
        "normalized_at": UTC_PARSED, "created_at": UTC_PARSED, **kw})


def _add(db, *rows) -> None:
    db.add_all(rows)
    db.commit()


def test_names_days_with_disclosures_we_never_took_in(db):
    _add(db, _listed("20261225000001"), _reported("20261225000001"), _reported("20261225000002", "67580"),
         _listed("20261225000003"), _filing("20261225000003"))
    assert xbrl_gap.missing_lines(xbrl_gap.missing_filings(db, NOW)) == [
        "gap xbrl missing day=2026-12-25 filings=2 unlisted=1 codes=67580,72030"]


def test_ignores_codes_the_fetch_skips_on_purpose(db):
    _add(db, _listed("20261225000001", "78700"), _listed("20261225000002", "92820"), _reported("20261225000003", "78700"))
    assert xbrl_gap.missing_filings(db, NOW) == []


def test_waits_for_the_next_run_after_a_late_disclosure(db):
    late = datetime(2026, 12, 25, 23, 40)
    _add(db, _listed("20261225000001", at=late))
    assert xbrl_gap.missing_filings(db, NOW) == []
    assert len(xbrl_gap.missing_filings(db, late + timedelta(hours=3))) == 1


def test_many_codes_are_shortened(db):
    missing = [xbrl_gap.Missing(str(i), f"{1000 + i}0", DAY, True) for i in range(12)]
    [line] = xbrl_gap.missing_lines(missing)
    assert line.endswith("codes=10000,10010,10020,10030,10040,10050,10060,10070,10080,10090,+2")


def test_stuck_is_what_a_finished_normalize_left_behind(db):
    ran = UTC_PARSED + timedelta(minutes=1)
    _add(db, _filing("20261225000001", normalized_at=None),
         _filing("20261225000002", normalized_at=None, parsed_at=ran + timedelta(minutes=1)),
         _filing("20261225000003"))
    assert xbrl_gap.stuck_filings(db) == []
    _add(db, XbrlJobRun(job_name="normalize", status="success", started_at=ran))
    assert [f.disclosure_no for f in xbrl_gap.stuck_filings(db)] == ["20261225000001"]


def test_empty_is_a_report_without_any_figure(db):
    _add(db, _filing("20261225000001"), _filing("20261225000002", doc_type="other"))
    assert [f.disclosure_no for f in xbrl_gap.empty_reports(db, NOW)] == ["20261225000001"]
