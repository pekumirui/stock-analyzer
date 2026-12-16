from __future__ import annotations

import itertools
import math
from datetime import date

import pytest
from sqlalchemy import insert

from app.market.price_limit import price_limit
from app.paper_trade import accounts, orders
from app.paper_trade.db import Position
from app.paper_trade.schedule import schedule
from tests.paper_trade.conftest import World, jst

CODE = "72030"
CLOSE = 1000.0
BEFORE = date(2026, 3, 19)
DAY = date(2026, 3, 23)
PRE_OPEN = jst(DAY, "08:00")


@pytest.fixture
def w(world: World) -> World:
    world.stock_row(CODE)
    world.prices(CODE, CLOSE)
    return world


def _hold(w: World, account_id: str, qty: int, code: str = CODE) -> None:
    if qty:
        with w.paper.begin() as conn:
            conn.execute(insert(Position).values(account_id=account_id, code=code, trade_type="cash", qty=qty,
                                                 avg_cost=900, opened_date=BEFORE))


def _req(side: str, qty: int, order_type: str = "market", limit: float | None = None, code: str = CODE):
    return orders.OrderRequest(code, side, qty, order_type, limit, "検証")


def _place(w: World, account_id: str, req, now=PRE_OPEN):
    return orders.place(w.paper, w.market, account_id, req, now)


MARKET_RESERVE = math.ceil((CLOSE + price_limit(CLOSE)) * 100)


@pytest.mark.parametrize("order_type,limit,bps,expected", [
    ("market", None, 0.0, MARKET_RESERVE),
    ("market", None, 5.0, math.ceil(MARKET_RESERVE * 1.0005)),
    ("market", None, 12.5, math.ceil(MARKET_RESERVE * 1.00125)),
    ("limit", 950.0, 0.0, 95_000),
    ("limit", 950.0, 5.0, math.ceil(95_000 * 1.0005)),
    ("limit", 950.5, 5.0, math.ceil(95_050 * 1.0005)),
    ("limit", 1_500.0, 5.0, math.ceil(150_000 * 1.0005)),
])
def test_buy_reserves_limit_or_stop_high_times_qty_with_slippage(w, order_type, limit, bps, expected) -> None:
    acct = w.account(slippage_bps=bps)
    placed = _place(w, acct, _req("buy", 100, order_type, limit))
    assert placed["reserved_cash"] == expected
    assert w.query("SELECT reserved_cash, status FROM pt_orders") == [(expected, "open")]


def test_market_reserve_uses_the_last_close_before_the_session(world) -> None:
    world.stock_row("67580")
    for day, close in ((date(2026, 3, 18), 5_000.0), (BEFORE, CLOSE), (DAY, 7_000.0)):
        world.price("67580", day, close)
    placed = _place(world, world.account(), _req("buy", 100, code="67580"))
    assert placed["last_close"] == {"date": BEFORE.isoformat(), "close": CLOSE}
    assert placed["reserved_cash"] == MARKET_RESERVE


@pytest.mark.parametrize("category,accepted", [("011", True), ("013", False), ("014", False), (None, False)])
def test_only_domestic_common_stock(world, category, accepted) -> None:
    world.stock_row("13050", category)
    world.price("13050", BEFORE, 2_000.0)
    acct = world.account()
    if accepted:
        assert _place(world, acct, _req("buy", 100, code="13050"))["code"] == "13050"
    else:
        with pytest.raises(orders.Rejected, match="対象外"):
            _place(world, acct, _req("buy", 100, code="13050"))


@pytest.mark.parametrize("raw,code", [("7203", "72030"), ("72030", "72030"), (" 7203 ", "72030")])
def test_four_letter_codes_get_the_trailing_zero(w, raw, code) -> None:
    assert _place(w, w.account(), _req("buy", 100, code=raw))["code"] == code


@pytest.mark.parametrize("raw", ["", "720", "720300", "7203.T", "99999"])
def test_unknown_or_malformed_codes_are_rejected(w, raw) -> None:
    with pytest.raises(orders.Rejected):
        _place(w, w.account(), _req("buy", 100, code=raw))


@pytest.mark.parametrize("field,value,match", [
    ("side", "short", "side"), ("order_type", "stop", "order_type"), ("qty", 0, "qty"), ("qty", -100, "qty"),
    ("qty", 100.0, "qty"), ("qty", True, "qty"), ("reason", "  ", "reason"),
])
def test_malformed_requests_are_rejected(w, field, value, match) -> None:
    req = {"code": CODE, "side": "buy", "qty": 100, "order_type": "market", "limit_price": None, "reason": "検証", field: value}
    with pytest.raises(orders.Rejected, match=match):
        _place(w, w.account(), orders.OrderRequest(**req))


@pytest.mark.parametrize("order_type,limit,ok", [
    ("limit", None, False), ("limit", 0, False), ("limit", -1.0, False), ("limit", 990.0, True),
    ("market", 990.0, False), ("market", None, True),
])
def test_limit_price_goes_with_limit_orders_only(w, order_type, limit, ok) -> None:
    acct = w.account()
    if ok:
        _place(w, acct, _req("buy", 100, order_type, limit))
    else:
        with pytest.raises(orders.Rejected):
            _place(w, acct, _req("buy", 100, order_type, limit))


@pytest.mark.parametrize("qty", [1, 50, 99, 100, 101, 150, 200, 1_000])
def test_buys_are_whole_lots(w, qty) -> None:
    acct = w.account(cash=100_000_000)
    if qty % 100 == 0:
        assert _place(w, acct, _req("buy", qty))["qty"] == qty
    else:
        with pytest.raises(orders.Rejected, match="100 株単位"):
            _place(w, acct, _req("buy", qty))


@pytest.mark.parametrize("held,pending,qty", list(itertools.product(
    (0, 50, 100, 150, 250), (0, 50, 100), (50, 100, 150, 200, 250, 300))))
def test_sell_needs_sellable_shares_and_whole_lots_except_the_odd_part(w, held, pending, qty) -> None:
    acct = w.account()
    _hold(w, acct, held)
    if pending:
        try:
            _place(w, acct, _req("sell", pending))
        except orders.Rejected:
            pending = 0
    sellable = held - pending
    expected = qty <= sellable and qty % 100 in (0, sellable % 100)
    if expected:
        assert _place(w, acct, _req("sell", qty))["qty"] == qty
    else:
        with pytest.raises(orders.Rejected):
            _place(w, acct, _req("sell", qty))


@pytest.mark.parametrize("cash,reserved_before,ok", [
    (MARKET_RESERVE, 0, True), (MARKET_RESERVE - 1, 0, False),
    (2 * MARKET_RESERVE, MARKET_RESERVE, True), (2 * MARKET_RESERVE - 1, MARKET_RESERVE, False),
])
def test_buying_power_is_cash_minus_open_reservations(w, cash, reserved_before, ok) -> None:
    acct = w.account(cash=cash)
    if reserved_before:
        _place(w, acct, _req("buy", 100))
    if ok:
        _place(w, acct, _req("buy", 100))
    else:
        with pytest.raises(orders.Rejected, match="買付余力"):
            _place(w, acct, _req("buy", 100))


def test_cancelled_orders_release_their_reservation(w) -> None:
    acct = w.account(cash=MARKET_RESERVE)
    first = _place(w, acct, _req("buy", 100))
    with pytest.raises(orders.Rejected):
        _place(w, acct, _req("buy", 100))
    orders.cancel(w.paper, acct, first["order_id"], jst(DAY, "08:30"))
    _place(w, acct, _req("buy", 100))


SEQUENCES = [seq for n in (1, 2, 3, 4) for seq in itertools.product("BS", repeat=n)]


def _wash_free(held: int, lots: int, seq: tuple[str, ...]) -> list[bool]:
    shares, spare, out = held, lots, []
    for step in seq:
        if step == "B":
            out.append(spare >= 1)
            spare -= out[-1]
        else:
            out.append(shares >= 100)
            shares -= 100 * out[-1]
    return out


@pytest.mark.parametrize("held,lots,seq", list(itertools.product((0, 100, 200), (0, 1, 2), SEQUENCES)))
def test_same_day_round_trips_never_reuse_unsettled_shares_or_proceeds(w, held, lots, seq) -> None:
    acct = w.account(cash=max(lots * MARKET_RESERVE, 1))
    _hold(w, acct, held)
    accepted: list[bool] = []
    for step in seq:
        try:
            _place(w, acct, _req("buy" if step == "B" else "sell", 100))
            accepted.append(True)
        except orders.Rejected as exc:
            other = "S" if step == "B" else "B"
            if any(s == other and ok for s, ok in zip(seq, accepted)):
                assert "差金決済" in str(exc)
            accepted.append(False)
    assert accepted == _wash_free(held, lots, seq)


def test_buy_sell_buy_with_cash_for_one_lot_rejects_the_rebuy_as_wash_trading(w) -> None:
    acct = w.account(cash=MARKET_RESERVE)
    _place(w, acct, _req("buy", 100))
    with pytest.raises(orders.Rejected, match="差金決済"):
        _place(w, acct, _req("sell", 100))
    _hold(w, acct, 100)
    _place(w, acct, _req("sell", 100))
    with pytest.raises(orders.Rejected, match="差金決済"):
        _place(w, acct, _req("buy", 100))


@pytest.mark.parametrize("received", [
    jst(date(2026, 3, 19), "15:24:59"), jst(date(2026, 3, 19), "15:25"), jst(date(2026, 3, 20), "10:00"),
    jst(date(2026, 3, 22), "23:00"), jst(DAY, "08:59:59"), jst(DAY, "09:00"), jst(DAY, "11:29:59"), jst(DAY, "11:30"),
    jst(DAY, "12:29:59"), jst(DAY, "12:30"), jst(DAY, "15:24:59"), jst(DAY, "15:25"),
])
def test_orders_carry_the_window_of_their_receipt(w, received) -> None:
    acct = w.account(opened=date(2026, 3, 19))
    placed = _place(w, acct, _req("buy", 100), received)
    window = schedule(received, w.market.trading_days(date(2026, 5, 1)))
    assert placed["session_date"] == window.session_date.isoformat()
    assert placed["start_at"] == window.start_at.isoformat()
    assert placed["cancel_until"] == (window.cancel_until.isoformat() if window.cancel_until else None)


def test_holiday_receipt_targets_the_next_session(w) -> None:
    placed = _place(w, w.account(opened=date(2026, 3, 19)), _req("buy", 100), jst(date(2026, 3, 20), "10:00"))
    assert placed["session_date"] == "2026-03-23"
    assert placed["cancel_until"] == "2026-03-23T08:59:59+09:00"


@pytest.mark.parametrize("received,now,ok", [
    (jst(DAY, "08:00"), jst(DAY, "08:59:59"), True),
    (jst(DAY, "08:00"), jst(DAY, "09:00"), False),
    (jst(DAY, "11:40"), jst(DAY, "12:29:59"), True),
    (jst(DAY, "11:40"), jst(DAY, "12:30"), False),
    (jst(DAY, "10:00"), jst(DAY, "10:00:01"), False),
    (jst(DAY, "13:00"), jst(DAY, "13:00"), False),
])
def test_cancel_until_the_window_opens(w, received, now, ok) -> None:
    acct = w.account()
    placed = _place(w, acct, _req("buy", 100), received)
    if ok:
        assert orders.cancel(w.paper, acct, placed["order_id"], now)["status"] == "cancelled"
        assert w.query("SELECT status FROM pt_orders") == [("cancelled",)]
    else:
        with pytest.raises(orders.Rejected, match="取消期限"):
            orders.cancel(w.paper, acct, placed["order_id"], now)


def test_cancel_only_own_open_orders(w) -> None:
    mine, other = w.account("a1"), w.account("a2")
    placed = _place(w, mine, _req("buy", 100))
    with pytest.raises(orders.Rejected, match="注文が無い"):
        orders.cancel(w.paper, other, placed["order_id"], jst(DAY, "08:30"))
    orders.cancel(w.paper, mine, placed["order_id"], jst(DAY, "08:30"))
    with pytest.raises(orders.Rejected, match="cancelled"):
        orders.cancel(w.paper, mine, placed["order_id"], jst(DAY, "08:31"))


def test_suspended_accounts_cannot_order(w) -> None:
    acct = w.account()
    accounts.set_status(w.paper, acct, "suspended")
    with pytest.raises(orders.Rejected, match="止まっている"):
        _place(w, acct, _req("buy", 100))


def test_orders_before_the_opening_session_are_rejected(w) -> None:
    acct = w.account(opened=date(2026, 3, 24))
    with pytest.raises(orders.Rejected, match="開設日"):
        _place(w, acct, _req("buy", 100))
