from __future__ import annotations

from datetime import datetime

from sqlalchemy import text

from app.db import SessionLocal, engine
from app.models import XbrlFiling

AT = datetime(2026, 5, 1, 15)
ROWS = (
    ("tdnet", "081220260501500001", "20260501500001"),
    ("tdnet", "091220260501500002", "20260501500002"),
    ("tdnet_pdf", "20260501500003", "20260501500003"),
    ("edinet", "S100ABCD", None),
)


def _numbers() -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT doc_id, disclosure_no FROM xbrl_filings")).all())


def test_written_filings_carry_their_disclosure_no() -> None:
    db = SessionLocal()
    try:
        db.query(XbrlFiling).delete()
        for source, doc_id, _ in ROWS:
            db.add(XbrlFiling(code="10000", source=source, doc_id=doc_id, raw_path=doc_id,
                              submitted_at=AT, created_at=AT))
        db.commit()
    finally:
        db.close()
    assert _numbers() == {doc_id: no for _, doc_id, no in ROWS}
