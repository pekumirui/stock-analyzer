from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analyzer" / "agent_forecast"))

import pit_mcp  # noqa: E402


@pytest.fixture
def con() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE daily_prices (code TEXT, date TEXT, close REAL, volume REAL, adj_factor REAL)")
    con.execute("CREATE TABLE topix (date TEXT, close REAL)")
    rows = [
        ("12340", "2026-08-03", 1000.0, 100.0, 1.0),
        ("12340", "2026-08-04", 1100.0, 100.0, 1.0),
        ("12340", "2026-08-05", 560.0, 200.0, 0.5),   # 1:2 の分割の権利落ち
        ("12340", "2026-08-06", 600.0, 200.0, 1.0),
        ("12340", "2026-08-07", 300.0, 400.0, 0.5),   # 締切より後の分割
        ("99990", "2026-08-06", 5.0, 1.0, 1.0),
    ]
    con.executemany("INSERT INTO daily_prices VALUES (?, ?, ?, ?, ?)", rows)
    con.executemany("INSERT INTO topix VALUES (?, ?)", [("2026-08-03", 3000.0), ("2026-08-06", 3100.0)])
    return con


@pytest.mark.parametrize(("as_of", "last"), [
    ("2026-08-06T15:29", "2026-08-05"),   # 引け前の締切は当日の終値を返さない
    ("2026-08-06T15:30", "2026-08-06"),
    ("2026-08-06T16:00", "2026-08-06"),
    ("2026-08-07T09:00", "2026-08-06"),
    ("2026-08-08T00:00", "2026-08-07"),
])
def test_returns_only_closes_settled_before_as_of(con, as_of, last) -> None:
    out = pit_mcp.stock_prices(con, "1234", datetime.fromisoformat(as_of))
    assert out["code"] == "12340"
    assert out["prices"][-1]["date"] == last
    assert all(p["date"] <= last for p in out["prices"])


def test_adjusts_only_splits_effective_by_as_of(con) -> None:
    out = pit_mcp.stock_prices(con, "12340", datetime.fromisoformat("2026-08-06T16:00"))
    assert [(p["date"], p["close"], p["volume"]) for p in out["prices"]] == [
        ("2026-08-03", 500.0, 200), ("2026-08-04", 550.0, 200), ("2026-08-05", 560.0, 200), ("2026-08-06", 600.0, 200),
    ]


def test_joins_topix_and_limits_days(con) -> None:
    out = pit_mcp.stock_prices(con, "12340", datetime.fromisoformat("2026-08-06T16:00"), days=2)
    assert [(p["date"], p["topix"]) for p in out["prices"]] == [("2026-08-05", None), ("2026-08-06", 3100.0)]
    assert pit_mcp.stock_prices(con, "12340", datetime.fromisoformat("2026-08-06T16:00"), days=0)["count"] == 1


class _Module:
    TOOLS: dict = {}
    PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26")
    SERVER_VERSION = "test"


def _listed(locked: pit_mcp.Locked) -> set[str]:
    reply = locked.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return {t["name"] for t in reply["result"]["tools"]}


def test_price_tool_only_listed_and_callable_under_price_condition(con, monkeypatch) -> None:
    monkeypatch.setattr(pit_mcp, "POLICIES", {})
    as_of = datetime.fromisoformat("2026-08-06T15:29")
    plain = pit_mcp.Locked(_Module(), as_of)
    assert _listed(plain) == set()
    _, is_error = plain.call("stock_prices", {"code": "1234"})
    assert is_error
    priced = pit_mcp.Locked(_Module(), as_of, prices=con)
    assert _listed(priced) == {"stock_prices"}
    text, is_error = priced.call("stock_prices", {"code": "1234"})
    assert not is_error and '"2026-08-05"' in text and '"2026-08-06"' not in text


def test_price_call_is_recorded_in_ledger(con, tmp_path) -> None:
    import forecast_db
    ledger = forecast_db.open_db(tmp_path / "forecasts.db")
    ledger.execute("PRAGMA foreign_keys = OFF")
    locked = pit_mcp.Locked(_Module(), datetime.fromisoformat("2026-08-06T15:29"), ledger, "r1", prices=con)
    locked.call("stock_prices", {"code": "1234", "days": 5})
    assert [tuple(r) for r in ledger.execute("SELECT tool, kind, ref_id, sub_ref FROM forecast_reads")] == [
        ("stock_prices", "other", "1234", "days=5")]


def test_price_block_is_cut_like_the_tool(con, tmp_path, monkeypatch) -> None:
    import pit_run
    db = tmp_path / "s.db"
    con.commit()
    con.execute(f"VACUUM INTO '{db}'")
    block = pit_run.price_block(db, "12340", datetime.fromisoformat("2026-08-06T15:29"))
    assert "| 2026-08-05 | 560 |  |" in block and "2026-08-06" not in block
    assert "| 2026-08-03 | 500 | 3000 |" in block
    assert pit_run.price_block(db, "55550", datetime.fromisoformat("2026-08-06T15:29")) == ""
