import hashlib
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from app.fin_model import migrate_authors
from app.models import FinModel


@pytest.fixture
def legacy(monkeypatch):
    engine = create_engine("sqlite://")
    FinModel.__table__.create(engine)
    source = [(i, f"{i:04}0", "default", 1, "old", f"hash{i}", "2026-01-01 00:00:00") for i in range(1, 9)]
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO fin_models(id,code,model_key,revision,author_ai,doc_hash,saved_at,doc_json)"
            " VALUES (?,?,?,?,?,?,?,'{}')", source,
        )
    monkeypatch.setattr(migrate_authors, "SOURCE_DIGEST", hashlib.sha256(json.dumps(source[:7]).encode()).hexdigest())
    return engine


def snapshot(engine):
    with engine.connect() as conn:
        return conn.exec_driver_sql("SELECT * FROM fin_models ORDER BY id").all()


def test_migration_is_scoped_and_idempotent(legacy):
    before = snapshot(legacy)
    assert migrate_authors.migrate_model_authors(legacy)
    after = snapshot(legacy)
    assert [r.id for r in after] == [1, 3, 4, 5, 6, 7, 8]
    assert [r.model_key for r in after[:-1]] == [
        "Claude Fable 5.2", "Claude Sonnet 5.5", "Gemini Neon", "GPT Astra 6.2", "Claude Fable 5.2", "Gemini Neon",
    ]
    assert after[-1] == before[-1]
    for row in after[:-1]:
        old = before[row.id - 1]
        assert (row.doc_json, row.doc_hash, row.saved_at, row.code) == (old.doc_json, old.doc_hash, old.saved_at, old.code)
        assert row.revision == 1
        assert row.model_key == row.author_ai == " ".join(filter(None, (row.ai_vendor, row.ai_model, row.ai_version)))
    assert not migrate_authors.migrate_model_authors(legacy)
    assert snapshot(legacy) == after


def test_migration_skips_unrecognized_records(legacy):
    with legacy.begin() as conn:
        conn.exec_driver_sql("UPDATE fin_models SET doc_hash='different' WHERE id=2")
    before = snapshot(legacy)
    assert not migrate_authors.migrate_model_authors(legacy)
    assert snapshot(legacy) == before


def test_series_collision_rolls_back_every_change(legacy):
    with legacy.begin() as conn:
        conn.exec_driver_sql("UPDATE fin_models SET code='00070', model_key='Gemini Neon' WHERE id=8")
    before = snapshot(legacy)
    with pytest.raises(IntegrityError):
        migrate_authors.migrate_model_authors(legacy)
    assert snapshot(legacy) == before
