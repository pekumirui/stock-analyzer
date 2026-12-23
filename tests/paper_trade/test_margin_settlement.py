from __future__ import annotations

import itertools
import math
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest
from sqlalchemy import delete, insert

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))

from alert_patterns import should_page

from app.models import LendingFee
from app.paper_trade import book, margin, orders, settlement, tax, views
from app.paper_trade.db import DividendRight, Order, Position
from tests.paper_trade.conftest import OPENED, SESSIONS, World, jst

A, B = "72030", "67580"
D0, D1, D2, D3, D4 = SESSIONS[2:7]
CUM, RECORD, PAY, LAST = date(2026, 3, 27), date(2026, 3, 31), date(2026, 4, 2), date(2026, 4, 3)
OPEN = {"margin_long": "buy", "margin_short": "sell"}
CLOSE = {"margin_long": "sell", "margin_short": "buy"}
SIGN = {"margin_long": 1, "margin_short": -1}


@pytest.fixture
def w(world: World) -> World:
    for code in (A, B):
        world.stock_row(code)
        world.margin_type(code, "貸借")
    for d in SESSIONS:
        world.fees(d)
        world.alert("99990", d, "002")
    return world


def _place(w: World, trade_type: str, side: str, qty: int, when, limit: float | None = None, code: str = A) -> int:
    req = orders.OrderRequest(code, side, qty, "market" if limit is None else "limit", limit, "検証", trade_type)
    return orders.place(w.paper, w.market, "a1", req, when)["order_id"]


def _settle(w: World, day: date, twice: bool = True) -> settlement.Outcome:
    out = settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log)
    if twice:
        once = w.dump()
        settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log)
        assert w.dump() == once
    return out


def _ledger(w: World) -> list[tuple[str, int]]:
    return w.query("SELECT kind, amount FROM pt_cash_ledger WHERE kind != 'deposit' ORDER BY entry_id")


def _order(w: World, order_id: int, columns: str = "status, filled_qty, closed_reason") -> tuple:
    return w.query(f"SELECT {columns} FROM pt_orders WHERE order_id = ?", order_id)[0]


def _lots(w: World, columns: str) -> list[tuple]:
    return w.query(f"SELECT {columns} FROM pt_margin_lots ORDER BY lot_id")


def _hold(w: World, qty: int, code: str = B) -> None:
    with w.paper.begin() as conn:
        conn.execute(insert(Position).values(account_id="a1", code=code, qty=qty, avg_cost=400, opened_date=OPENED))


def _alerts(w: World, word: str) -> list[str]:
    lines = [line for line in w.logs if word in line]
    assert all(should_page("batch", line) for line in lines if line.startswith("WARNING"))
    return lines


def test_one_long_one_short_one_dividend_by_hand(w) -> None:
    longs = dict(zip(SESSIONS[2:], (1000, 1010, 1020, 1030, 1050, 1000, 1000, 1000, 1000, 1100)))
    shorts = dict(zip(SESSIONS[2:], (2000, 2010, 2020, 2030, 2050, 2000, 2000, 2000, 2000, 1900)))
    for code, closes, before in ((A, longs, 1000), (B, shorts, 2000)):
        for d in SESSIONS[:2]:
            w.price(code, d, float(before))
        for d, close in closes.items():
            w.price(code, d, float(close))
            w.bars(code, d, [("09:00", float(close), 100_000)])
    with w.stock.begin() as conn:
        conn.execute(delete(LendingFee).where(LendingFee.app_date == D2))
    w.fees(D2, {B: 0.3}, days=3)
    w.statement(A, date(2025, 5, 10), "FY", date(2025, 3, 31), {"DivFY": "20"})
    w.statement(A, PAY, "FY", RECORD, {"DivFY": "30"})
    w.account()
    _place(w, "margin_long", "buy", 1_000, jst(D0, "08:00"))
    _place(w, "margin_short", "sell", 500, jst(D0, "08:00"), code=B)
    for d in SESSIONS[2:-1]:
        _settle(w, d)
    assert _lots(w, "code, qty, entry_value, required_margin, due_date, premium") == [
        (B, 500, 1_000_000, 300_000, "2026-09-18", -150), (A, 1_000, 1_000_000, 300_000, "2026-09-18", 0)]
    assert w.query("SELECT cash, margin_pnl, nav, margin_long_value, margin_short_value, maintenance_ratio, margin_call "
                   "FROM pt_daily_nav WHERE date = ?", CUM.isoformat()) == [
        (10_000_000, 24_094, 10_024_094, 1_050_000, 1_025_000, 9_999_094 / 2_000_000, 0)]
    assert _ledger(w) == [("dividend_adjustment", 25_405), ("tax_withheld", -5_160)]
    _place(w, "margin_long", "sell", 1_000, jst(LAST, "08:00"))
    _place(w, "margin_short", "buy", 500, jst(LAST, "08:00"), code=B)
    _settle(w, LAST)
    assert _ledger(w)[2:] == [
        ("margin_settlement", 50_000), ("stock_loan", -441), ("lending_premium", -150), ("tax_withheld", -10_037),
        ("margin_settlement", 100_000), ("margin_interest", -1_073), ("tax_withheld", -20_098)]
    assert w.query("SELECT realized, dividends, withheld FROM pt_tax_years") == [(173_741, 0, 35_295)]
    assert w.query("SELECT cash, nav, margin_pnl, maintenance_ratio FROM pt_daily_nav ORDER BY date DESC LIMIT 1") == [
        (10_138_446, 10_138_446, 0, None)]
    assert _lots(w, "*") == []


@pytest.mark.parametrize("trade_type,entry,price", [
    ("margin_long", math.ceil(Fraction("1000.5") * 100 + Fraction("1010.505") * 200), 1000.5),
    ("margin_short", math.floor(Fraction("999.5") * 100 + Fraction("1009.495") * 200), 999.5),
])
def test_opening_makes_one_lot_and_moves_no_cash(w, trade_type, entry, price) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D0, [("09:00", 1000.0, 100), ("09:01", 1010.0, 10_000)])
    w.account(slippage_bps=5.0)
    oid = _place(w, trade_type, OPEN[trade_type], 300, jst(D0, "08:00"))
    _settle(w, D0)
    assert _lots(w, "code, trade_type, order_id, opened_date, due_date, qty, entry_value, required_margin, required_cash") == [
        (A, trade_type, oid, "2026-03-23", "2026-09-18", 300, entry, math.ceil(entry * Fraction("0.3")), 0)]
    assert _order(w, oid, "status, filled_qty") == ("filled", 300)
    assert w.query("SELECT qty, price FROM pt_fills")[0] == (100, pytest.approx(price))
    assert _ledger(w) == []


def test_closing_takes_the_oldest_lots_and_books_each_cost_once(w) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D3, [("09:00", 1200.0, 100_000)])
    w.account()
    w.lot("a1", A, "margin_long", 100, 90_000, D1)
    old = w.lot("a1", A, "margin_long", 200, 220_000, D0)
    _place(w, "margin_long", "sell", 200, jst(D3, "08:00"))
    newer = _place(w, "margin_long", "sell", 100, jst(D3, "08:01"))
    _settle(w, D3)
    first, second = (math.floor(v * Fraction("0.028") * n / 365) for v, n in ((220_000, 6), (90_000, 5)))
    gain1, gain2 = 240_000 - 220_000 - first, 120_000 - 90_000 - second
    assert _ledger(w) == [
        ("margin_settlement", 20_000), ("margin_interest", -first), ("tax_withheld", -tax.annual_tax(gain1)),
        ("margin_settlement", 30_000), ("margin_interest", -second), ("tax_withheld", tax.annual_tax(gain1) - tax.annual_tax(gain1 + gain2))]
    assert w.query("SELECT DISTINCT order_id, trade_type, code FROM pt_cash_ledger WHERE amount IN (30000, ?)", -second) == [
        (newer, "margin_long", A)]
    assert old == 2 and _lots(w, "*") == []


@pytest.mark.parametrize("trade_type", OPEN)
def test_partial_closes_prorate_the_lot(w, trade_type) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D3, [("09:00", 1000.0, 100_000)])
    w.account()
    w.lot("a1", A, trade_type, 300, 300_100, D3.replace(day=25), required_margin=90_031, required_cash=1_000)
    _place(w, trade_type, CLOSE[trade_type], 100, jst(D3, "08:00"))
    _settle(w, D3)
    assert _lots(w, "qty, entry_value, required_margin, required_cash") == [(200, 200_067, 60_021, 667)]
    assert _ledger(w)[0] == ("margin_settlement", SIGN[trade_type] * (100_000 - 100_033))


def test_losses_are_refunded_from_the_tax_of_the_year(w) -> None:
    w.prices(A, 1000.0)
    for d, price in ((D1, 1200.0), (D2, 750.0)):
        w.bars(A, d, [("09:00", price, 100_000)])
    w.account()
    w.lot("a1", A, "margin_long", 200, 200_000, D0)
    for d in (D1, D2):
        _place(w, "margin_long", "sell", 100, jst(d, "08:00"))
        _settle(w, d)
    kinds = dict(_ledger(w))
    assert kinds["tax_withheld"] == -kinds["tax_refund"] < 0
    assert w.query("SELECT withheld FROM pt_tax_years") == [(0,)]


REGULATION = {"003": (Fraction("0.5"), Fraction("0.2")), "004": (Fraction("0.7"), Fraction("0.4")), "005": (Fraction("0.9"), Fraction("0.6"))}


@pytest.mark.parametrize("trade_type,regulation,cash", list(itertools.product(OPEN, (*REGULATION, "101"), ("ample", "scarce", "none"))))
def test_a_rate_raised_on_the_day_shrinks_the_fill_to_the_reserved_margin(w, trade_type, regulation, cash) -> None:
    w.prices(A, 1000.0)
    w.prices(B, 1000.0)
    w.bars(A, D0, [("09:00", 1000.0, 100_000)])
    w.account(cash={"ample": 10_000_000, "scarce": 200_000, "none": 100}[cash])
    _hold(w, 50_000)
    oid = _place(w, trade_type, OPEN[trade_type], 1_000, jst(D0, "08:00"))
    reserved = _order(w, oid, "reserved_margin")[0]
    w.alert(A, D0, regulation, int(regulation in REGULATION))
    _settle(w, D0)
    rate, cash_rate = REGULATION.get(regulation, (Fraction("0.3"), Fraction(0)))
    limits = [Fraction(reserved) / rate] + ([Fraction({"ample": 10_000_000, "scarce": 200_000, "none": 100}[cash]) / cash_rate] if cash_rate else [])
    qty = min(1_000, math.floor(min(limits) / 1000 / 100) * 100)
    status, filled, reason = _order(w, oid)
    assert (status, filled) == ("filled" if qty == 1_000 else "expired", qty)
    assert (reason is None) is (qty == 1_000)
    if qty < 1_000:
        assert f"30% から {float(rate):.0%} に上がり" in reason
    lots = _lots(w, "qty, entry_value, required_margin, required_cash")
    assert lots == ([(qty, qty * 1000, math.ceil(qty * 1000 * rate), math.ceil(qty * 1000 * cash_rate))] if qty else [])
    assert all(need <= reserved for _, _, need, _ in lots)


def test_two_orders_never_spend_the_same_spare_cash(w) -> None:
    w.prices(A, 1000.0)
    w.prices(B, 1000.0)
    w.bars(A, D0, [("09:00", 1000.0, 100_000)])
    w.account(cash=100_000)
    _hold(w, 50_000)
    for minute in ("08:00", "08:01"):
        _place(w, "margin_long", "buy", 500, jst(D0, minute))
    w.alert(A, D0, "003", 1)
    _settle(w, D0)
    assert _lots(w, "qty, required_cash") == [(300, 60_000), (200, 40_000)]


@pytest.mark.parametrize("trade_type,what,blocked", [
    ("margin_short", ("001", 0, 1), True), ("margin_long", ("001", 0, 1), False),
    ("margin_short", ("006", 1, 0), True), ("margin_long", ("006", 1, 0), True),
    ("margin_short", "信用", True), ("margin_long", "信用", False), ("margin_long", "その他", True),
])
def test_an_opening_stopped_on_the_day_expires_with_the_reason(w, trade_type, what, blocked) -> None:
    code = "13010"
    w.stock_row(code)
    w.prices(code, 1000.0)
    w.margin_type(code, "貸借", end=D0)
    w.margin_type(code, what if isinstance(what, str) else "貸借", start=D0)
    w.bars(code, D0, [("09:00", 1000.0, 1_000)])
    w.account()
    oid = _place(w, trade_type, OPEN[trade_type], 100, jst(D0, "08:00"), code=code) if isinstance(what, tuple) else None
    if oid is None:
        with w.paper.begin() as conn:
            oid = conn.execute(insert(Order).values(
                account_id="a1", code=code, trade_type=trade_type, side=OPEN[trade_type], order_type="market", qty=100, reason="前日の発注",
                received_at=orders.naive(jst(SESSIONS[1], "16:00")), session_date=D0, start_at=orders.naive(jst(D0, "09:00")),
                reserved_margin=39_000, margin_rate=0.3)).inserted_primary_key[0]
    else:
        w.alert(code, D0, *what)
    _settle(w, D0)
    status, filled, reason = _order(w, oid)
    assert (status, filled) == (("expired", 0) if blocked else ("filled", 100))
    assert bool(reason) is blocked
    assert bool(_lots(w, "*")) is not blocked


def test_returns_fill_whatever_the_regulation(w) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D1, [("09:00", 1000.0, 100_000)])
    w.account()
    w.lot("a1", A, "margin_short", 6_000, 6_000_000, D0)
    w.alert(A, D0, "006", 1, 1)
    w.alert(A, D1, "006", 1, 1)
    _place(w, "margin_short", "buy", 6_000, jst(D1, "08:00"))
    _settle(w, D1)
    assert _lots(w, "*") == []


def test_late_limit_orders_that_reach_51_lots_stop_the_earlier_market_order(w) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D0, [("09:00", 1000.0, 1_000_000)])
    w.account(cash=100_000_000)
    market = _place(w, "margin_short", "sell", 5_000, jst(D0, "08:00"))
    limit = _place(w, "margin_short", "sell", 100, jst(D0, "08:01"), 1000.0)
    low = _place(w, "margin_short", "sell", 100, jst(D0, "08:02"), 900.0)
    out = settlement.settle_day(w.paper, w.market, "a1", D0, w.days(), w.log)
    assert out.complete
    assert _order(w, market)[:2] == ("expired", 0) and "51 単元以上" in _order(w, market)[2]
    assert _order(w, limit) == ("filled", 100, None)
    assert _order(w, low) == ("expired", 0, None)


def test_50_lots_are_free_of_the_price_rule(w) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D0, [("09:00", 850.0, 1_000_000)])
    w.account(cash=100_000_000)
    oid = _place(w, "margin_short", "sell", 5_000, jst(D0, "08:00"))
    _settle(w, D0)
    assert _order(w, oid) == ("filled", 5_000, None)


@pytest.mark.parametrize("limit,opened", [(1010.0, 1250.0), (950.0, 1100.0), (1010.0, 1010.0)])
def test_a_single_lot_short_limit_fills_at_a_gap_up_open(w, limit, opened) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D0, [("09:00", opened, 100_000)])
    w.account(slippage_bps=5.0)
    oid = _place(w, "margin_short", "sell", 100, jst(D0, "08:00"), limit)
    _settle(w, D0)
    assert _order(w, oid) == ("filled", 100, None)


def test_missing_bars_keep_the_day_total_of_shorts_until_they_arrive(w) -> None:
    w.prices(A, 1000.0)
    w.account(cash=100_000_000)
    market = _place(w, "margin_short", "sell", 5_000, jst(D0, "08:00"))
    limit = _place(w, "margin_short", "sell", 5_000, jst(D0, "08:01"), 850.0)
    assert _settle(w, D0).pending == [market, limit]
    w.bars(A, D0, [("09:00", 950.0, 1_000_000)])
    assert _settle(w, D0).complete
    assert _order(w, market)[:2] == ("expired", 0)
    assert _order(w, limit)[:2] == ("expired", 0)


@pytest.mark.parametrize("lows,restricted", [
    ((1000.0, 1000.0, 1000.0), False), ((1000.0, 900.0, 1000.0), True), ((1000.0, 900.1, 1000.0), False),
    ((900.0, 1000.0, 1000.0), False), ((900.0, 900.0, 1000.0), True), ((1000.0, 1000.0, 900.0), False),
])
def test_the_rule_lasts_through_the_session_after_the_trigger(w, lows, restricted) -> None:
    for d in SESSIONS:
        w.price(A, d, 1000.0)
    with w.stock.begin() as conn:
        for d, low in zip((D0, D1, D2), lows):
            conn.exec_driver_sql("UPDATE daily_prices SET low = ? WHERE code = ? AND date = ?", (low, A, d.isoformat()))
    w.bars(A, D2, [("09:00", 1000.0, 1_000_000)])
    w.account(cash=100_000_000)
    oid = _place(w, "margin_short", "sell", 5_100, jst(D2, "08:00"), 990.0)
    _settle(w, D2)
    assert _order(w, oid)[1] == (0 if restricted else 5_100)


def test_the_trigger_of_an_ex_date_uses_the_adjusted_base(w) -> None:
    for d in SESSIONS:
        ex = d == D1
        w.price(A, d, 1000.0 if d < D1 else 500.0, adj=0.5 if ex else 1.0, ex_rt="1" if ex else None)
    w.bars(A, D2, [("09:00", 500.0, 1_000_000)])
    w.account(cash=100_000_000)
    oid = _place(w, "margin_short", "sell", 5_100, jst(D2, "08:00"), 495.0)
    _settle(w, D2)
    assert _order(w, oid)[1] == 5_100


def test_cash_and_margin_orders_of_one_side_share_the_volume(w) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D0, [("09:00", 1000.0, 300)])
    w.account()
    cash = _place(w, "cash", "buy", 200, jst(D0, "08:00"))
    lots = _place(w, "margin_long", "buy", 200, jst(D0, "08:01"))
    _settle(w, D0)
    assert (_order(w, cash)[1], _order(w, lots)[1]) == (200, 100)


def test_lots_opened_today_are_not_closed_today(w) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D0, [("09:00", 1000.0, 1_000)])
    w.account()
    _place(w, "margin_long", "buy", 100, jst(D0, "08:00"))
    with w.paper.begin() as conn:
        close = conn.execute(insert(Order).values(
            account_id="a1", code=A, trade_type="margin_long", side="sell", order_type="market", qty=100, reason="x",
            received_at=orders.naive(jst(D0, "08:01")), session_date=D0, start_at=orders.naive(jst(D0, "09:00")))).inserted_primary_key[0]
    _settle(w, D0)
    assert _order(w, close)[:2] == ("expired", 0)
    assert _lots(w, "qty") == [(100,)]


def _called(w: World, close: float, lot=("margin_long", 1_000, 1_000_000), cash: int = 300_000) -> None:
    for d in SESSIONS:
        w.price(A, d, 1000.0 if d < D1 else close)
    w.prices(B, 500.0)
    w.account(cash=cash)
    w.lot("a1", A, *lot, D0)


@pytest.mark.parametrize("trade_type,close,call", [
    ("margin_long", 900.2, False), ("margin_long", 900.1, True), ("margin_long", 900.0, True), ("margin_short", 1099.9, False),
    ("margin_short", 1100.0, True), ("margin_short", 1400.0, True),
])
def test_a_ratio_below_20_percent_closes_every_lot_at_the_next_open(w, trade_type, close, call) -> None:
    _called(w, close, (trade_type, 1_000, 1_000_000))
    _settle(w, D1)
    ratio, flag = w.query("SELECT maintenance_ratio, margin_call FROM pt_daily_nav")[0]
    assert (ratio < 0.2) is call and bool(flag) is call
    forced = w.query("SELECT code, trade_type, side, order_type, qty, session_date, start_at, cancel_until, origin, status FROM pt_orders WHERE origin != 'agent'")
    if not call:
        assert forced == [] and not _alerts(w, "margin_call")
        return
    assert forced == [(A, trade_type, CLOSE[trade_type], "market", 1_000, D2.isoformat(), "2026-03-25 09:00:00.000000", None, "margin_call", "open")]
    assert _alerts(w, "WARNING paper_trade margin_call account=a1")
    w.bars(A, D2, [("09:00", close, 1_000_000)])
    _settle(w, D2)
    assert _lots(w, "*") == []
    assert w.query("SELECT margin_call FROM pt_daily_nav ORDER BY date") == [(1,), (0,)]


def test_a_margin_call_cancels_what_it_overrides_and_keeps_cash_sells(w) -> None:
    _called(w, 1000.0, cash=1_300_000)
    _hold(w, 1_000)
    evening = jst(D1, "16:00")
    ids = {
        "buy": _place(w, "cash", "buy", 100, evening, 100.0, B), "long": _place(w, "margin_long", "buy", 100, evening, 1000.0),
        "short": _place(w, "margin_short", "sell", 100, evening, 1000.0), "close": _place(w, "margin_long", "sell", 300, evening),
        "sell": _place(w, "cash", "sell", 100, evening, code=B),
    }
    with w.stock.begin() as conn:
        conn.exec_driver_sql("UPDATE daily_prices SET close = 1 WHERE date >= ?", (D1.isoformat(),))
    with w.paper.begin() as conn:
        conn.exec_driver_sql("INSERT INTO pt_cash_ledger (account_id, booked_at, kind, amount) VALUES ('a1', '2026-03-23', 'withdrawal', -200000)")
    _settle(w, D1)
    status = {name: _order(w, oid) for name, oid in ids.items()}
    assert {n for n, s in status.items() if s[0] == "cancelled"} == {"buy", "long", "short", "close"}
    assert all("追証" in s[2] for s in status.values() if s[0] == "cancelled")
    assert status["sell"] == ("open", 0, None)
    assert w.query("SELECT qty FROM pt_orders WHERE origin = 'margin_call'") == [(1_000,)]
    assert w.query("SELECT DISTINCT closed_at FROM pt_orders WHERE status = 'cancelled'") == [("2026-03-24 16:00:00.000000",)]


def test_orders_waiting_for_tomorrow_do_not_cause_a_margin_call(w) -> None:
    _called(w, 1000.0, cash=500_000)
    _place(w, "cash", "buy", 300, jst(D1, "16:00"), 500.0, B)
    _settle(w, D1)
    assert w.query("SELECT maintenance_ratio > 0.49, margin_call FROM pt_daily_nav") == [(1, 0)]


def test_a_margin_call_repeats_until_the_last_lot_is_gone_even_if_the_ratio_recovers(w) -> None:
    _called(w, 890.0)
    _settle(w, D1)
    w.bars(A, D2, [("09:00", 890.0, 600)])
    with w.stock.begin() as conn:
        conn.exec_driver_sql("UPDATE daily_prices SET close = 1000 WHERE date >= ?", (D2.isoformat(),))
    _settle(w, D2)
    assert _lots(w, "qty") == [(400,)]
    ratio, flag = w.query("SELECT maintenance_ratio, margin_call FROM pt_daily_nav ORDER BY date DESC LIMIT 1")[0]
    assert ratio > 0.2 and flag == 1
    with pytest.raises(orders.Rejected, match="追証"):
        _place(w, "margin_long", "buy", 100, jst(D2, "16:00"))
    assert w.query("SELECT session_date, qty, status, filled_qty FROM pt_orders WHERE origin = 'margin_call' ORDER BY order_id") == [
        (D2.isoformat(), 1_000, "expired", 600), (D3.isoformat(), 400, "open", 0)]
    w.bars(A, D3, [("09:00", 1000.0, 100_000)])
    _settle(w, D3)
    assert w.query("SELECT margin_call FROM pt_daily_nav ORDER BY date DESC LIMIT 1") == [(0,)]
    _place(w, "cash", "buy", 100, jst(D3, "16:00"), 500.0, B)


def test_lots_are_closed_at_the_open_of_their_due_date(w) -> None:
    w.prices(A, 1000.0)
    for d in SESSIONS:
        w.bars(A, d, [("09:00", 1000.0, 100_000)])
    w.account()
    w.lot("a1", A, "margin_short", 300, 300_000, date(2025, 9, 24))
    w.lot("a1", A, "margin_short", 200, 200_000, date(2025, 9, 25))
    w.lot("a1", A, "margin_long", 100, 100_000, D0)
    _settle(w, SESSIONS[1])
    assert w.query("SELECT COUNT(*) FROM pt_orders WHERE origin != 'agent'") == [(0,)]
    mine = _place(w, "margin_short", "buy", 400, jst(D0, "16:00"))
    _settle(w, D0)
    assert _order(w, mine)[0] == "cancelled" and "弁済期限 2026-03-24" in _order(w, mine)[2]
    assert w.query("SELECT code, trade_type, side, qty, session_date, origin FROM pt_orders WHERE origin != 'agent'") == [
        (A, "margin_short", "buy", 300, D1.isoformat(), "due")]
    again = _place(w, "margin_short", "buy", 200, jst(D1, "08:00"))
    _settle(w, D1)
    assert _order(w, again)[0] == "filled"
    assert _lots(w, "trade_type, qty") == [("margin_long", 100)]


def test_a_due_lot_without_trades_is_tried_again_the_next_day(w) -> None:
    w.prices(A, 1000.0)
    w.account()
    w.lot("a1", A, "margin_long", 100, 100_000, date(2025, 9, 24))
    w.bars(A, D1, [("09:00", 700.0, 1_000)])
    w.bars(A, D2, [("09:00", 1000.0, 1_000)])
    for d in (D0, D1):
        _settle(w, d)
    assert _lots(w, "qty") == [(100,)]
    assert w.query("SELECT session_date FROM pt_orders WHERE origin = 'due' ORDER BY order_id") == [(D1.isoformat(),), (D2.isoformat(),)]
    _settle(w, D2)
    assert _lots(w, "*") == []


@pytest.mark.parametrize("trade_type,held,qty", [("margin_long", None, 200), ("margin_short", None, 200), ("margin_long", 300, 200)])
def test_dividend_adjustments_count_the_lots_at_the_last_cum_close_and_are_trading_gains(w, trade_type, held, qty) -> None:
    w.prices(A, 1000.0)
    for d in (CUM, SESSIONS[7]):
        w.bars(A, d, [("09:00", 1000.0, 100_000)])
    w.statement(A, date(2025, 5, 10), "FY", date(2025, 3, 31), {"DivFY": "10"})
    w.statement(A, PAY, "FY", RECORD, {"DivFY": "30.5"})
    w.account()
    if held:
        _hold(w, held, A)
    w.lot("a1", A, trade_type, 100, 100_000, D0)
    _place(w, trade_type, OPEN[trade_type], 100, jst(CUM, "08:00"))
    for d in SESSIONS[2:7]:
        _settle(w, d)
    _place(w, trade_type, CLOSE[trade_type], 200, jst(SESSIONS[7], "08:00"))
    for d in SESSIONS[7:-1]:
        _settle(w, d)
    amount = math.floor(Fraction("30.5") * qty * Fraction("0.84685"))
    rights = w.query("SELECT trade_type, qty, per_share, amount FROM pt_dividend_rights ORDER BY trade_type")
    assert rights == ([("cash", held, 30.5, 9_150)] if held else []) + [(trade_type, qty, 30.5, amount)]
    assert w.query("SELECT amount, trade_type FROM pt_cash_ledger WHERE kind = 'dividend_adjustment'") == [(SIGN[trade_type] * amount, trade_type)]
    realized, dividends = w.query("SELECT realized, dividends FROM pt_tax_years")[0]
    booked = dict(w.query("SELECT kind, SUM(amount) FROM pt_cash_ledger GROUP BY kind"))
    assert dividends == (9_150 if held else 0)
    assert realized == SIGN[trade_type] * amount + booked.get("margin_settlement", 0) + booked.get("margin_interest", 0) + booked.get("stock_loan", 0)


def test_a_short_pays_the_adjustment_and_gets_the_tax_back(w) -> None:
    w.prices(A, 1000.0)
    w.statement(A, D1, "3Q", date(2025, 12, 31), {"Div3Q": "100"}, "3QFinancialStatements_Consolidated_JP")
    w.account()
    with w.paper.begin() as conn:
        conn.exec_driver_sql("INSERT INTO pt_tax_years (account_id, year, realized, dividends, withheld) VALUES ('a1', 2026, 50000, 0, 10157)")
        conn.execute(insert(DividendRight).values(account_id="a1", code=A, trade_type="margin_short", period_end=date(2025, 12, 31),
                                                  last_cum_date=date(2025, 12, 26), qty=300))
    _settle(w, D1)
    after = 50_000 - 25_405
    assert _ledger(w) == [("dividend_adjustment", -25_405), ("tax_refund", 10_157 - tax.annual_tax(after))]


def _ex_day(w: World, adj: float, ex_rt: str, close: float | None = None) -> None:
    for d in SESSIONS:
        ex = d == D2
        w.price(A, d, 1000.0 if d < D2 else (close or 1000.0 * adj), adj=adj if ex else 1.0, ex_rt=ex_rt if ex else None)


@pytest.mark.parametrize("trade_type", OPEN)
@pytest.mark.parametrize("adj,ex_rt,qty,entry,fraction", [
    (0.5, "1", 310, 160_000, 0), (1 / 3, "1", 465, 160_000, 0), (2 / 3, "1", 155, 160_000 - 51_666, 0),
    (2.0, "2", 77, 160_000 - 1_032, Fraction(1, 2)), (10.0, "2", 15, 160_000 - 5_161, Fraction(1, 2)), (1000.0, "2", None, None, Fraction(155, 1000)),
])
def test_splits_change_shares_or_the_contract_value(w, trade_type, adj, ex_rt, qty, entry, fraction) -> None:
    _ex_day(w, adj, ex_rt)
    w.account()
    w.lot("a1", A, trade_type, 155, 160_000, D0)
    _settle(w, D2)
    assert _lots(w, "qty, entry_value") == ([(qty, entry)] if qty else [])
    assert w.query("SELECT trade_type, qty_before, qty_after, adj_factor FROM pt_corporate_actions") == [(trade_type, 155, qty or 0, adj)]
    booked = dict(_ledger(w))
    if fraction:
        value = Fraction(str(1000.0 * adj)) * fraction
        part = 160_000 - (entry or 0)
        assert booked["margin_settlement"] == SIGN[trade_type] * (margin.rounded(value, trade_type == "margin_short") - part)
    else:
        assert booked == {}
    tax_back = booked.get("tax_refund", 0) + booked.get("tax_withheld", 0)
    assert w.query("SELECT nav FROM pt_daily_nav")[0][0] - tax_back == pytest.approx(10_000_000 + SIGN[trade_type] * (155_000 - 160_000), abs=100)


def test_an_ex_date_drops_earlier_orders_but_resizes_the_forced_one(w) -> None:
    _ex_day(w, 0.5, "1")
    w.bars(A, D2, [("09:00", 500.0, 100_000)])
    w.account()
    w.lot("a1", A, "margin_long", 100, 100_000, date(2025, 9, 25))
    w.lot("a1", A, "margin_long", 300, 300_000, D0)
    _settle(w, D1)
    stale = _place(w, "margin_long", "buy", 100, jst(D1, "16:00"))
    assert w.query("SELECT qty, origin FROM pt_orders WHERE origin != 'agent'") == [(100, "due")]
    _settle(w, D2)
    assert _order(w, stale)[:2] == ("expired", 0)
    assert w.query("SELECT qty, filled_qty, status FROM pt_orders WHERE origin = 'due'") == [(200, 200, "filled")]
    assert _lots(w, "qty, entry_value") == [(600, 300_000)]


@pytest.mark.parametrize("trade_type,adj,ordered,limit,regulation,qty,causes", [
    ("margin_long", 10.0, 100, None, None, 0, {"併合"}), ("margin_short", 10.0, 100, None, None, 0, {"併合"}),
    ("margin_long", 2.0, 1_000, None, None, 600, {"併合"}), ("margin_long", 10.0, 1_000, 10_000.0, None, 1_000, None),
    ("margin_long", 10.0, 1_000, 10_000.0, "003", 600, {"30% から 50%"}), ("margin_long", 2.0, 1_000, None, "003", 300, {"併合", "30% から 50%"}),
])
def test_an_opening_cut_on_a_consolidation_morning_says_why(w, trade_type, adj, ordered, limit, regulation, qty, causes) -> None:
    _ex_day(w, adj, "2")
    w.bars(A, D2, [("09:00", 1000.0 * adj, 100_000)])
    w.account(cash=100_000_000)
    _settle(w, D1)
    oid = _place(w, trade_type, OPEN[trade_type], ordered, jst(D2, "08:00"), limit)
    if regulation:
        w.alert(A, D2, regulation, 1)
    _settle(w, D2)
    status, filled, reason = _order(w, oid)
    assert (status, filled) == ("filled" if qty == ordered else "expired", qty)
    assert (None if reason is None else {c for c in ("併合", "30% から 50%") if c in reason}) == causes


@pytest.mark.parametrize("adj,ex_rt,shares,lot,after", [(0.5, "1", 200, 200, (200, 100_000)), (2 / 3, "1", 150, 100, (100, 100_000 - 33_333)),
                                                        (2.0, "2", 50, 50, (50, 100_000))])
def test_orders_for_the_next_day_placed_before_the_split_was_settled_expire_with_the_reason(w, adj, ex_rt, shares, lot, after) -> None:
    _ex_day(w, adj, ex_rt)
    w.prices(B, 500.0)
    w.account()
    w.hold("a1", A, 100)
    w.hold("a1", B, 100)
    w.lot("a1", A, "margin_long", 100, 100_000, D0)
    _settle(w, D1)
    evening = jst(D2, "16:00")
    stale = [_place(w, "margin_long", "sell", 100, evening), _place(w, "cash", "sell", 100, evening),
             _place(w, "cash", "buy", 100, evening, 500.0), _place(w, "margin_short", "sell", 100, evening)]
    other = _place(w, "cash", "sell", 100, evening, code=B)
    _settle(w, D2)
    for order_id in stale:
        status, filled, reason, closed_at = _order(w, order_id, "status, filled_qty, closed_reason, closed_at")
        assert (status, filled, closed_at) == ("expired", 0, "2026-03-25 16:00:00.000000")
        assert "2026-03-25" in reason and ("分割" if ex_rt == "1" else "併合") in reason
    assert _order(w, other) == ("open", 0, None)
    assert _lots(w, "qty, entry_value") == [after] and w.query("SELECT qty FROM pt_positions WHERE code = ?", A) == [(shares,)]
    again = [_place(w, "margin_long", "sell", lot, jst(D2, "20:00")), _place(w, "cash", "sell", shares, jst(D2, "20:00"))]
    _settle(w, D2)
    assert [_order(w, order_id)[0] for order_id in again] == ["open", "open"]


def test_a_split_leaves_the_orders_of_an_account_that_held_nothing(w) -> None:
    _ex_day(w, 0.5, "1")
    w.account()
    _settle(w, D1)
    oid = _place(w, "cash", "buy", 100, jst(D2, "16:00"), 500.0)
    _settle(w, D2)
    assert _order(w, oid) == ("open", 0, None)


def test_a_split_on_a_day_waiting_for_bars_changes_neither_the_shares_nor_their_value(w) -> None:
    _ex_day(w, 0.5, "1")
    w.prices(B, 500.0)
    w.account()
    w.lot("a1", A, "margin_long", 100, 100_000, D0)
    _hold(w, 100, A)
    _settle(w, D1)
    _place(w, "cash", "buy", 100, jst(D2, "08:00"), code=B)
    assert not _settle(w, D2).complete
    with w.paper.connect() as conn:
        now = book.collateral(conn, w.market, "a1", D3)
    assert _lots(w, "qty") == w.query("SELECT qty FROM pt_positions") == [(100,)]
    assert (now.long_value, now.unrealized, now.substitute) == (100_000, 0, 80_000)


def test_adjustments_that_are_not_splits_leave_the_lots(w) -> None:
    _ex_day(w, 0.9, "3")
    w.account()
    w.lot("a1", A, "margin_long", 100, 100_000, D0)
    _settle(w, D2)
    assert _lots(w, "qty, entry_value") == [(100, 100_000)]
    assert _alerts(w, "adj_factor account=a1 code=72030")


def _fees(w: World, table: dict[date, float | None | str], days: int = 1) -> None:
    with w.stock.begin() as conn:
        conn.execute(delete(LendingFee))
    for d in SESSIONS:
        fee = table.get(d, 0.0)
        if fee == "無い":
            continue
        w.fees(d, {A: fee} if d in table else {}, days)


@pytest.mark.parametrize("trade_type", OPEN)
def test_the_published_fee_already_includes_the_days(w, trade_type) -> None:
    _fees(w, {D0: 0.05, D1: 0.15, D2: None, D3: 2.4}, days=3)
    w.prices(A, 1000.0)
    w.account()
    w.lot("a1", A, trade_type, 300, 300_000, D0)
    want = {D0: 0, D1: 15, D2: 60, D3: 60, D4: 780}
    for d, premium in want.items():
        _settle(w, d)
        assert _lots(w, "premium") == [(SIGN[trade_type] * premium,)]
        carry = margin.carry(margin.Lot(1, A, trade_type, 1, D0, D1, 300, 300_000, 0, 0), d)
        assert w.query("SELECT margin_pnl, maintenance_ratio FROM pt_daily_nav ORDER BY date DESC LIMIT 1") == [
            (SIGN[trade_type] * premium - carry, (10_000_000 + SIGN[trade_type] * premium - carry) / 300_000)]
    assert not _alerts(w, "lending_fee")


@pytest.mark.parametrize("close_on,premium", [(D1, 30), (D2, 30 + 60)])
def test_a_lot_pays_for_each_application_date_it_was_open_overnight(w, close_on, premium) -> None:
    _fees(w, {D0: 0.3, D1: 0.6, D2: 0.9})
    w.prices(A, 1000.0)
    for d in SESSIONS:
        w.bars(A, d, [("09:00", 1000.0, 100_000)])
    w.account()
    _place(w, "margin_short", "sell", 100, jst(D0, "08:00"))
    for d in (d for d in SESSIONS if D0 <= d < close_on):
        _settle(w, d)
    _place(w, "margin_short", "buy", 100, jst(close_on, "08:00"))
    _settle(w, close_on)
    booked = dict(_ledger(w))
    assert booked["lending_premium"] == -premium
    assert w.query("SELECT realized FROM pt_tax_years") == [(booked["stock_loan"] - premium,)]


def test_partial_closes_prorate_the_premium_and_book_one_row(w) -> None:
    _fees(w, {D0: 1.0})
    w.prices(A, 1000.0)
    w.bars(A, D1, [("09:00", 1000.0, 100_000)])
    w.account()
    w.lot("a1", A, "margin_long", 300, 300_000, D0)
    w.lot("a1", A, "margin_long", 100, 100_000, D0)
    _place(w, "margin_long", "sell", 100, jst(D1, "08:00"))
    _settle(w, D1)
    assert dict(_ledger(w))["lending_premium"] == 100
    assert _lots(w, "qty, premium") == [(200, 200), (100, 100)]


def test_a_missing_table_waits_and_is_accrued_when_it_arrives(w) -> None:
    _fees(w, {D0: 1.0, D1: "無い"})
    w.prices(A, 1000.0)
    w.account()
    w.lot("a1", A, "margin_short", 100, 100_000, D0)
    _settle(w, D2)
    assert _lots(w, "premium, premium_through") == [(-100, D0.isoformat())]
    assert [line for line in _alerts(w, "WARNING paper_trade lending_fee") if "app_date=2026-03-24" in line and "次の精算" in line]
    w.fees(D1, {A: 2.0})
    _settle(w, D2)
    assert _lots(w, "premium, premium_through") == [(-300, D1.isoformat())]


def test_a_table_that_can_no_longer_arrive_does_not_block_later_days(w) -> None:
    _fees(w, {D0: 1.0, D1: "無い", D2: 3.0})
    w.prices(A, 1000.0)
    w.account()
    w.lot("a1", A, "margin_short", 100, 100_000, D0)
    _settle(w, D3)
    assert _lots(w, "premium, premium_through") == [(-400, D2.isoformat())]
    lost = [line for line in _alerts(w, "lending_fee") if "app_date=2026-03-24" in line and "積まずに進む" in line]
    assert len(lost) == 1


def test_a_lot_closed_before_its_table_arrives_leaves_an_alert(w) -> None:
    _fees(w, {D0: "無い", D1: "無い"})
    w.prices(A, 1000.0)
    w.bars(A, D1, [("09:00", 1000.0, 100_000)])
    w.account()
    w.lot("a1", A, "margin_short", 100, 100_000, D0)
    oid = _place(w, "margin_short", "buy", 100, jst(D1, "08:00"))
    _settle(w, D1)
    assert "lending_premium" not in dict(_ledger(w))
    assert [line for line in _alerts(w, "lending_fee") if f"order={oid}" in line and "後から積まない" in line]


@pytest.mark.parametrize("adj,ex_rt,late,through_split", [
    (0.5, "1", False, 100), (0.5, "1", True, 100), (2 / 3, "1", True, 100), (10.0, "2", True, 100), (10.0, "2", False, 100),
])
def test_fees_before_a_split_count_the_shares_of_that_day(w, adj, ex_rt, late, through_split) -> None:
    _fees(w, {D1: "無い" if late else 1.0, D2: "無い" if late else 10.0})
    _ex_day(w, adj, ex_rt)
    w.account()
    w.lot("a1", A, "margin_short", 100, 100_000, D1)
    _settle(w, D2)
    after = _lots(w, "qty")[0][0]
    if late:
        assert _lots(w, "premium") == [(0,)]
        w.fees(D1, {A: 1.0})
        w.fees(D2, {A: 10.0})
    _settle(w, D3)
    assert after == {0.5: 200, 2 / 3: 100, 10.0: 10}[adj]
    assert _lots(w, "premium") == [(-(through_split + 10 * after),)]


@pytest.mark.parametrize("trade_type,price,gain", [("margin_long", 1_200.5, 60_150), ("margin_short", 1_200.5, -60_150)])
def test_force_liquidation_settles_one_side_of_the_lots(w, trade_type, price, gain) -> None:
    w.prices(A, 1000.0)
    w.account()
    other = "margin_short" if trade_type == "margin_long" else "margin_long"
    w.lot("a1", A, trade_type, 300, 300_000, D0)
    w.lot("a1", A, other, 100, 100_000, D0)
    close = _place(w, trade_type, CLOSE[trade_type], 100, jst(D1, "08:00"))
    done = settlement.liquidate(w.paper, "a1", A, price, D1, "TOB", jst(D1, "08:30"), trade_type)
    days = 2
    cost = math.floor(300_000 * (margin.BUY_INTEREST_RATE if trade_type == "margin_long" else margin.STOCK_LOAN_RATE) * days / 365)
    assert done == {"account_id": "a1", "code": A, "trade_type": trade_type, "qty": 300, "price": price, "difference": gain, "costs": cost,
                    "realized": gain - cost, "cancelled_closes": 1}
    assert _order(w, close)[0] == "cancelled" and "TOB" in _order(w, close)[2]
    assert _lots(w, "trade_type") == [(other,)]
    assert _ledger(w)[:2] == [("margin_settlement", gain), (margin.CARRY[trade_type][0], -cost)]
    assert w.query("SELECT kind, trade_type, qty_before, qty_after, price FROM pt_corporate_actions") == [("liquidation", trade_type, 300, 0, price)]
    with pytest.raises(orders.Rejected, match="持っていない"):
        settlement.liquidate(w.paper, "a1", A, price, D1, "TOB", jst(D1, "08:31"), trade_type)
    with pytest.raises(orders.Rejected, match="建日"):
        settlement.liquidate(w.paper, "a1", A, price, SESSIONS[0], "TOB", jst(D1, "08:31"), other)


def test_cash_liquidation_leaves_margin_orders_alone(w) -> None:
    w.prices(A, 1000.0)
    w.account()
    _hold(w, 100, A)
    w.lot("a1", A, "margin_long", 100, 100_000, D0)
    close = _place(w, "margin_long", "sell", 100, jst(D1, "08:00"))
    assert settlement.liquidate(w.paper, "a1", A, 1_100.0, D1, "TOB", jst(D1, "08:30"))["cancelled_sells"] == 0
    assert _order(w, close)[0] == "open"


def test_a_squeeze_beyond_the_whole_account_still_settles(w) -> None:
    _called(w, 5_000.0, ("margin_short", 1_000, 1_000_000), cash=1_000_000)
    _settle(w, D1)
    nav, drawdown, cum = w.query("SELECT nav, max_drawdown, cum_return FROM pt_daily_nav")[0]
    assert nav < 0 and drawdown > 1 and cum < -1
    w.bars(A, D2, [("09:00", 5_000.0, 100_000)])
    _settle(w, D2)
    assert w.query("SELECT cash < 0, margin_call FROM pt_daily_nav ORDER BY date DESC LIMIT 1") == [(1, 0)]


def test_a_failure_midway_leaves_the_lots_untouched(w, monkeypatch) -> None:
    w.prices(A, 1000.0)
    w.bars(A, D1, [("09:00", 1000.0, 100_000)])
    _fees(w, {D0: 1.0})
    w.account()
    w.lot("a1", A, "margin_short", 100, 100_000, D0)
    _place(w, "margin_short", "buy", 100, jst(D1, "08:00"))
    before = w.dump()

    def boom(*_args, **_kw):
        raise RuntimeError("crash before NAV")

    monkeypatch.setattr(settlement, "_nav", boom)
    with pytest.raises(RuntimeError):
        settlement.settle_day(w.paper, w.market, "a1", D1, w.days(), w.log)
    assert w.dump() == before


def test_views_show_the_same_numbers_as_the_settled_day(w) -> None:
    w.prices(A, 1000.0, days=SESSIONS[:4])
    _fees(w, {D0: 1.0})
    w.account()
    _hold(w, 100, A)
    w.lot("a1", A, "margin_short", 200, 190_000, D0)
    _settle(w, D1)
    nav, pnl, ratio = w.query("SELECT nav, margin_pnl, maintenance_ratio FROM pt_daily_nav")[0]
    _place(w, "margin_short", "buy", 100, jst(D1, "16:00"))
    shown = views.margin_summary(w.paper, w.market, "a1", D1)
    assert (shown["margin_pnl"], shown["last_settled"]) == (pnl, {"date": D1.isoformat(), "maintenance_ratio": ratio, "margin_call": False})
    assert shown["closable"] == [{"code": A, "trade_type": "margin_short", "qty": 100}]
    [lot] = shown["lots"]
    assert (lot["entry_price"], lot["difference"], lot["premium"], lot["unrealized"]) == (950.0, -10_000, -200, pnl)
    summary = views.summary(w.paper, w.market, "a1", D1)
    assert (summary["nav"], summary["buying_power"]) == (nav, shown["buying_power"])
    assert views.positions(w.paper, w.market, "a1")[0]["sellable"] == 100
