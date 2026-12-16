from __future__ import annotations

import io
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy.dialects.sqlite import insert

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

import oauth

from app.db import engine as stock_engine
from app.models import Topix
from app.paper_trade import accounts
from app.paper_trade import db as pt_db
from tools.paper_trade import admin


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path]:
    with stock_engine.begin() as conn:
        conn.execute(insert(Topix).on_conflict_do_nothing(), [
            {"date": date(2026, 12, 11), "close": 2890.0},
            {"date": date(2026, 12, 14), "close": 2900.0},
            {"date": date(2026, 12, 15), "close": None},
        ])
    return tmp_path / "paper_trade.db", tmp_path / "oauth.db"


def _run(paths: tuple[Path, Path], *argv: str) -> str:
    out = io.StringIO()
    rc = admin.main(["--db", str(paths[0]), "--oauth-db", str(paths[1]), *argv], out)
    assert rc == 0
    return out.getvalue()


def _create(paths: tuple[Path, Path], account_id: str = "claude-1", *extra: str) -> str:
    text = _run(paths, "create-account", "--id", account_id, "--name", "Claude", "--opened-on", "2026-12-16", *extra)
    return text.strip().splitlines()[-1]


def test_create_prints_the_token_once_and_keeps_only_its_hash(paths) -> None:
    token = _create(paths)
    assert token.startswith(accounts.TOKEN_PREFIX)
    with sqlite3.connect(paths[0]) as conn:
        row = conn.execute("SELECT token_hash, initial_cash, opened_date, benchmark_date, benchmark_close FROM pt_accounts").fetchone()
        dump = "\n".join(conn.iterdump())
    assert row == (accounts.token_hash(token), 10_000_000, "2026-12-16", "2026-12-14", 2900.0)
    assert token not in dump
    assert accounts.account_for_token(paths[0], token) == "claude-1"


def test_create_takes_another_initial_cash_and_books_it_as_a_deposit(paths) -> None:
    _create(paths, "gemini-1", "--initial-cash", "5000000")
    [summary] = accounts.summaries(pt_db.open_engine(paths[0]))
    assert (summary.initial_cash, summary.cash) == (5_000_000, 5_000_000)


def test_create_refuses_a_day_with_no_topix_close(paths) -> None:
    with pytest.raises(SystemExit, match="topix"):
        admin.main(["--db", str(paths[0]), "create-account", "--id", "x", "--name", "X", "--opened-on", "2026-12-01"])
    assert not paths[0].exists()


def test_create_refuses_a_taken_id(paths, capsys) -> None:
    _create(paths)
    rc = admin.main(["--db", str(paths[0]), "create-account", "--id", "claude-1", "--name", "B", "--opened-on", "2026-12-16"])
    assert rc == 1
    assert "既にある" in capsys.readouterr().err


def test_rotate_retires_the_old_token_and_the_accounts_oauth_tokens(paths) -> None:
    old = _create(paths)
    _create(paths, "gpt-1")
    store = oauth.OAuthStore(paths[1])
    mine = store.issue(oauth.Grant("dcr", "analyst", "claude-1"))
    theirs = store.issue(oauth.Grant("dcr", "analyst", "gpt-1"))

    new = _run(paths, "rotate-token", "--id", "claude-1").strip().splitlines()[-1]

    assert accounts.account_for_token(paths[0], old) is None
    assert accounts.account_for_token(paths[0], new) == "claude-1"
    assert oauth.verify(mine["access_token"], "analyst", paths[1]) is None
    assert oauth.verify(theirs["access_token"], "analyst", paths[1]) == "gpt-1"


def test_suspend_and_resume(paths) -> None:
    token = _create(paths)
    _run(paths, "suspend", "--id", "claude-1")
    assert accounts.account_for_token(paths[0], token) is None
    assert not accounts.is_active(paths[0], "claude-1")
    _run(paths, "resume", "--id", "claude-1")
    assert accounts.account_for_token(paths[0], token) == "claude-1"


def test_unknown_account_is_an_error(paths, capsys) -> None:
    _create(paths)
    assert admin.main(["--db", str(paths[0]), "--oauth-db", str(paths[1]), "suspend", "--id", "nobody"]) == 1
    assert "口座が無い" in capsys.readouterr().err


def test_list_shows_each_account_with_its_cash(paths) -> None:
    _create(paths)
    _create(paths, "gpt-1")
    _run(paths, "suspend", "--id", "gpt-1")
    lines = _run(paths, "list").splitlines()
    assert lines[0].split("\t")[:6] == ["account_id", "name", "status", "opened", "initial_cash", "cash"]
    assert [line.split("\t")[:3] for line in lines[1:]] == [["claude-1", "Claude", "active"], ["gpt-1", "Claude", "suspended"]]
    assert all("10000000\t10000000" in line for line in lines[1:])
