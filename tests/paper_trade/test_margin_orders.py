from __future__ import annotations

import itertools
import math
from datetime import date
from fractions import Fraction

import pytest
from sqlalchemy import insert, update

from app.market.price_limit import price_limit
from app.models import Stock
from app.paper_trade import book, orders
from app.paper_trade.db import DailyNav, Order, Position
from tests.paper_trade.conftest import World, jst

CODE, STOCK = "72030", "67580"
CLOSE = 1000.0
BEFORE, DAY, NEXT = date(2026, 3, 19), date(2026, 3, 23), date(2026, 3, 24)
PRE_OPEN = jst(DAY, "08:00")
STOP_HIGH = CLOSE + price_limit(CLOSE)
OPEN = {"margin_long": "buy", "margin_short": "sell"}
CLOSE_SIDE = {"margin_long": "sell", "margin_short": "buy"}


@pytest.fixture
def w(world: World) -> World:
    world.stock_row(CODE)
    world.margin_type(CODE, "貸借")
    world.prices(CODE, CLOSE)
    world.stock_row(STOCK)
    world.prices(STOCK, 500.0)
    return world


def _place(w: World, trade_type: str, side: str, qty: int = 100, limit: float | None = None, code: str = CODE, now=PRE_OPEN,
           acct: str = "a1") -> dict:
    req = orders.OrderRequest(code, side, qty, "market" if limit is None else "limit", limit, "検証", trade_type)
    return orders.place(w.paper, w.market, acct, req, now)


def _hold(w: World, qty: int, code: str = STOCK) -> None:
    with w.paper.begin() as conn:
        conn.execute(insert(Position).values(account_id="a1", code=code, qty=qty, avg_cost=400, opened_date=BEFORE))


def _collateral(w: World, session: date = DAY):
    with w.paper.connect() as conn:
        return book.collateral(conn, w.market, "a1", session)


REGULATIONS = {None: None, "売り禁": ("001", 0, 1), "003": ("003", 1, 0), "004": ("004", 1, 0), "005": ("005", 1, 0), "006": ("006", 1, 0)}
RATE = {None: (0.3, 0.0), "売り禁": (0.3, 0.0), "003": (0.5, 0.2), "004": (0.7, 0.4), "005": (0.9, 0.6)}


@pytest.mark.parametrize("margin_type,trade_type,opens,regulation", list(itertools.product(
    ("貸借", "信用", "その他"), ("cash", "margin_long", "margin_short"), (True, False), REGULATIONS)))
def test_which_trades_are_open_under_each_class_and_regulation(world, margin_type, trade_type, opens, regulation) -> None:
    w = world
    w.stock_row(CODE)
    w.margin_type(CODE, margin_type)
    w.prices(CODE, CLOSE)
    if regulation:
        w.alert(CODE, BEFORE, *REGULATIONS[regulation])
    w.account()
    if trade_type == "cash":
        side = "buy" if opens else "sell"
        _hold(w, 100, CODE)
    else:
        side = (OPEN if opens else CLOSE_SIDE)[trade_type]
        if not opens:
            w.lot("a1", CODE, trade_type, 100, 100_000, BEFORE)
    blocked = opens and (
        (trade_type == "margin_long" and (margin_type == "その他" or regulation == "006"))
        or (trade_type == "margin_short" and (margin_type != "貸借" or regulation in ("006", "売り禁"))))
    if blocked:
        with pytest.raises(orders.Rejected, match="貸借区分|規制|売り禁"):
            _place(w, trade_type, side)
        return
    placed = _place(w, trade_type, side)
    if trade_type == "cash" or not opens:
        assert w.query("SELECT reserved_margin, reserved_margin_cash, margin_rate FROM pt_orders ORDER BY order_id DESC LIMIT 1") == [(0, 0, None)]
        assert ("margin_rate" in placed) is (trade_type != "cash")
        return
    rate, cash_rate = RATE[regulation]
    assert (placed["margin_rate"], placed["reserved_margin"], placed["reserved_margin_cash"], placed["reserved_cash"]) == (
        rate, round(STOP_HIGH * 100 * rate), round(STOP_HIGH * 100 * cash_rate), 0)


@pytest.mark.parametrize("interval,listed,ok", [
    ("貸借", "その他", True), (None, "貸借", True), (None, "その他", False), (None, None, False), ("missing", "貸借", True), ("その他", "貸借", False),
])
def test_the_class_on_the_session_wins_and_the_current_list_fills_the_gap(world, interval, listed, ok) -> None:
    w = world
    w.stock_row(CODE, margin_type=listed)
    w.prices(CODE, CLOSE)
    if interval != "missing":
        w.margin_type(CODE, "その他" if ok else "貸借", end=DAY)
        w.margin_type(CODE, interval, start=DAY)
    w.account()
    if ok:
        _place(w, "margin_short", "sell")
    else:
        with pytest.raises(orders.Rejected, match="貸借区分"):
            _place(w, "margin_short", "sell")


def test_only_common_stock_can_be_opened_but_lots_can_always_be_closed(w) -> None:
    w.account()
    w.lot("a1", CODE, "margin_short", 100, 100_000, BEFORE)
    with w.stock.begin() as conn:
        conn.execute(update(Stock).where(Stock.code == CODE).values(product_category="013"))
    with pytest.raises(orders.Rejected, match="対象外"):
        _place(w, "margin_short", "sell")
    _place(w, "margin_short", "buy")


@pytest.mark.parametrize("trade_type,limit,bps,price", [
    ("margin_long", None, 0.0, STOP_HIGH),
    ("margin_long", 950.0, 0.0, 950),
    ("margin_long", 950.5, 12.5, Fraction("950.5") * Fraction("1.00125")),
    ("margin_short", None, 5.0, Fraction(STOP_HIGH) * Fraction("1.0005")),
    ("margin_short", 1010.0, 0.0, STOP_HIGH),
    ("margin_short", 900.0, 5.0, Fraction(STOP_HIGH) * Fraction("1.0005")),
    ("margin_short", STOP_HIGH + 100, 0.0, STOP_HIGH + 100),
])
def test_openings_reserve_the_worst_fill_price_times_the_rate(w, trade_type, limit, bps, price) -> None:
    w.account(slippage_bps=bps)
    placed = _place(w, trade_type, OPEN[trade_type], 300, limit)
    assert placed["reserved_margin"] == math.ceil(math.ceil(Fraction(price) * 300) * Fraction("0.3"))


@pytest.mark.parametrize("qty", [1, 50, 99, 100, 150, 200])
@pytest.mark.parametrize("trade_type", OPEN)
def test_openings_are_whole_lots(w, trade_type, qty) -> None:
    w.account()
    if qty % 100 == 0:
        assert _place(w, trade_type, OPEN[trade_type], qty)["qty"] == qty
    else:
        with pytest.raises(orders.Rejected, match="100 株単位"):
            _place(w, trade_type, OPEN[trade_type], qty)


@pytest.mark.parametrize("trade_type", OPEN)
@pytest.mark.parametrize("held,pending,qty", list(itertools.product((0, 50, 100, 150, 250), (0, 50, 100), (50, 100, 150, 200, 250, 300))))
def test_closes_stay_within_the_open_lots_and_take_the_odd_part_whole(w, trade_type, held, pending, qty) -> None:
    w.account()
    if held:
        w.lot("a1", CODE, trade_type, held, held * 1000, BEFORE)
    side = CLOSE_SIDE[trade_type]
    if pending:
        try:
            _place(w, trade_type, side, pending)
        except orders.Rejected:
            pending = 0
    closable = held - pending
    if qty <= closable and qty % 100 in (0, closable % 100):
        assert _place(w, trade_type, side, qty)["qty"] == qty
    else:
        with pytest.raises(orders.Rejected, match="返済"):
            _place(w, trade_type, side, qty)


def test_closes_see_only_lots_of_the_same_trade_type_and_code(w) -> None:
    w.account()
    w.lot("a1", CODE, "margin_long", 100, 100_000, BEFORE)
    _hold(w, 100, CODE)
    for trade_type, side, code in (("margin_short", "buy", CODE), ("margin_long", "sell", STOCK)):
        with pytest.raises(orders.Rejected, match="返済できる建玉"):
            _place(w, trade_type, side, code=code)
    _place(w, "margin_long", "sell")
    _place(w, "cash", "sell")
    with pytest.raises(orders.Rejected, match="返済できる建玉"):
        _place(w, "margin_long", "sell")
    with pytest.raises(orders.Rejected, match="売却可能株数"):
        _place(w, "cash", "sell")


def test_a_position_opened_today_cannot_be_closed_today(w) -> None:
    w.account()
    _place(w, "margin_long", "buy")
    with pytest.raises(orders.Rejected, match="約定前の新規 100 株は夜間精算"):
        _place(w, "margin_long", "sell")


@pytest.mark.parametrize("already,kind,qty,ok", [
    (0, "market", 5_000, True), (0, "market", 5_100, False), (0, "limit", 5_100, True),
    (3_000, "market", 2_000, True), (3_000, "market", 2_100, False), (3_000, "limit", 2_100, True),
    (6_000, "market", 100, False), (6_000, "limit", 100, True),
])
def test_market_shorts_stop_at_50_lots_of_the_day_and_stock(w, already, kind, qty, ok) -> None:
    w.stock_row("99990")
    w.margin_type("99990", "貸借")
    w.prices("99990", CLOSE)
    w.account(cash=1_000_000_000)
    _place(w, "margin_short", "sell", 5_000, code="99990")
    _place(w, "margin_short", "sell", 5_000, now=jst(DAY, "16:00"))
    cancelled = _place(w, "margin_short", "sell", 5_000)
    orders.cancel(w.paper, "a1", cancelled["order_id"], PRE_OPEN)
    if already:
        _place(w, "margin_short", "sell", already, 1_000.0)
    if ok:
        _place(w, "margin_short", "sell", qty, 1_000.0 if kind == "limit" else None)
    else:
        with pytest.raises(orders.Rejected, match="51 単元以上"):
            _place(w, "margin_short", "sell", qty)


def test_a_margin_buy_of_51_lots_may_be_a_market_order(w) -> None:
    w.account(cash=100_000_000)
    _place(w, "margin_long", "buy", 5_100)


@pytest.mark.parametrize("cash,ok", [(300_000, True), (299_999, False)])
def test_openings_need_a_deposit_of_300_000_yen(w, cash, ok) -> None:
    w.account(cash=cash)
    if ok:
        _place(w, "margin_long", "buy")
    else:
        with pytest.raises(orders.Rejected, match="300,000 円に届かない"):
            _place(w, "margin_long", "buy")


def test_stock_counts_at_80_percent_toward_the_deposit(w) -> None:
    w.account(cash=100_000)
    with pytest.raises(orders.Rejected, match="受入保証金"):
        _place(w, "margin_long", "buy")
    _hold(w, 500)
    assert _collateral(w).deposit == 100_000 + 500 * 500 * 80 // 100
    _place(w, "margin_long", "buy", 700, 1_000.0)
    assert _collateral(w).power == 300_000 - 210_000
    with pytest.raises(orders.Rejected, match="委託保証金余力"):
        _place(w, "margin_long", "buy", 400, 1_000.0)
    _place(w, "margin_long", "buy", 300, 1_000.0)
    assert _collateral(w).power == 0


def test_regulated_stocks_need_cash_for_part_of_the_margin(w) -> None:
    w.alert(CODE, BEFORE, "005", 1)
    w.account(cash=100_000)
    _hold(w, 5_000)
    with pytest.raises(orders.Rejected, match="現金の保証金"):
        _place(w, "margin_long", "buy", 200, 1_000.0)
    _place(w, "margin_long", "buy", 100, 1_000.0)
    c = _collateral(w)
    assert (c.reserved_margin, c.reserved_margin_cash, c.cash_power) == (90_000, 60_000, 40_000)
    with pytest.raises(orders.Rejected, match="余力 40,000 円"):
        _place(w, "cash", "buy", 100, 500.0, STOCK)


def test_cash_buying_power_shrinks_only_while_margin_is_in_use(w) -> None:
    w.account(cash=1_000_000)
    first = _place(w, "margin_short", "sell", 1_000, 1_000.0)
    free = 1_000_000 - round(STOP_HIGH * 1_000 * 0.3)
    assert _collateral(w).buying_power == free
    with pytest.raises(orders.Rejected, match="買付余力"):
        _place(w, "cash", "buy", math.floor(free / 500 / 100) * 100 + 100, 500.0, STOCK)
    orders.cancel(w.paper, "a1", first["order_id"], PRE_OPEN)
    _place(w, "cash", "buy", 2_000, 500.0, STOCK)


def test_unrealized_losses_shrink_the_power_but_profits_do_not_grow_it(w) -> None:
    w.account(cash=1_000_000)
    w.lot("a1", CODE, "margin_long", 1_000, 1_100_000, BEFORE)
    c = _collateral(w)
    assert (c.unrealized, c.power) == (-100_000, 1_000_000 - 100_000 - c.costs - 330_000)
    w.lot("a1", STOCK, "margin_short", 1_000, 900_000, BEFORE)
    c = _collateral(w)
    assert (c.unrealized, c.deposit) == (300_000, 1_000_000 - c.costs)


@pytest.mark.parametrize("lot,first,second,ok", [
    (None, 1_000, 1_000, True), (400_000, 1_000, 0, True), (1_600_000, 1_000, 0, True), (1_600_000, 1_000, 1_000, False), (3_000_000, 1_000, 0, False),
])
def test_pledged_stock_cannot_be_sold_below_the_required_margin(w, lot, first, second, ok) -> None:
    w.account(cash=100_000)
    _hold(w, 2_000)
    if lot:
        w.lot("a1", CODE, "margin_long", lot // 1000, lot, BEFORE)
    else:
        assert not _collateral(w).engaged
    steps = [q for q in (first, second) if q]
    for i, qty in enumerate(steps):
        if ok or i < len(steps) - 1:
            _place(w, "cash", "sell", qty, code=STOCK)
        else:
            with pytest.raises(orders.Rejected, match="代用有価証券"):
                _place(w, "cash", "sell", qty, code=STOCK)


def test_the_pledge_is_the_same_whichever_order_comes_first(w) -> None:
    w.account(cash=100_000)
    _hold(w, 2_000)
    _place(w, "cash", "sell", 1_000, code=STOCK)
    c = _collateral(w)
    assert c.substitute == 1_000 * 500 * 80 // 100
    with pytest.raises(orders.Rejected, match="委託保証金余力"):
        _place(w, "margin_long", "buy", 1_700, 1_000.0)


@pytest.mark.parametrize("trade_type,side,ok", [
    ("cash", "buy", False), ("margin_long", "buy", False), ("margin_short", "sell", False), ("cash", "sell", True), ("margin_long", "sell", True),
])
def test_a_margin_call_stops_new_buys_and_openings_until_a_later_day_clears_it(w, trade_type, side, ok) -> None:
    w.account()
    _hold(w, 100)
    w.lot("a1", CODE, "margin_long", 100, 100_000, BEFORE)
    row = {"account_id": "a1", "cash": 0, "market_value": 0, "nav": 0, "topix_close": 1.0, "cum_return": 0.0, "topix_return": 0.0,
           "alpha_annualized": 0.0, "max_drawdown": 0.0}
    with w.paper.begin() as conn:
        conn.execute(insert(DailyNav), [{**row, "date": date(2026, 3, 18), "margin_call": False}, {**row, "date": BEFORE, "margin_call": True}])
    code = STOCK if trade_type == "cash" else CODE
    if ok:
        _place(w, trade_type, side, code=code)
        return
    with pytest.raises(orders.Rejected, match="追証"):
        _place(w, trade_type, side, code=code)
    with w.paper.begin() as conn:
        conn.execute(insert(DailyNav), [{**row, "date": DAY, "margin_call": False}])
    _place(w, trade_type, side, code=code, now=jst(DAY, "16:00"))


def test_forced_closes_cannot_be_cancelled(w) -> None:
    w.account()
    with w.paper.begin() as conn:
        conn.execute(insert(Order).values(
            account_id="a1", code=CODE, trade_type="margin_long", side="sell", order_type="market", qty=100, reason="追証の強制決済",
            received_at=orders.naive(PRE_OPEN), session_date=DAY, start_at=orders.naive(jst(DAY, "09:00")), origin="margin_call"))
    with pytest.raises(orders.Rejected, match="取り消せない（追証の強制決済）"):
        orders.cancel(w.paper, "a1", 1, PRE_OPEN)


def test_cancelling_an_opening_returns_its_margin(w) -> None:
    w.account()
    placed = _place(w, "margin_short", "sell")
    done = orders.cancel(w.paper, "a1", placed["order_id"], PRE_OPEN)
    assert done == {"order_id": placed["order_id"], "status": "cancelled", "released_cash": 0, "released_margin": placed["reserved_margin"]}
    assert not _collateral(w).engaged


@pytest.mark.parametrize("trade_type", ["margin", "short", "", None])
def test_unknown_trade_types_are_rejected(w, trade_type) -> None:
    w.account()
    with pytest.raises(orders.Rejected, match="trade_type"):
        _place(w, trade_type, "buy")


@pytest.mark.parametrize("adj,ex_rt", [(0.5, "1"), (1 / 3, "1"), (10.0, "2")])
@pytest.mark.parametrize("settled", [False, True])
def test_holdings_are_valued_in_their_own_share_units_until_the_split_is_settled(world, adj, ex_rt, settled) -> None:
    w = world
    w.stock_row(CODE)
    w.price(CODE, BEFORE, CLOSE)
    w.price(CODE, DAY, CLOSE * adj, adj=adj, ex_rt=ex_rt)
    w.account()
    qty = round(300 / adj) if settled else 300
    _hold(w, qty, CODE)
    w.lot("a1", CODE, "margin_long", qty, 300_000, BEFORE)
    if settled:
        with w.paper.begin() as conn:
            conn.execute(insert(DailyNav).values(account_id="a1", date=DAY, cash=0, market_value=0, nav=0, topix_close=1.0, cum_return=0.0,
                                                 topix_return=0.0, alpha_annualized=0.0, max_drawdown=0.0))
    c = _collateral(w, NEXT)
    assert (c.substitute, c.unrealized, c.long_value) == pytest.approx((240_000, 0, 300_000), abs=1)


def test_a_split_day_without_trades_still_values_the_adjusted_shares(world) -> None:
    w = world
    w.stock_row(CODE)
    w.price(CODE, BEFORE, CLOSE)
    w.price(CODE, DAY, None, volume=0, adj=0.5, ex_rt="1")
    w.account()
    w.lot("a1", CODE, "margin_short", 200, 100_000, BEFORE)
    with w.paper.connect() as conn:
        assert book.collateral_at_close(conn, w.market, "a1", DAY).unrealized == 0
