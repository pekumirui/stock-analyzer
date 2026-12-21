from __future__ import annotations

import types
from datetime import datetime

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.models import EdinetArchive
from tools.schema import state_check

APP_FILE = str(state_check.ROOT / "app" / "state_check_probe.py")
DOC = "S100PROB"


def _from_app(fn):
    return types.FunctionType(fn.__code__.replace(co_filename=APP_FILE), fn.__globals__, fn.__name__)


@_from_app
def _orm_set(db, status):
    db.get(EdinetArchive, (DOC, 1)).status = status
    db.commit()


@_from_app
def _sql_set(db, status):
    db.execute(text("UPDATE edinet_archives SET status = :s WHERE doc_id = :d"), {"s": status, "d": DOC})
    db.commit()


@_from_app
def _orm_delete(db):
    db.delete(db.get(EdinetArchive, (DOC, 1)))
    db.commit()


@pytest.fixture
def db():
    with SessionLocal() as s:
        s.query(EdinetArchive).filter_by(doc_id=DOC).delete()
        s.add(EdinetArchive(doc_id=DOC, file_type=1, rel_path="x.zip", status="saved", saved_at=datetime(2026, 1, 5)))
        s.commit()
        yield s


def _caught() -> list[str]:
    found = state_check.drain()
    assert all("（app/state_check_probe.py:" in f for f in found), found
    return [f.split("（")[0] for f in found]


@pytest.mark.parametrize("write", [_orm_set, _sql_set], ids=["orm", "sql"])
def test_code_writing_an_undeclared_transition_is_caught(db, write):
    write(db, "gone")
    assert _caught() == ["edinet_archives.status saved → gone"]


def test_code_deleting_a_row_is_an_arrow_to_start(db):
    _orm_delete(db)
    assert _caught() == ["edinet_archives.status saved → [*]"]


def test_declared_transitions_and_test_arrangements_pass(db):
    db.get(EdinetArchive, (DOC, 1)).status = "gone"
    db.commit()
    _sql_set(db, "saved")
    assert _caught() == []


TOB = "PROBETOB"


@_from_app
def _set_opinion(db, opinion):
    db.execute(text("UPDATE edinet_tender_offers SET opinion = :o WHERE tender_offer_id = :t"), {"o": opinion, "t": TOB})
    db.commit()


def test_code_rewriting_an_enum_column_with_no_declaration_is_caught(db):
    assert ("edinet_tender_offers", "opinion") in {(t, c) for t, cols in state_check.UNDECLARED.items() for c in cols}
    db.execute(text("DELETE FROM edinet_tender_offers WHERE tender_offer_id = :t"), {"t": TOB})
    db.execute(text("INSERT INTO edinet_tender_offers (tender_offer_id, is_issuer, status, opinion, updated_at) "
                    "VALUES (:t, 0, 'open', 'support', '2026-01-05 00:00:00')"), {"t": TOB})
    db.commit()
    _set_opinion(db, "support")
    assert _caught() == []
    _set_opinion(db, "oppose")
    assert _caught() == ["edinet_tender_offers.opinion support → oppose"]
