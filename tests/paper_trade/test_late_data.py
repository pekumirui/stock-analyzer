from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Barrier

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))

from alert_patterns import should_page

from app.paper_trade import orders, settlement
from tests.paper_trade.conftest import SESSIONS, World, jst

A, B, UNRELATED = "72030", "67580", "99990"
D0, D1, D2, D3, D4 = SESSIONS[2:7]


def _world(root, close: float = 1000.0, regulations: bool = True) -> World:
    w = World(root)
    for code in (A, B):
        w.stock_row(code)
        w.margin_type(code, "貸借")
        w.prices(code, close)
    for d in SESSIONS:
        w.fees(d)
        if regulations:
            w.alert(UNRELATED, d, "002")
    return w


def _place(w: World, trade_type: str, side: str, qty: int, when, limit: float | None = None, code: str = A) -> int:
    req = orders.OrderRequest(code, side, qty, "market" if limit is None else "limit", limit, "検証", trade_type)
    return orders.place(w.paper, w.market, "a1", req, when)["order_id"]


def _settle(w: World, day: date) -> settlement.Outcome:
    return settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log)


def test_the_cash_an_opening_may_use_does_not_depend_on_when_the_bars_arrive(tmp_path) -> None:
    dumps = []
    for late in (False, True):
        w = _world(tmp_path / str(late))
        w.account(cash=1_000_000)
        w.hold("a1", B, 3_000)
        opening = _place(w, "margin_long", "buy", 1_000, jst(D0, "08:00"))
        _place(w, "cash", "buy", 1_000, jst(D0, "08:01"), limit=900.0, code=B)
        w.alert(A, D0, "004", 1)
        w.bars(B, D0, [("09:00", 1000.0, 1_000_000)])
        if late:
            assert _settle(w, D0).pending == [opening]
        w.bars(A, D0, [("09:00", 1000.0, 1_000_000)])
        assert _settle(w, D0).complete
        dumps.append(w.results())
    assert dumps[0] == dumps[1]


def test_a_day_that_waits_applies_nothing(tmp_path) -> None:
    w = _world(tmp_path)
    w.account()
    w.hold("a1", B, 300)
    w.lot("a1", A, "margin_short", 100, 100_000, D0)
    waiting = _place(w, "margin_short", "buy", 100, jst(D1, "08:00"))
    _place(w, "cash", "sell", 100, jst(D1, "08:00"), code=B)
    w.bars(B, D1, [("09:00", 1000.0, 1_000_000)])
    before = w.dump()
    assert _settle(w, D1) == settlement.Outcome("a1", D1, pending=[waiting])
    after = w.dump()
    assert w.query("SELECT order_id FROM pt_orders WHERE status = 'pending_data'") == [(waiting,)]
    with w.paper.begin() as conn:
        conn.exec_driver_sql("UPDATE pt_orders SET status = 'open' WHERE status = 'pending_data'")
    assert after != before and w.dump() == before


def test_an_order_whose_bars_arrived_waits_as_open_for_the_others(tmp_path) -> None:
    w = _world(tmp_path)
    w.account()
    first, second = (_place(w, "cash", "buy", 100, jst(D0, "08:00"), code=code) for code in (A, B))
    assert _settle(w, D0).pending == [first, second]
    w.bars(A, D0, [("09:00", 1000.0, 1_000_000)])
    assert _settle(w, D0).pending == [second]
    assert w.query("SELECT order_id, status FROM pt_orders ORDER BY order_id") == [(first, "open"), (second, "pending_data")]


@pytest.mark.parametrize("bars", ["on time", "late"])
def test_a_due_lot_is_closed_once_when_the_bars_of_the_due_date_are_late(tmp_path, bars) -> None:
    w = _world(tmp_path)
    w.account()
    w.lot("a1", A, "margin_long", 300, 300_000, date(2025, 9, 24))
    w.bars(B, D1, [("09:00", 1000.0, 1_000_000)])
    assert _settle(w, D0).complete
    [(forced,)] = w.query("SELECT order_id FROM pt_orders WHERE origin = 'due'")
    _place(w, "cash", "buy", 100, jst(D1, "08:00"), code=B)
    if bars == "late":
        assert _settle(w, D1).pending == [forced]
        assert w.query("SELECT COUNT(*) FROM pt_fills") == [(0,)]
    w.bars(A, D1, [("09:00", 1100.0, 1_000_000)])
    assert _settle(w, D1).complete
    assert w.query("SELECT status, filled_qty FROM pt_orders ORDER BY order_id DESC LIMIT 2") == [("filled", 100), ("filled", 300)]
    assert w.query("SELECT COUNT(*) FROM pt_margin_lots") == [(0,)]
    assert w.query("SELECT amount FROM pt_cash_ledger WHERE kind = 'margin_settlement'") == [(30_000,)]


def _jumping_on_d2(root) -> World:
    w = World(root)
    w.stock_row(A)
    w.margin_type(A, "貸借")
    for d in SESSIONS:
        close = 1290.0 if d >= D2 else 1000.0
        w.price(A, d, close)
        w.bars(A, d, [("09:00", close, 1_000_000)])
        w.fees(d)
        w.alert(UNRELATED, d, "002")
    w.account(cash=1_000_000)
    settlement.settle_through(w.paper, w.market, D0, w.log)
    _place(w, "margin_long", "buy", 2_500, jst(D2, "08:00"))
    return w


def _settle_twice_overlapping(w: World) -> None:
    has_prices, started = w.market.has_prices, []

    def while_another_run_gets_ahead(day: date) -> bool:
        if not started:
            started.append(day)
            settlement.settle_through(w.paper, w.market, D3, w.log)
        return has_prices(day)

    w.market.has_prices = while_another_run_gets_ahead
    settlement.settle_through(w.paper, w.market, D3, w.log)


def _settle_twice_at_once(w: World) -> None:
    together = Barrier(2)

    def run(_n: int) -> None:
        together.wait()
        settlement.settle_through(w.paper, w.market, D3, w.log)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, range(2)))


@pytest.mark.parametrize("overlap", [_settle_twice_overlapping, _settle_twice_at_once])
def test_two_settlements_running_together_end_like_one(tmp_path, overlap) -> None:
    alone, shared = (_jumping_on_d2(tmp_path / name) for name in ("alone", "shared"))
    settlement.settle_through(alone.paper, alone.market, D3, alone.log)
    overlap(shared)
    assert shared.results() == alone.results()
    assert alone.query("SELECT margin_call FROM pt_daily_nav") == [(0,)] * 4


def test_a_day_before_the_last_settled_one_is_left_alone(tmp_path) -> None:
    w = _jumping_on_d2(tmp_path)
    settlement.settle_through(w.paper, w.market, D3, w.log)
    once, said = w.dump(), len(w.logs)
    for day in (D0, D1, D2):
        assert _settle(w, day) is None
    assert w.dump() == once and w.logs[said:] == []


@pytest.mark.parametrize("close,origin", [(1000.0, "due"), (700.0, "margin_call")])
def test_settling_the_last_day_again_keeps_the_orders_already_placed_for_the_next(tmp_path, close, origin) -> None:
    w = _world(tmp_path, close)
    w.account(cash=300_000)
    w.hold("a1", B, 300)
    w.lot("a1", A, "margin_long", 700, 700_000, date(2025, 9, 24))
    w.lot("a1", A, "margin_long", 300, 300_000, D0)
    _settle(w, D0)
    assert w.query("SELECT origin, qty FROM pt_orders WHERE origin != 'agent'") == [(origin, 700 if origin == "due" else 1_000)]
    if origin == "due":
        evening = jst(D0, "20:00")
        _place(w, "cash", "sell", 100, evening, code=B)
        _place(w, "margin_long", "sell", 100, evening)
        _place(w, "margin_long", "buy", 100, evening, 10.0)
    once = w.dump()
    assert _settle(w, D0).complete
    assert w.dump() == once
    assert _settle(w, D1).pending
    waiting = w.dump()
    assert _settle(w, D0).complete
    assert w.dump() == waiting


@pytest.mark.parametrize("trade_type,side,regulation", [
    ("margin_long", "buy", ("006", 1, 0)), ("margin_short", "sell", ("001", 0, 1)), ("margin_long", "buy", ("004", 1, 0)),
    ("margin_long", "buy", None),
])
def test_an_opening_waits_for_the_regulations_of_its_day(tmp_path, trade_type, side, regulation) -> None:
    results = []
    for late in (False, True):
        w = _world(tmp_path / str(late), regulations=False)
        w.account(cash=1_000_000)
        w.hold("a1", B, 300)
        w.alert(UNRELATED, D0, "002")
        for code in (A, B):
            w.bars(code, D1, [("09:00", 1000.0, 1_000_000)])
        _settle(w, D0)
        opening = _place(w, trade_type, side, 2_000, jst(D1, "08:00"))
        _place(w, "cash", "sell", 100, jst(D1, "08:00"), code=B)
        if late:
            assert _settle(w, D1) == settlement.Outcome("a1", D1, pending=[opening])
            assert w.query("SELECT order_id FROM pt_orders WHERE status = 'pending_data'") == [(opening,)]
            [said] = [line for line in w.logs if "pending_data" in line]
            assert should_page("batch", said) and f"orders={opening} " in said and "margin_alerts" in said
        w.alert(UNRELATED, D1, "002")
        if regulation:
            w.alert(A, D1, *regulation)
        assert _settle(w, D1).complete
        results.append(w.results())
    assert results[0] == results[1]
    stopped = regulation is not None and regulation[0] != "004"
    assert w.query("SELECT status, filled_qty = 0 FROM pt_orders WHERE order_id = ?", opening) == [("filled" if not regulation else "expired", int(stopped))]


def test_a_day_without_openings_does_not_need_the_regulations(tmp_path) -> None:
    w = _world(tmp_path, regulations=False)
    w.account()
    w.lot("a1", A, "margin_short", 100, 100_000, D0)
    w.bars(A, D1, [("09:00", 1000.0, 1_000_000)])
    _place(w, "margin_short", "buy", 100, jst(D1, "08:00"))
    _place(w, "cash", "buy", 100, jst(D1, "08:00"))
    assert _settle(w, D1).complete
    assert w.query("SELECT DISTINCT status FROM pt_orders") == [("filled",)]
    assert not [line for line in w.logs if "pending_data" in line]
