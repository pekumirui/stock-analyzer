from __future__ import annotations

import multiprocessing
import re
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from threading import Barrier

import pytest
from sqlalchemy import event, insert
from sqlalchemy.engine import Engine

from app.paper_trade import accounts
from app.paper_trade import db as pt

T = "2026-12-1{} {}.000000".format
ROWS_V0 = {
    "pt_accounts": [
        ("a1", "A", "a" * 64, "active", 10_000_000, 5.0, 0.1, "2026-12-14", "2026-12-14", 2900.5, T(4, "08:00:00"), T(4, "08:00:00")),
        ("a2", "B", "b" * 64, "suspended", 5_000_000, 0.0, 1.0, "2026-12-15", "2026-12-15", 2910.0, T(5, "08:00:00"), T(5, "09:00:00")),
    ],
    "pt_orders": [
        (1, "a1", "72030", "cash", "buy", "limit", 300, 2990.5, "決算", T(5, "08:00:00"), "2026-12-15", T(5, "09:00:00"),
         T(5, "08:59:59"), 897_598, "filled", 300, 2985.123456789, T(5, "15:30:00")),
        (2, "a1", "67580", "cash", "buy", "market", 500, None, "需給", T(5, "10:00:30"), "2026-12-15", T(5, "10:01:00"),
         None, 7_000_000, "expired", 200, 13_000.1, T(5, "15:30:00")),
        (3, "a1", "72030", "cash", "sell", "limit", 100, 3100.0, "利確", T(5, "16:00:00"), "2026-12-16", T(6, "09:00:00"),
         T(6, "08:59:59"), 0, "expired", 0, None, T(6, "15:30:00")),
        (4, "a2", "72030", "cash", "buy", "market", 100, None, "x", T(6, "08:00:00"), "2026-12-16", T(6, "09:00:00"),
         T(6, "08:59:59"), 350_000, "cancelled", 0, None, T(6, "08:30:00")),
        (5, "a2", "262A0", "cash", "buy", "market", 100, None, "x", T(6, "08:00:00"), "2026-12-16", T(6, "09:00:00"),
         T(6, "08:59:59"), 350_000, "pending_data", 0, None, None),
        (9, "a1", "72030", "cash", "sell", "market", 100, None, "x", T(6, "16:00:00"), "2026-12-17", T(7, "09:00:00"),
         T(7, "08:59:59"), 0, "open", 0, None, None),
    ],
    "pt_positions": [("a1", "72030", "cash", 300, 2986, "2026-12-15"), ("a1", "67580", "cash", 200, 13_001, "2026-12-15")],
    "pt_tax_years": [("a1", 2026, -12_345, 1_400, 0), ("a2", 2026, 0, 0, 0)],
    "pt_dividend_rights": [
        ("a1", "72030", "cash", "2026-12-31", "2026-12-29", 300, None, None, None),
        ("a1", "67580", "cash", "2026-09-30", "2026-09-28", 200, 7.0, 1_400, "2026-12-15"),
    ],
    "pt_corporate_actions": [
        (1, "a1", "72030", "cash", "split", "2026-12-15", 0.5, None, 150, 300, 5971, 2986, None, T(5, "09:00:00")),
        (4, "a1", "99990", "cash", "liquidation", "2026-12-16", None, 1200.5, 100, 0, 900, 0, "TOB", T(6, "18:00:00")),
    ],
    "pt_daily_nav": [
        ("a1", "2026-12-15", 6_000_000, 3_900_000, 9_900_000, 2910.0, -0.01, 0.003, -0.013, 0.01),
        ("a1", "2026-12-16", 6_120_050, 3_900_000, 10_020_050, 2911.0, 0.002, 0.0036, -0.0016, 0.01),
    ],
    "pt_reads": [(1, "a1", T(5, "10:00:00"), "stock_find", '{"q": "x"}', 0, 1234), (2, "a2", T(5, "10:00:01"), "corpus_read", "{}", 1, 0)],
    "pt_fills": [
        (1, 1, T(5, "09:01:00"), 200, 2983.0, 2984.4915), (2, 1, T(5, "09:02:00"), 100, 2985.0, 2986.4925),
        (7, 2, T(5, "10:05:00"), 200, 12_990.0, 12_996.495),
    ],
    "pt_cash_ledger": [
        (1, "a1", T(4, "08:00:00"), "deposit", 10_000_000, None, None, None, "初期資金"),
        (2, "a2", T(5, "08:00:00"), "deposit", 5_000_000, None, None, None, "初期資金"),
        (3, "a1", T(5, "15:30:00"), "buy", -895_537, "72030", "cash", 1, None),
        (4, "a1", T(5, "15:30:00"), "dividend", 1_400, "67580", "cash", None, "2026-09-30 期末"),
        (5, "a1", T(5, "15:30:00"), "tax_withheld", -284, "67580", "cash", None, "2026 年の特定口座の損益通算"),
        (6, "a1", T(6, "15:30:00"), "cash_in_lieu", 500, "72030", "cash", None, None),
        (8, "a1", T(6, "18:00:00"), "liquidation", 120_050, "99990", "cash", None, "TOB"),
        (11, "a1", T(6, "18:00:00"), "tax_refund", 284, "99990", "cash", None, None),
    ],
}


ADDED_IN_V1 = {"pt_orders": (0, 0, None, "agent", None), "pt_daily_nav": (0, 0, 0, None, 0)}
MORE_IN_V1 = {
    "pt_orders": [
        (10, "a1", "67580", "margin_short", "sell", "market", 200, None, "割高", T(7, "08:00:00"), "2026-12-17", T(7, "09:00:00"),
         T(7, "08:59:59"), 0, "filled", 200, 12_990.0, T(7, "15:30:00"), 1_300_000, 520_000, 0.5, "agent", None),
        (11, "a1", "72030", "margin_long", "buy", "limit", 300, 3000.0, "決算", T(7, "10:00:00"), "2026-12-17", T(7, "10:01:00"),
         None, 0, "expired", 200, 2999.0, T(7, "15:30:00"), 270_135, 0, 0.3, "agent", "拘束した保証金で建てられる 200 株に減らした"),
        (12, "a1", "72030", "margin_long", "sell", "market", 200, None, "追証", T(7, "15:30:00"), "2026-12-18", T(8, "09:00:00"),
         None, 0, "open", 0, None, None, 0, 0, None, "margin_call", None),
    ],
    "pt_daily_nav": [("a1", "2026-12-17", 6_100_000, 3_900_000, 9_999_000, 2912.0, -0.0001, 0.004, -0.0041, 0.02, -1_000, 600_000, 2_598_000, 0.19, 1)],
    "pt_dividend_rights": [("a1", "72030", "margin_long", "2026-12-31", "2026-12-29", 200, 5.0, 846, "2026-12-17")],
    "pt_corporate_actions": [(5, "a1", "72030", "margin_long", "split", "2026-12-17", 0.5, None, 100, 200, 6000, 3000, "端数 0.5 株", T(7, "09:00:00"))],
    "pt_cash_ledger": [
        (12, "a1", T(7, "15:30:00"), "margin_settlement", -500, "72030", "margin_long", 11, None),
        (13, "a1", T(7, "15:30:00"), "margin_interest", -46, "72030", "margin_long", 11, None),
        (14, "a1", T(7, "15:30:00"), "lending_premium", 30, "72030", "margin_long", 11, None),
        (15, "a1", T(7, "15:30:00"), "stock_loan", -7, "67580", "margin_short", 10, None),
        (16, "a1", T(7, "15:30:00"), "dividend_adjustment", 846, "72030", "margin_long", None, None),
    ],
    "pt_margin_lots": [
        (3, "a1", "67580", "margin_short", 10, "2026-12-17", "2027-06-17", 200, 2_598_000, 1_299_000, 519_600, -400, "2026-12-17"),
        (4, "a1", "72030", "margin_long", 11, "2026-12-17", "2027-06-17", 200, 599_800, 179_940, 0, 0, None),
    ],
}
ROWS_V1 = {table: [row + ADDED_IN_V1.get(table, ()) for row in ROWS_V0.get(table, [])] + MORE_IN_V1.get(table, [])
           for table in (*ROWS_V0, "pt_margin_lots")}
ROWS = {0: ROWS_V0, 1: ROWS_V1}
BLANK = {"reserved_margin": 0, "reserved_margin_cash": 0, "margin_rate": None, "origin": "agent", "closed_reason": None, "lot_id": None,
         "margin_pnl": 0, "margin_long_value": 0, "margin_short_value": 0, "maintenance_ratio": None, "margin_call": 0}


def _sample(path: Path, version: int) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(Path(__file__).with_name(f"schema_v{version}.sql").read_text(encoding="utf-8"))
        for table, rows in ROWS[version].items():
            conn.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)
    conn.close()
    return path


@pytest.fixture(scope="module", params=sorted(ROWS))
def version(request) -> int:
    return request.param


@pytest.fixture(scope="module")
def sample(version: int, tmp_path_factory) -> Path:
    return _sample(tmp_path_factory.mktemp(f"v{version}") / "paper_trade.db", version)


@pytest.fixture
def old(sample: Path, tmp_path: Path) -> Path:
    return Path(shutil.copy(sample, tmp_path / "paper_trade.db"))


def _query(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _columns(path: Path, table: str) -> list[str]:
    return [r[1] for r in _query(path, f"PRAGMA table_info({table})")]


def _everything(path: Path) -> tuple[list[str], tuple]:
    conn = sqlite3.connect(path)
    try:
        return sorted(conn.iterdump()), conn.execute("PRAGMA user_version").fetchone()
    finally:
        conn.close()


def _schema(path: Path) -> dict[str, str]:
    return {name: re.sub(r"\s+", " ", sql.replace('"', "")) for name, sql in
            _query(path, "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")}


def test_the_sample_covers_every_old_table_and_every_order_state(old, version) -> None:
    assert _query(old, "PRAGMA user_version") == [(version,)]
    assert set(ROWS[version]) == {n for (n,) in _query(old, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {r[14] for r in ROWS[version]["pt_orders"]} == set(pt.ORDER_STATES)


def test_every_old_row_survives_and_new_columns_start_empty(old, version) -> None:
    pt.open_engine(old)
    for table, rows in ROWS[version].items():
        columns = _columns(old, table)
        width = len(rows[0])
        assert _query(old, f"SELECT {', '.join(columns[:width])} FROM {table} ORDER BY rowid") == rows, table
        added = columns[width:]
        if added:
            assert set(_query(old, f"SELECT {', '.join(added)} FROM {table}")) == {tuple(BLANK[c] for c in added)}
    for table in {"pt_margin_lots", "pt_deliveries"} - set(ROWS[version]):
        assert _query(old, f"SELECT COUNT(*) FROM {table}") == [(0,)]
    assert _query(old, "PRAGMA user_version") == [(pt.SCHEMA_VERSION,)]
    assert _query(old, "PRAGMA integrity_check") == [("ok",)]


def test_an_upgraded_db_has_the_same_schema_as_a_new_one(old, tmp_path) -> None:
    pt.open_engine(old)
    pt.open_engine(tmp_path / "new.db")
    assert _schema(old) == _schema(tmp_path / "new.db")


def test_the_upgraded_ledger_is_append_only_and_numbering_continues(old, version) -> None:
    engine = pt.open_engine(old)
    for sql in ("UPDATE pt_cash_ledger SET amount = 1", "DELETE FROM pt_cash_ledger"):
        with pytest.raises(sqlite3.IntegrityError, match="足すだけ"):
            _query(old, sql)
    with engine.begin() as conn:
        order = conn.execute(insert(pt.Order).values(
            account_id="a1", code="72030", trade_type="margin_short", side="sell", order_type="market", qty=100, reason="x",
            received_at=datetime(2026, 12, 17, 8), session_date=date(2026, 12, 17), start_at=datetime(2026, 12, 17, 9),
            reserved_margin=100_000, margin_rate=0.3)).inserted_primary_key[0]
        entry = conn.execute(insert(pt.CashEntry).values(
            account_id="a1", booked_at=datetime(2026, 12, 17, 15, 30), kind="margin_settlement", amount=-5, code="72030",
            trade_type="margin_short", order_id=order)).inserted_primary_key[0]
        fill = conn.execute(insert(pt.Fill).values(order_id=order, bar_time=datetime(2026, 12, 17, 9), qty=100, base_price=1.0,
                                                   price=1.0)).inserted_primary_key[0]
    assert (order, entry, fill) == tuple(max(row[0] for row in ROWS[version][t]) + 1 for t in ("pt_orders", "pt_cash_ledger", "pt_fills"))


def test_opening_again_changes_nothing(old) -> None:
    pt.open_engine(old)
    once = _everything(old)
    pt.open_engine.cache_clear()
    pt.open_engine(old)
    assert _everything(old) == once


class Crash(Exception):
    pass


def _statements(path: Path, crash_at: int | None = None) -> int:
    seen = 0

    def count(*_args) -> None:
        nonlocal seen
        seen += 1
        if seen == crash_at:
            raise Crash

    event.listen(Engine, "before_cursor_execute", count)
    try:
        pt.open_engine(path)
    finally:
        event.remove(Engine, "before_cursor_execute", count)
    return seen


def test_a_crash_at_any_statement_leaves_the_old_db_and_the_next_open_finishes(sample, tmp_path) -> None:
    total = _statements(Path(shutil.copy(sample, tmp_path / "count.db")))
    want = _everything(tmp_path / "count.db")
    before = _everything(sample)
    assert total > 30
    for n in range(1, total + 1):
        path = Path(shutil.copy(sample, tmp_path / f"{n}.db"))
        with pytest.raises(Crash):
            _statements(path, crash_at=n)
        assert _everything(path) == before, n
        pt.open_engine(path)
        assert _everything(path) == want, n
        path.unlink()


@pytest.mark.parametrize("damage", ["DELETE FROM {0} WHERE rowid = 1", "UPDATE {0} SET reason = '別' WHERE rowid = 1"])
def test_a_copy_that_differs_from_the_original_is_refused(old, damage) -> None:
    before = _everything(old)

    def spoil(conn, _cursor, statement, *_args) -> None:
        if statement.startswith("SELECT COUNT(*) FROM (SELECT order_id"):
            conn.connection.driver_connection.execute(damage.format(f"pt_orders_v{pt.SCHEMA_VERSION}"))

    event.listen(Engine, "before_cursor_execute", spoil)
    try:
        with pytest.raises(RuntimeError, match="pt_orders"):
            pt.open_engine(old)
    finally:
        event.remove(Engine, "before_cursor_execute", spoil)
    assert _everything(old) == before


def _open(path: str, barrier, queue) -> None:
    barrier.wait()
    try:
        summary = [(a.account_id, a.cash) for a in accounts.summaries(pt.open_engine(Path(path)))]
        queue.put(summary)
    except Exception as exc:
        queue.put(repr(exc))


@pytest.mark.parametrize("fresh", [False, True])
def test_processes_opening_together_upgrade_once(sample, tmp_path, fresh) -> None:
    alone, shared = tmp_path / "alone.db", tmp_path / "shared.db"
    if not fresh:
        shutil.copy(sample, alone)
        shutil.copy(sample, shared)
    pt.open_engine(alone)
    ctx = multiprocessing.get_context("spawn")
    barrier, queue = ctx.Barrier(4), ctx.Queue()
    workers = [ctx.Process(target=_open, args=(str(shared), barrier, queue)) for _ in range(4)]
    for w in workers:
        w.start()
    got = [queue.get(timeout=90) for _ in workers]
    for w in workers:
        w.join(30)
    assert got == [[(a.account_id, a.cash) for a in accounts.summaries(pt.open_engine(alone))]] * 4
    assert _everything(shared) == _everything(alone)
    assert _query(shared, "PRAGMA schema_version") == _query(alone, "PRAGMA schema_version")


def test_connections_racing_to_create_the_db_all_succeed(tmp_path) -> None:
    together = Barrier(4)

    def opened(path: Path) -> str:
        together.wait()
        with pt.open_engine.__wrapped__(path).connect() as conn:
            return conn.exec_driver_sql("PRAGMA journal_mode").scalar_one()

    with ThreadPoolExecutor(4) as pool:
        for n in range(20):
            assert list(pool.map(opened, [tmp_path / f"{n}.db"] * 4)) == ["wal"] * 4
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(f"{n}.db" for n in range(20))
