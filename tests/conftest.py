from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pytest_plugins = ["tools.dataflow.plugin", "tools.ci.shard", "tools.schema.state_check"]

DB_PATH = Path(tempfile.mkdtemp(prefix="stock-analyzer-pytest-")) / "stock.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"
os.environ["XBRL_TAXONOMY_DOWNLOAD"] = "0"


@pytest.fixture(autouse=True, scope="module")
def _fresh_db_per_file():
    from app.db import engine, init_db
    from app.xbrl.parser import reset_taxonomy_caches

    engine.dispose()
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(f"{DB_PATH}{suffix}").unlink(missing_ok=True)
    reset_taxonomy_caches()
    init_db()
    yield


@pytest.fixture(autouse=True)
def _edinet_archive_dir(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("EDINET_ARCHIVE_DIR", str(tmp_path_factory.mktemp("edinet-archive")))


@pytest.fixture(autouse=True, scope="session")
def _no_standard_labels():
    from app.xbrl import three_statements

    patch = pytest.MonkeyPatch()
    patch.setattr(three_statements, "_standard_book", three_statements.StandardBook)
    yield
    patch.undo()


@pytest.fixture
def tmp(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def c():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)
