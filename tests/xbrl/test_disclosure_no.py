from __future__ import annotations

import importlib.util
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect, text

from app.db import SessionLocal, engine
from app.models import XbrlFiling

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 5, 1, 15)
ROWS = (
    ("tdnet", "081220260501500001", "20260501500001"),
    ("tdnet", "091220260501500002", "20260501500002"),
    ("tdnet_pdf", "20260501500003", "20260501500003"),
    ("edinet", "S100ABCD", None),
)


def _migrate():
    spec = importlib.util.spec_from_file_location("migrate_job", ROOT / "jobs" / "migrate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


def test_deploy_migration_fills_disclosure_no_on_a_db_without_the_column() -> None:
    test_written_filings_carry_their_disclosure_no()
    with engine.begin() as conn:
        for (name,) in conn.execute(text(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'xbrl_filings' "
            "AND sql LIKE '%disclosure_no%'"
        )).all():
            conn.execute(text(f'DROP INDEX "{name}"'))
        conn.execute(text("ALTER TABLE xbrl_filings DROP COLUMN disclosure_no"))

    _migrate().migrate_once()

    assert _numbers() == {doc_id: no for _, doc_id, no in ROWS}
    have = {i["name"] for i in inspect(engine).get_indexes("xbrl_filings")}
    want = {i.name for i in XbrlFiling.__table__.indexes if "disclosure_no" in i.columns}
    assert want and want <= have
