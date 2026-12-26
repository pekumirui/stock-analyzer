from __future__ import annotations

import gzip
import io
import sqlite3
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

import oauth

from app.literature import db as literature_db
from app.offsite_settings import OffsiteSettings
from app.paper_trade import db as paper_db
from jobs.ops.backup_db import CmdResult, backup_name, list_generations, main, prune_offsite, side_db_paths


def _make_db(path: Path, name: str) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE items (name TEXT)")
        conn.execute("INSERT INTO items VALUES (?)", (name,))


def test_side_dbs_default_to_where_their_owners_put_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PAPER_TRADE_DB", "MCP_OAUTH_DB", "LITERATURE_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path / "share"))
    assert side_db_paths({"SHARE_ROOT": str(tmp_path / "share")}, tmp_path) == [
        ("paper_trade", paper_db.db_path(tmp_path)), ("oauth", oauth.db_path(tmp_path)), ("literature", literature_db.db_path()),
    ]
    moved = {name: str(tmp_path / f"{stem}.db") for stem, name in (
        ("paper_trade", "PAPER_TRADE_DB"), ("oauth", "MCP_OAUTH_DB"), ("literature", "LITERATURE_DB"))}
    assert side_db_paths(moved, tmp_path) == [(stem, tmp_path / f"{stem}.db") for stem in ("paper_trade", "oauth", "literature")]


def test_main_backs_up_the_side_dbs_under_their_own_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stock, paper, dest = tmp_path / "stock.db", tmp_path / "paper_trade.db", tmp_path / "backups"
    _make_db(stock, "stock")
    _make_db(paper, "paper")
    monkeypatch.setenv("PAPER_TRADE_DB", str(paper))
    monkeypatch.setenv("MCP_OAUTH_DB", str(tmp_path / "missing-oauth.db"))
    monkeypatch.setenv("LITERATURE_DB", str(tmp_path / "missing-literature.db"))
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = main(["--db", str(stock), "--dest", str(dest), "--no-offsite"])
    assert rc == 0, buf.getvalue()
    names = sorted(p.name for p in (dest / "daily").iterdir())
    assert [n.rsplit("-", 3)[0] for n in names] == ["paper_trade", "stock"]
    assert "backup_db skip oauth" in buf.getvalue()
    with gzip.open(dest / "daily" / names[0]) as fh:
        (tmp_path / "restored.db").write_bytes(fh.read())
    with sqlite3.connect(tmp_path / "restored.db") as conn:
        assert conn.execute("SELECT name FROM items").fetchall() == [("paper",)]
    assert list_generations(dest / "daily") == [dest / "daily" / names[1]]


def test_a_failing_stock_backup_still_backs_up_the_side_dbs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paper, dest = tmp_path / "paper_trade.db", tmp_path / "backups"
    _make_db(paper, "paper")
    monkeypatch.setenv("PAPER_TRADE_DB", str(paper))
    monkeypatch.setenv("MCP_OAUTH_DB", str(tmp_path / "missing-oauth.db"))
    monkeypatch.setenv("LITERATURE_DB", str(tmp_path / "missing-literature.db"))
    with redirect_stdout(io.StringIO()):
        assert main(["--db", str(tmp_path / "no.db"), "--dest", str(dest), "--no-offsite"]) == 1
    assert [p.name.rsplit("-", 3)[0] for p in (dest / "daily").iterdir()] == ["paper_trade"]


def test_prune_keeps_each_stem_apart() -> None:
    settings = OffsiteSettings(remote="r", root="b")
    listed = [backup_name(f"2026-10-0{n}", stem) for n in (1, 2, 3) for stem in ("stock", "paper_trade")]
    deleted: list[str] = []

    def fake_run(argv: list[str], timeout: float) -> CmdResult:
        if argv[0] == "lsf":
            return CmdResult(0, "\n".join(listed), "")
        deleted.append(argv[1].rsplit("/", 1)[1])
        return CmdResult(0, "", "")

    assert prune_offsite("daily", 2, settings, fake_run, stem="paper_trade") == [backup_name("2026-10-01", "paper_trade")]
    assert deleted == [backup_name("2026-10-01", "paper_trade")]
