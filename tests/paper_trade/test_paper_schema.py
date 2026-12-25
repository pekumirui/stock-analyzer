from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import delete, insert, inspect, update
from sqlalchemy.exc import IntegrityError, StatementError

from app.paper_trade import accounts
from app.paper_trade import db as pt

OPENED = date(2026, 12, 16)
RECEIVED = datetime(2026, 12, 16, 8, 0)
START = datetime(2026, 12, 16, 9, 0)
CANCEL = datetime(2026, 12, 16, 8, 59, 59)
CLOSED = datetime(2026, 12, 16, 21, 0)


@pytest.fixture
def engine(tmp_path: Path):
    engine = pt.open_engine(tmp_path / "paper_trade.db")
    accounts.create(engine, accounts.Opening("acct-1", "A", OPENED, date(2026, 12, 15), 2900.0))
    return engine


def _order(**over) -> dict:
    row = {
        "account_id": "acct-1", "code": "72030", "side": "buy", "order_type": "limit", "qty": 100, "limit_price": 3000.0,
        "reason": "決算が良い", "received_at": RECEIVED, "session_date": OPENED, "start_at": START,
        "cancel_until": CANCEL, "reserved_cash": 300_150, "status": "open",
    }
    return {**row, **over}


def _insert(engine, table, row: dict) -> None:
    with engine.begin() as conn:
        conn.execute(insert(table).values(**row))


def test_every_table_exists_with_the_pt_prefix(engine) -> None:
    names = set(inspect(engine).get_table_names())
    assert names == {
        "pt_accounts", "pt_orders", "pt_fills", "pt_positions", "pt_tax_years", "pt_dividend_rights",
        "pt_corporate_actions", "pt_cash_ledger", "pt_daily_nav", "pt_reads", "pt_margin_lots",
        "pt_deliveries",
    }


def test_opening_the_db_twice_keeps_rows(tmp_path: Path, engine) -> None:
    pt.open_engine.cache_clear()
    again = pt.open_engine(tmp_path / "paper_trade.db")
    assert [s.account_id for s in accounts.summaries(again)] == ["acct-1"]


@pytest.mark.parametrize("over", [
    {"status": "filled", "filled_qty": 100, "avg_fill_price": 2990.0, "closed_at": CLOSED},
    {"status": "expired", "filled_qty": 0, "closed_at": CLOSED},
    {"status": "expired", "filled_qty": 200, "qty": 300, "avg_fill_price": 2990.0, "closed_at": CLOSED},
    {"status": "cancelled", "closed_at": CLOSED},
    {"status": "pending_data"},
    {"order_type": "market", "limit_price": None},
    {"side": "sell", "reserved_cash": 0},
    {"cancel_until": None, "received_at": datetime(2026, 12, 16, 10, 0, 30), "start_at": datetime(2026, 12, 16, 10, 1)},
])
def test_orders_that_can_happen_are_stored(engine, over: dict) -> None:
    _insert(engine, pt.Order, _order(**over))


OPENING = {"trade_type": "margin_long", "reserved_cash": 0, "reserved_margin": 90_045, "margin_rate": 0.3}
FORCED = {"trade_type": "margin_long", "side": "sell", "reserved_cash": 0, "order_type": "market", "limit_price": None,
          "cancel_until": None, "origin": "margin_call"}
DELIVER = {"trade_type": "margin_long", "side": "sell", "reserved_cash": 0, "order_type": "deliver", "limit_price": None, "lot_id": 1}


@pytest.mark.parametrize(("over", "ok"), [
    (OPENING, True),
    ({**OPENING, "reserved_margin_cash": 90_045}, True),
    ({**OPENING, "trade_type": "margin_short", "side": "sell"}, True),
    ({**OPENING, "margin_rate": None}, False),
    ({**OPENING, "reserved_cash": 1}, False),
    ({**OPENING, "reserved_margin_cash": 90_046}, False),
    ({**OPENING, "side": "sell"}, False),
    ({**OPENING, "side": "sell", "margin_rate": None}, False),
    ({**OPENING, "side": "sell", "margin_rate": None, "reserved_margin": 0}, True),
    ({"margin_rate": 0.3}, False),
    ({"reserved_margin": 1}, False),
    (FORCED, True),
    ({**FORCED, "origin": "due"}, True),
    ({**FORCED, "trade_type": "margin_short", "side": "buy"}, True),
    ({**FORCED, "trade_type": "cash"}, False),
    ({**FORCED, "side": "buy", "margin_rate": 0.3}, False),
    ({**FORCED, "cancel_until": CANCEL}, False),
    ({**FORCED, "order_type": "limit", "limit_price": 3000.0}, False),
    (DELIVER, True),
    ({**DELIVER, "reserved_cash": 300_000}, True),
    ({**DELIVER, "trade_type": "margin_short", "side": "buy"}, True),
    ({**DELIVER, "trade_type": "margin_short", "side": "buy", "reserved_cash": 1}, False),
    ({**DELIVER, "lot_id": None}, False),
    ({"lot_id": 1}, False),
    ({**DELIVER, "side": "buy", "margin_rate": 0.3}, False),
    ({**DELIVER, "trade_type": "margin_short", "margin_rate": 0.3}, False),
    ({**DELIVER, "trade_type": "cash"}, False),
    ({**DELIVER, "origin": "due"}, False),
    ({"closed_reason": "追証"}, False),
    ({"closed_reason": "追証", "status": "cancelled", "closed_at": CLOSED}, True),
])
def test_only_openings_reserve_margin_and_only_market_closes_are_forced(engine, over: dict, ok: bool) -> None:
    if ok:
        _insert(engine, pt.Order, _order(**over))
    else:
        with pytest.raises(IntegrityError):
            _insert(engine, pt.Order, _order(**over))


@pytest.mark.parametrize("over", [
    {"status": "filled", "filled_qty": 50, "avg_fill_price": 2990.0, "closed_at": CLOSED},
    {"status": "filled", "filled_qty": 100, "avg_fill_price": 2990.0},
    {"status": "open", "closed_at": CLOSED},
    {"status": "open", "filled_qty": 100, "avg_fill_price": 2990.0},
    {"status": "cancelled", "filled_qty": 100, "avg_fill_price": 2990.0, "closed_at": CLOSED},
    {"status": "expired", "filled_qty": 100, "avg_fill_price": 2990.0, "closed_at": CLOSED},
    {"filled_qty": 100, "avg_fill_price": None, "status": "filled", "closed_at": CLOSED},
    {"order_type": "limit", "limit_price": None},
    {"order_type": "market", "limit_price": 3000.0},
    {"side": "sell", "reserved_cash": 1},
    {"qty": 0},
    {"reason": "  "},
    {"code": "7203"},
    {"cancel_until": START},
    {"start_at": datetime(2026, 12, 16, 7, 0), "cancel_until": None},
])
def test_orders_that_cannot_happen_are_refused(engine, over: dict) -> None:
    with pytest.raises(IntegrityError):
        _insert(engine, pt.Order, _order(**over))


@pytest.mark.parametrize(("column", "value"), [
    ("status", "partially_filled"), ("side", "short"), ("trade_type", "margin"), ("order_type", "stop"),
])
def test_enums_refuse_values_outside_the_list(engine, column: str, value: str) -> None:
    with pytest.raises((IntegrityError, StatementError)):
        _insert(engine, pt.Order, _order(**{column: value}))


def test_a_bar_fills_an_order_at_most_once(engine) -> None:
    _insert(engine, pt.Order, _order())
    fill = {"order_id": 1, "bar_time": START, "qty": 100, "base_price": 2990.0, "price": 2991.5}
    _insert(engine, pt.Fill, fill)
    with pytest.raises(IntegrityError):
        _insert(engine, pt.Fill, fill)


@pytest.mark.parametrize(("kind", "amount", "ok"), [
    ("deposit", 1, True), ("dividend", 800, True), ("tax_refund", 10, True),
    ("withdrawal", -1, True), ("tax_withheld", -203, True),
    ("deposit", -1, False), ("tax_withheld", 203, False), ("dividend", 0, False),
    ("margin_interest", -1, True), ("stock_loan", -1, True), ("margin_interest", 1, False), ("stock_loan", 1, False),
    *((kind, amount, amount != 0) for kind in pt.CASH_EITHER for amount in (1, -1, 0)),
])
def test_ledger_sign_follows_kind(engine, kind: str, amount: int, ok: bool) -> None:
    row = {"account_id": "acct-1", "booked_at": CLOSED, "kind": kind, "amount": amount}
    if ok:
        _insert(engine, pt.CashEntry, row)
    else:
        with pytest.raises(IntegrityError):
            _insert(engine, pt.CashEntry, row)


def test_a_trade_entry_names_its_order(engine) -> None:
    with pytest.raises(IntegrityError):
        _insert(engine, pt.CashEntry, {"account_id": "acct-1", "booked_at": CLOSED, "kind": "buy", "amount": -1, "code": "72030"})


DELIVERY = {"order_id": 1, "account_id": "acct-1", "code": "72030", "trade_type": "margin_long", "qty": 100, "entry_value": 300_000,
            "required_margin": 90_000, "required_cash": 0, "delivered_on": OPENED, "settles_on": date(2026, 12, 18)}


@pytest.mark.parametrize("over", [{"trade_type": "cash"}, {"qty": 0}, {"required_cash": 90_001}, {"settles_on": OPENED}, {"order_id": 2}])
def test_a_delivery_belongs_to_one_order_and_settles_later(engine, over: dict) -> None:
    _insert(engine, pt.Order, _order(**DELIVER))
    with pytest.raises((IntegrityError, StatementError)):
        _insert(engine, pt.Delivery, {**DELIVERY, **over})
    _insert(engine, pt.Delivery, DELIVERY)
    with pytest.raises(IntegrityError):
        _insert(engine, pt.Delivery, DELIVERY)


def test_the_ledger_and_deliveries_are_append_only(engine) -> None:
    _insert(engine, pt.Order, _order(**DELIVER))
    _insert(engine, pt.Delivery, DELIVERY)
    for stmt in (update(pt.CashEntry).values(amount=1), delete(pt.CashEntry), update(pt.Delivery).values(qty=1), delete(pt.Delivery)):
        with pytest.raises(IntegrityError, match="足すだけ"):
            with engine.begin() as conn:
                conn.execute(stmt)
    assert accounts.summaries(engine)[0].cash == accounts.DEFAULT_INITIAL_CASH


def test_rows_must_belong_to_an_account(engine) -> None:
    with pytest.raises(IntegrityError):
        _insert(engine, pt.Order, _order(account_id="nobody"))


def test_a_dividend_is_paid_once_per_period_and_all_at_once(engine) -> None:
    right = {"account_id": "acct-1", "code": "72030", "period_end": date(2027, 3, 31), "last_cum_date": date(2027, 3, 29),
             "qty": 100}
    _insert(engine, pt.DividendRight, right)
    with pytest.raises(IntegrityError):
        _insert(engine, pt.DividendRight, right)
    with pytest.raises(IntegrityError):
        _insert(engine, pt.DividendRight, {**right, "period_end": date(2027, 6, 30), "amount": 5000})


@pytest.mark.parametrize(("over", "ok"), [
    ({"kind": "split", "adj_factor": 0.5, "qty_after": 200, "avg_cost_after": 1500}, True),
    ({"kind": "liquidation", "price": 1200.0, "qty_after": 0, "avg_cost_after": 0}, True),
    ({"kind": "liquidation", "price": 1200.0, "qty_after": 100, "avg_cost_after": 3000}, False),
    ({"kind": "split", "qty_after": 200, "avg_cost_after": 1500}, False),
    ({"kind": "split", "adj_factor": 0.5, "price": 1.0, "qty_after": 200, "avg_cost_after": 1500}, False),
])
def test_corporate_actions_carry_the_field_their_kind_needs(engine, over: dict, ok: bool) -> None:
    row = {"account_id": "acct-1", "code": "72030", "effective_date": OPENED, "qty_before": 100, "avg_cost_before": 3000,
           "applied_at": CLOSED, **over}
    if ok:
        _insert(engine, pt.CorporateAction, row)
    else:
        with pytest.raises(IntegrityError):
            _insert(engine, pt.CorporateAction, row)


def test_nav_is_cash_plus_holdings(engine) -> None:
    row = {"account_id": "acct-1", "date": OPENED, "cash": 9_000_000, "market_value": 1_100_000, "nav": 10_100_000,
           "topix_close": 2950.0, "cum_return": 0.01, "topix_return": 0.017, "alpha_annualized": -0.1, "max_drawdown": 0.0}
    _insert(engine, pt.DailyNav, row)
    with pytest.raises(IntegrityError):
        _insert(engine, pt.DailyNav, {**row, "date": date(2026, 12, 17), "nav": 1})


def test_nav_counts_margin_profit_and_may_fall_below_zero(engine) -> None:
    row = {"account_id": "acct-1", "date": OPENED, "cash": 100, "market_value": 200, "margin_pnl": -1_300, "nav": -1_000,
           "topix_close": 2950.0, "cum_return": -1.1, "topix_return": 0.0, "alpha_annualized": -1.1, "max_drawdown": 1.1}
    _insert(engine, pt.DailyNav, row)
    with pytest.raises(IntegrityError):
        _insert(engine, pt.DailyNav, {**row, "date": date(2026, 12, 17), "nav": 300})


@pytest.mark.parametrize(("over", "ok"), [
    ({}, True),
    ({"trade_type": "margin_short", "premium": -300, "premium_through": OPENED}, True),
    ({"premium": 300, "premium_through": OPENED}, True),
    ({"premium": -300}, False),
    ({"trade_type": "margin_short", "premium": 300}, False),
    ({"trade_type": "cash"}, False),
    ({"qty": 0}, False),
    ({"required_cash": 90_001}, False),
    ({"due_date": OPENED}, False),
    ({"premium_through": date(2026, 12, 15)}, False),
    ({"order_id": 2}, False),
])
def test_margin_lots_belong_to_one_order_and_carry_consistent_amounts(engine, over: dict, ok: bool) -> None:
    _insert(engine, pt.Order, _order(**OPENING))
    row = {"account_id": "acct-1", "code": "72030", "trade_type": "margin_long", "order_id": 1, "opened_date": OPENED,
           "due_date": date(2027, 6, 16), "qty": 100, "entry_value": 300_000, "required_margin": 90_000, "required_cash": 0, **over}
    if ok:
        _insert(engine, pt.MarginLot, row)
    with pytest.raises((IntegrityError, StatementError)):
        _insert(engine, pt.MarginLot, row)


def test_positions_hold_cash_trades_only(engine) -> None:
    with pytest.raises((IntegrityError, StatementError)):
        _insert(engine, pt.Position, {"account_id": "acct-1", "code": "72030", "trade_type": "margin_long", "qty": 100,
                                      "avg_cost": 1, "opened_date": OPENED})


def test_a_position_is_removed_rather_than_kept_at_zero(engine) -> None:
    with pytest.raises(IntegrityError):
        _insert(engine, pt.Position, {"account_id": "acct-1", "code": "72030", "qty": 0, "avg_cost": 0, "opened_date": OPENED})


def _modes(path: Path) -> dict[str, int]:
    return {p.name: p.stat().st_mode & 0o777 for p in path.parent.glob(path.name + "*")}


def test_new_db_and_its_wal_are_readable_only_by_the_owner(tmp_path: Path) -> None:
    path = tmp_path / "paper" / "paper_trade.db"
    old = os.umask(0o022)
    try:
        with pt.open_engine(path).connect() as conn:
            conn.exec_driver_sql("CREATE TABLE probe (x)")
            conn.exec_driver_sql("INSERT INTO probe VALUES (1)")
            conn.commit()
            modes = _modes(path)
    finally:
        os.umask(old)
    assert {"paper_trade.db", "paper_trade.db-wal"} <= set(modes)
    assert set(modes.values()) == {0o600}


def test_existing_db_left_world_readable_is_closed_on_open(tmp_path: Path) -> None:
    path = tmp_path / "paper_trade.db"
    path.touch(mode=0o644)
    path.chmod(0o644)
    pt.open_engine(path)
    assert path.stat().st_mode & 0o777 == 0o600
