from __future__ import annotations

from datetime import datetime, timedelta

import pytest

import app.xbrl.jobs as xbrl_jobs
import app.xbrl.normalize as xbrl_normalize
from app.db import SessionLocal, init_db
from app.models import XbrlFiling
from app.xbrl.jobs import run_normalize
from app.xbrl.mappings import apply_mappings

SUBMITTED = datetime(2026, 12, 1, 15, 30)
PARSED = datetime(2026, 12, 1, 6, 32)
DOC_IDS = ("20261201000001", "20261201000002")


@pytest.fixture
def db():
    init_db()
    session = SessionLocal()
    apply_mappings(session)
    session.query(XbrlFiling).delete()
    session.add_all(
        XbrlFiling(
            code="72030", source="tdnet_pdf", doc_id=doc_id, doc_type="forecast_revision", submitted_at=SUBMITTED,
            raw_path=f"tdnet_pdf:{doc_id}", parse_status="parsed", parsed_at=PARSED, created_at=PARSED,
        )
        for doc_id in DOC_IDS
    )
    session.commit()
    yield session
    session.close()


def _fail_on(monkeypatch, module, doc_id: str) -> None:
    real = module.normalize_filing

    def normalize(session, filing, *args, **kwargs):
        if filing.doc_id == doc_id:
            raise RuntimeError("boom")
        return real(session, filing, *args, **kwargs)

    monkeypatch.setattr(module, "normalize_filing", normalize)


def test_filing_without_rows_is_normalized_once(db):
    assert run_normalize(db)["processed"] == len(DOC_IDS)
    assert run_normalize(db)["processed"] == 0


def test_reparsed_filing_without_rows_is_normalized_again(db):
    run_normalize(db)
    filing = db.query(XbrlFiling).filter_by(doc_id=DOC_IDS[0]).one()
    filing.normalized_at = PARSED - timedelta(minutes=1)
    db.commit()
    assert run_normalize(db)["processed"] == 1
    assert run_normalize(db)["processed"] == 0


def test_failed_filing_stays_pending(db, monkeypatch):
    with monkeypatch.context() as patched:
        _fail_on(patched, xbrl_jobs, DOC_IDS[0])
        assert run_normalize(db) == {"processed": 1, "errors": 1, "skipped": 0}
    assert run_normalize(db)["processed"] == 1


def test_filing_not_reached_by_rebuild_stays_pending(db, monkeypatch):
    run_normalize(db)
    with monkeypatch.context() as patched:
        _fail_on(patched, xbrl_normalize, DOC_IDS[1])
        assert run_normalize(db, rebuild=True)["errors"] == 1
    assert run_normalize(db)["processed"] == 1
