from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest
from sqlalchemy import update

from app import config
from app.literature import db
from tests.literature.world import World


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    monkeypatch.setenv("LITERATURE_DB", str(tmp_path / "lit" / "literature.db"))
    monkeypatch.setattr(config, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(config, "OPENALEX_API_KEY", "oa-secret")
    return World()


@pytest.fixture
def next_day(engine) -> Callable[[], None]:
    def turn() -> None:
        with db.writing(engine) as conn:
            conn.execute(update(db.WorkRow).values(updated_at=db.now_jst() - timedelta(days=1)))

    return turn


@pytest.fixture
def engine(world):
    made = db.open_engine()
    yield made
    made.dispose()
