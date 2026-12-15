from __future__ import annotations

from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

from sqlalchemy import event, text

from app.db import SessionLocal, engine, ensure_indexes
from app.market.analytics import attach_standards
from app.models import XbrlFiling

COVER = "idx_xbrl_filings_standard_disclosure_cover"


def _seed() -> list[SimpleNamespace]:
    db = SessionLocal()
    stmts = []
    try:
        at = datetime.combine(date(2025, 5, 1), time(15))
        for i in range(30):
            code = f"{1000 + i}0"
            for j, (std, fye) in enumerate((("JPGAAP", date(2024, 3, 31)), ("IFRS", date(2025, 3, 31)))):
                no = f"2025050{j}{i:06d}"[:14]
                db.add(XbrlFiling(code=code, source="tdnet", doc_id=f"081220{no}", doc_type="annual", period_type="FY",
                                  fiscal_year_end=fye, submitted_at=at + timedelta(days=j), accounting_standard=std,
                                  raw_path=f"{code}-{j}", parse_status="parsed", created_at=at))
                stmts.append(SimpleNamespace(code=code, disclosure_no=no, period_end=fye,
                                             type_of_document="FYFinancialStatements_Consolidated_JP"))
        db.commit()
        db.execute(text("ANALYZE"))
        db.commit()
    finally:
        db.close()
    return stmts


def test_standards_follow_the_matching_filing_through_the_covering_index() -> None:
    stmts = _seed()
    ensure_indexes()
    seen: list[tuple[str, tuple]] = []

    def capture(conn, cursor, statement, params, context, executemany):
        if "FROM xbrl_filings" in statement:
            seen.append((statement, params))

    event.listen(engine, "before_cursor_execute", capture)
    db = SessionLocal()
    try:
        attach_standards(db, stmts)
        plan = "\n".join(r[-1] for r in db.connection().exec_driver_sql(
            "EXPLAIN QUERY PLAN " + seen[0][0], seen[0][1]).fetchall())
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        db.close()

    assert [s.xbrl_standard for s in stmts[:2]] == ["JPGAAP", "IFRS"]
    filing_lines = [ln for ln in plan.splitlines() if "xbrl_filings" in ln]
    assert filing_lines and all(f"COVERING INDEX {COVER}" in ln for ln in filing_lines), plan
