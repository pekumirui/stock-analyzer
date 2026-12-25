from __future__ import annotations

import random
import sys
from collections import Counter
from contextlib import suppress
from datetime import date
from itertools import accumulate
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))

from alert_patterns import should_page

from app.paper_trade import book, lot_delivery, margin, margin_settlement, orders, settlement, tax, views
from tests.paper_trade.conftest import OPENED, SESSIONS, World, jst

A, B = "72030", "67580"
D0, D1, D2, D3, D4 = SESSIONS[2:7]
CUM, RECORD = date(2026, 3, 27), date(2026, 3, 31)
LONG, SHORT = "margin_long", "margin_short"
CLOSE = {LONG: "sell", SHORT: "buy"}


@pytest.fixture
def w(world: World) -> World:
    for code in (A, B):
        world.stock_row(code)
        world.margin_type(code, "貸借")
    for d in SESSIONS:
        world.fees(d)
        world.alert("99990", d, "002")
        world.stops(d)
    return world


def _deliver(w: World, lot_id: int, qty: int, when=None) -> dict:
    return lot_delivery.deliver(w.paper, w.market, "a1", lot_id, qty, "検証", when or jst(D1, "06:00"))


def _place(w: World, trade_type: str, side: str, qty: int, when, code: str = A) -> int:
    return orders.place(w.paper, w.market, "a1", orders.OrderRequest(code, side, qty, "market", None, "検証", trade_type), when)["order_id"]


def _settle(w: World, day: date) -> settlement.Outcome:
    out = settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log)
    once = w.dump()
    settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log)
    assert w.dump() == once
    return out


def _order(w: World, order_id: int, columns: str = "status, closed_reason") -> tuple:
    return w.query(f"SELECT {columns} FROM pt_orders WHERE order_id = ?", order_id)[0]


def _ledger(w: World) -> list[tuple[str, int]]:
    return w.query("SELECT kind, amount FROM pt_cash_ledger WHERE kind != 'deposit' ORDER BY entry_id")


def _nav(w: World, day: date) -> int:
    return w.query("SELECT nav FROM pt_daily_nav WHERE date = ?", day.isoformat())[0][0]


def _collateral(w: World, session: date):
    with w.paper.connect() as conn:
        return book.collateral(conn, w.market, "a1", session)


def _flat(w: World, a: float = 1100.0, b: float = 500.0) -> None:
    w.prices(A, a)
    w.prices(B, b)


def test_genbiki_turns_the_lot_into_stock_that_cost_the_contract_plus_interest(w) -> None:
    _flat(w)
    w.account()
    w.hold("a1", A, 100, 500)
    lot = w.lot("a1", A, LONG, 1000, 1_000_000, required_margin=500_000, required_cash=200_000)
    placed = _deliver(w, lot, 300)
    assert (placed["action"], placed["cash_change"], placed["reserved_cash"]) == ("現引き", -300_046, 300_046)
    assert (placed["session_date"], placed["cancel_until"], placed["settles_on"]) == ("2026-03-24", "2026-03-24T06:29:59+09:00", "2026-03-26")
    _settle(w, D1)
    assert _ledger(w) == [("take_delivery", -300_000), ("margin_interest", -46)]
    assert w.query("SELECT code, qty, avg_cost, opened_date FROM pt_positions") == [(A, 400, 876, OPENED.isoformat())]
    assert w.query("SELECT qty, entry_value, required_margin, required_cash FROM pt_margin_lots") == [(700, 700_000, 350_000, 140_000)]
    assert w.query("SELECT * FROM pt_deliveries") == [
        (placed["order_id"], "a1", A, LONG, 300, 300_000, 150_000, 60_000, "2026-03-24", "2026-03-26")]
    assert _order(w, placed["order_id"], "status, filled_qty, avg_fill_price, closed_reason, lot_id") == ("filled", 300, 1000.0, None, lot)
    assert w.query("SELECT COUNT(*) FROM pt_fills") == [(0,)] and w.query("SELECT COUNT(*) FROM pt_tax_years") == [(0,)]


def test_genwatashi_sells_the_stock_at_the_contract_price(w) -> None:
    _flat(w)
    w.account()
    w.hold("a1", A, 500, 800)
    lot = w.lot("a1", A, SHORT, 1000, 1_000_000)
    placed = _deliver(w, lot, 400)
    assert (placed["action"], placed["cash_change"], placed["reserved_cash"]) == ("現渡し", 399_975, 0)
    _settle(w, D1)
    gain = 400_000 - 25 - 800 * 400
    assert _ledger(w) == [("make_delivery", 400_000), ("stock_loan", -25), ("tax_withheld", -tax.annual_tax(gain))]
    assert w.query("SELECT realized FROM pt_tax_years") == [(gain,)]
    assert w.query("SELECT qty, avg_cost FROM pt_positions") == [(100, 800)]
    assert w.query("SELECT qty, entry_value FROM pt_margin_lots") == [(600, 600_000)]


@pytest.mark.parametrize("fee", [0.0, 0.35])
def test_the_premium_is_part_of_the_cost_or_the_gain(w, fee) -> None:
    for d in SESSIONS:
        for code, price in ((A, 1100.0), (B, 500.0)):
            w.price(code, d, price)
    with w.stock.begin() as conn:
        conn.exec_driver_sql("DELETE FROM lending_fees")
    for d in SESSIONS:
        w.fees(d, {A: fee, B: fee})
    w.account()
    w.hold("a1", B, 1000, 400)
    bought, sold = w.lot("a1", A, LONG, 1000, 1_000_000), w.lot("a1", B, SHORT, 1000, 500_000)
    _settle(w, D0)
    _deliver(w, bought, 1000, jst(D2, "06:00"))
    _deliver(w, sold, 1000, jst(D2, "06:00"))
    _settle(w, D1)
    _settle(w, D2)
    premium = round(fee * 1000) * 2
    interest, loan = 1_000_000 * 28 * 3 // 365_000, 500_000 * 115 * 3 // 3_650_000
    assert w.query("SELECT code, avg_cost FROM pt_positions") == [(A, -((premium - interest - 1_000_000) // 1000))]
    assert w.query("SELECT realized FROM pt_tax_years") == [(500_000 - loan - premium - 400_000,)]
    assert Counter(dict(_ledger(w)))["lending_premium"] == (-premium if premium else 0)


@pytest.mark.parametrize("trade_type", [LONG, SHORT])
@pytest.mark.parametrize("qty,rounding", [(700, 0), (500, 1)])
def test_the_night_nav_moves_only_by_the_tax(tmp_path, trade_type, qty, rounding) -> None:
    navs = []
    for name, delivers in (("kept", False), ("delivered", True)):
        w = World(tmp_path / name)
        for d, price in zip(SESSIONS, (1000, 1000, 1000, 1070, 1130, 990, 1010, 1010, 1010, 1010, 1010, 1010)):
            w.price(A, d, float(price))
            w.fees(d, {A: 0.15})
            w.stops(d)
        w.stock_row(A)
        w.account()
        w.hold("a1", A, 1000, 700)
        lot = w.lot("a1", A, trade_type, 700, 703_123)
        _settle(w, D0)
        _settle(w, D1)
        if delivers:
            _deliver(w, lot, qty, jst(D2, "06:00"))
        _settle(w, D2)
        navs.append(_nav(w, D2))
        withheld = -sum(amount for kind, amount in _ledger(w) if kind == "tax_withheld")
    assert (withheld > 0) == (trade_type == SHORT)
    assert 0 <= navs[1] - (navs[0] - withheld) <= rounding


HELD = 1_000_153


@pytest.mark.parametrize("cash,shares,other,why", [
    (300_000 + HELD, 0, None, None),
    (300_000 + HELD - 1, 0, None, "代金が足りない"),
    (HELD, 750, None, None),
    (HELD - 1, 750, None, "代金が足りない"),
    (20_000 + HELD, 700, None, None),
    (20_000 + HELD - 1, 700, None, "代金が足りない"),
    (300_000 + HELD - 880_000 + 3_020_000 + 767, 0, (10_000_000, 3_000_000, 0), None),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 - 1, 0, (10_000_000, 3_000_000, 0), "が 1 円足りなくなる"),
    (300_000 + HELD - 880_000 + 3_050_200 + 774 + 100_000, 0, (10_100_000, 3_030_000, 0), None),
    (300_000 + HELD - 880_000 + 3_050_200 + 774 + 100_000 - 1, 0, (10_100_000, 3_030_000, 0), "が 1 円足りなくなる"),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 + 2_000_000, 0, (10_000_000, 5_000_000, 2_000_000), None),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 + 2_000_000 - 1, 0, (10_000_000, 5_000_000, 2_000_000), "が 1 円足りなくなる"),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 + 4_000_000, 0, (10_000_000, 7_000_000, 4_000_000), None),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 + 4_000_000 - 1, 0, (10_000_000, 7_000_000, 4_000_000), "が 1 円足りなくなる"),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 + 6_000_000, 0, (10_000_000, 9_000_000, 6_000_000), None),
    (300_000 + HELD - 880_000 + 3_020_000 + 767 + 6_000_000 - 1, 0, (10_000_000, 9_000_000, 6_000_000), "が 1 円足りなくなる"),
])
def test_genbiki_needs_the_cash_and_leaves_enough_for_the_other_lots(w, cash, shares, other, why) -> None:
    _flat(w)
    w.account(cash=cash)
    if shares:
        w.hold("a1", B, shares)
    lot = w.lot("a1", A, LONG, 1000, 1_000_000)
    if other:
        entry, required, required_cash = other
        w.lot("a1", B, LONG, 20_000, entry, required_margin=required, required_cash=required_cash)
    if why:
        with pytest.raises(orders.Rejected, match=why):
            _deliver(w, lot, 1000)
    else:
        assert _deliver(w, lot, 1000)["reserved_cash"] == HELD


@pytest.mark.parametrize("short,ok", [(0, True), (1, False)])
def test_a_waiting_regulated_opening_ties_its_cash_only_once(w, short, ok) -> None:
    _flat(w)
    w.alert(B, D1, "003", 1)
    w.account(cash=300_000 + HELD - 880_000 + 5_000_000 - short)
    lot = w.lot("a1", A, LONG, 1000, 1_000_000)
    orders.place(w.paper, w.market, "a1", orders.OrderRequest(B, "buy", 20_000, "limit", 500.0, "検証", LONG), jst(D1, "06:00"))
    assert (_collateral(w, D1).reserved_margin, _collateral(w, D1).reserved_margin_cash) == (5_000_000, 2_000_000)
    if ok:
        _deliver(w, lot, 1000)
    else:
        with pytest.raises(orders.Rejected, match="が 1 円足りなくなる"):
            _deliver(w, lot, 1000)


@pytest.mark.parametrize("required,required_cash", [(240_000, 0), (720_000, 480_000)])
@pytest.mark.parametrize("cash,ok", [(1_650_000, True), (2 * 800_122, True), (2 * 800_122 - 1, False)])
def test_a_second_genbiki_counts_the_first_as_done(w, cash, ok, required, required_cash) -> None:
    _flat(w, 1000.0)
    w.account(cash=cash)
    first = w.lot("a1", A, LONG, 800, 800_000, required_margin=required, required_cash=required_cash)
    second = w.lot("a1", A, LONG, 800, 800_000)
    waiting = _deliver(w, first, 800)
    assert waiting["reserved_cash"] == 800_122
    if not ok:
        with pytest.raises(orders.Rejected, match="代金が足りない: 精算金額 800,122 円 > 使える現金 800,121 円"):
            _deliver(w, second, 800)
        return
    _deliver(w, second, 800)
    orders.cancel(w.paper, "a1", waiting["order_id"], jst(D1, "06:10"))
    _settle(w, D1)
    assert w.query("SELECT cash FROM pt_daily_nav") == [(cash - 800_122,)]
    assert w.query("SELECT lot_id FROM pt_margin_lots") == [(first,)]


def test_the_money_of_a_waiting_genwatashi_does_not_pay_for_a_genbiki(w) -> None:
    _flat(w)
    w.account(cash=300_000 + HELD - 1)
    w.hold("a1", B, 2000)
    lot, short = w.lot("a1", A, LONG, 1000, 1_000_000), w.lot("a1", B, SHORT, 2000, 1_000_000)
    assert _deliver(w, short, 2000)["cash_change"] == 999_937
    with pytest.raises(orders.Rejected, match="代金が足りない: 精算金額 1,000,153 円 > 使える現金 1,000,152 円"):
        _deliver(w, lot, 1000)


@pytest.mark.parametrize("short,ok", [(0, True), (1, False)])
def test_a_waiting_genwatashi_backs_the_other_lots_as_if_done(w, short, ok) -> None:
    _flat(w)
    w.account(cash=300_000 + HELD - 299_982 - 880_000 + 3_020_000 + 767 - short)
    w.hold("a1", B, 1000)
    lot, losing = w.lot("a1", A, LONG, 1000, 1_000_000), w.lot("a1", B, SHORT, 1000, 300_000, required_margin=270_000, required_cash=180_000)
    w.lot("a1", B, LONG, 20_000, 10_000_000)
    assert _deliver(w, losing, 1000)["cash_change"] == 299_982
    if ok:
        _deliver(w, lot, 1000)
    else:
        with pytest.raises(orders.Rejected, match="が 1 円足りなくなる"):
            _deliver(w, lot, 1000)


def _random_night(w: World, rng: random.Random) -> Counter:
    prices, terms = {A: rng.choice((300, 1100, 4000)), B: 500}, (margin.STANDARD, *margin.REGULATED.values())
    halves, stopped = rng.random() < 0.3, {code: (D1, True, False) for code in (A, B) if rng.random() < 0.3}
    for code in (A, B):
        w.stock_row(code)
        w.margin_type(code, "貸借")
        w.prices(code, float(prices[code]), SESSIONS[:3])
        adj, ex_rt = (0.5, "1") if halves and code == B else (1.0, None)
        w.price(code, D1, prices[code] * adj, adj=adj, ex_rt=ex_rt)
        w.bars(code, D1, [("09:00", prices[code] * adj, 1_000_000)])
    for d in SESSIONS[:4]:
        w.fees(d)
        w.alert("99990", d, "002")
        w.stops(d, stopped if d == D1 else None)
    built = []
    for trade_type in (LONG, SHORT) * 3:
        code, qty = rng.choice((A, B)), 100 * rng.randint(1, 8)
        built.append((code, trade_type, qty, round(prices[code] * qty * rng.uniform(0.75, 1.25)), rng.choice(terms)))
    w.account(cash=300_000 + round(sum(entry for _, trade_type, _, entry, _ in built if trade_type == LONG) * rng.uniform(0.1, 0.8)))
    rng.shuffle(built)
    if rng.random() < 0.7:
        built.sort(key=lambda lot: lot[1] == LONG)
    held = [(w.lot("a1", *lot, required_margin=margin.required(lot[-1], term.rate), required_cash=margin.required(lot[-1], term.cash_rate)), lot[2])
            for *lot, term in built]
    for code in (A, B):
        w.hold("a1", code, 100 * rng.randint(10, 40))
    waiting, seen = {}, Counter()
    for lot, qty in held:
        for piece in rng.choice(((qty,), (100, max(100, qty - 100)))):
            try:
                placed = _deliver(w, lot, piece)
            except orders.Rejected as refused:
                seen["short of cash"] += "代金が足りない" in str(refused)
                continue
            seen["genbiki while others wait"] += bool(waiting) and placed["action"] == "現引き"
            waiting[placed["order_id"]] = placed["action"]
        if rng.random() < 0.2:
            with suppress(orders.Rejected):
                _place(w, "cash", "buy", 100, jst(D1, "06:00"), rng.choice((A, B)))
    dropped = {"現引き": rng.choice((0, 0.5)), "現渡し": rng.choice((0, 1, 1))}
    for order, action in list(waiting.items()):
        if rng.random() < dropped[action]:
            orders.cancel(w.paper, "a1", order, jst(D1, "06:10"))
            seen[f"{waiting.pop(order)} cancelled"] += 1
    _settle(w, D1)
    for order, action in waiting.items():
        seen[f"{action} {_order(w, order)[0]}"] += 1
    return seen


def test_a_genbiki_never_overdraws_whatever_becomes_of_the_other_orders(tmp_path) -> None:
    seen = Counter()
    for seed in range(24):
        w = World(tmp_path / str(seed))
        seen += _random_night(w, random.Random(seed))  # nosec B311
        balances = list(accumulate(amount for (amount,) in w.query("SELECT amount FROM pt_cash_ledger ORDER BY entry_id")))
        assert min(balances) >= 0, seed
        assert w.query("SELECT order_id FROM pt_orders JOIN pt_cash_ledger USING (order_id) WHERE order_type = 'deliver' "
                       "AND pt_orders.trade_type = 'margin_long' GROUP BY order_id HAVING -SUM(amount) > reserved_cash") == []
    ends = [f"{name} {end}" for name in ("現引き", "現渡し") for end in ("cancelled", "expired", "filled")]
    assert not {"genbiki while others wait", "short of cash", *ends} - set(seen)


@pytest.mark.parametrize("short,ok", [(0, True), (1, False)])
def test_genwatashi_loses_the_pledged_stock_but_brings_in_the_contract_value(w, short, ok) -> None:
    _flat(w)
    w.account(cash=3_020_000 + 767 - 999_937 - short)
    w.hold("a1", A, 1000)
    lot = w.lot("a1", A, SHORT, 1000, 1_000_000)
    w.lot("a1", B, LONG, 20_000, 10_000_000)
    if ok:
        assert _deliver(w, lot, 1000)["cash_change"] == 999_937
    else:
        with pytest.raises(orders.Rejected, match="が 1 円足りなくなる"):
            _deliver(w, lot, 1000)


def test_shares_and_lots_that_cannot_be_exchanged_are_refused(w) -> None:
    _flat(w)
    w.account()
    w.account("a2")
    mine, theirs = w.lot("a1", A, LONG, 250, 250_000), w.lot("a2", A, LONG, 100, 100_000)
    for lot, qty, why in ((theirs, 100, "建玉が無い"), (99, 100, "建玉が無い"), (mine, 300, "株数を超えている"), (mine, 30, "100 株単位"),
                          (mine, 0, "正の整数"), (mine, True, "正の整数")):
        with pytest.raises(orders.Rejected, match=why):
            _deliver(w, lot, qty)
    with pytest.raises(orders.Rejected, match="reason"):
        lot_delivery.deliver(w.paper, w.market, "a1", mine, 100, " ", jst(D1, "06:00"))
    _deliver(w, mine, 150)
    _deliver(w, mine, 100)
    with pytest.raises(orders.Rejected, match="できるのは 0 株"):
        _deliver(w, mine, 100)


def test_place_order_does_not_take_the_deliver_type(w) -> None:
    _flat(w)
    w.account()
    with pytest.raises(orders.Rejected, match="order_type は market / limit"):
        orders.place(w.paper, w.market, "a1", orders.OrderRequest(A, "sell", 100, "deliver", None, "x", LONG), jst(D1, "06:00"))


def test_genwatashi_uses_shares_that_no_other_order_will_take(w) -> None:
    _flat(w)
    w.account()
    w.hold("a1", A, 1000)
    first, second = w.lot("a1", A, SHORT, 400, 400_000), w.lot("a1", A, SHORT, 600, 600_000)
    _place(w, "cash", "sell", 300, jst(D1, "06:00"))
    _deliver(w, first, 400)
    assert {r["lot_id"]: r["deliverable"] for r in views.lots(w.paper, w.market, "a1", jst(D1, "06:00"))} == {first: 0, second: 300}
    with pytest.raises(orders.Rejected, match="600 株 > 300 株"):
        _deliver(w, second, 600)
    _deliver(w, second, 300)
    assert views.positions(w.paper, w.market, "a1", jst(D1, "06:00"))[0]["sellable"] == 0
    with pytest.raises(orders.Rejected, match="売却可能株数"):
        _place(w, "cash", "sell", 100, jst(D1, "06:00"))
    assert _collateral(w, D1).substitute == 0


def test_the_waiting_stock_of_a_genwatashi_is_no_longer_pledged(w) -> None:
    _flat(w, 1000.0)
    w.account()
    w.hold("a1", A, 1000)
    lot = w.lot("a1", A, SHORT, 1000, 1_000_000)
    before = _collateral(w, D1)
    _deliver(w, lot, 600)
    after = _collateral(w, D1)
    assert (before.substitute, after.substitute) == (800_000, 320_000)
    assert (before.required, after.required) == (300_000, 300_000)


@pytest.mark.parametrize("trade_type", [LONG, SHORT])
def test_returns_waiting_on_the_oldest_lots_block_only_those_lots(w, trade_type) -> None:
    _flat(w, 1000.0)
    w.account()
    w.hold("a1", A, 1000)
    old, middle, new = (w.lot("a1", A, trade_type, 300, 300_000) for _ in range(3))
    _deliver(w, old, 100)
    _place(w, trade_type, CLOSE[trade_type], 300, jst(D1, "07:00"))
    rows = {r["lot_id"]: (r["closable"], r["deliverable"]) for r in views.lots(w.paper, w.market, "a1", jst(D1, "07:00"))}
    assert rows == {old: (0, 0), middle: (200, 0), new: (300, 300)}
    with pytest.raises(orders.Rejected, match="返済は古い建玉から当たり"):
        _deliver(w, middle, 100, jst(D1, "07:00"))
    _deliver(w, new, 300, jst(D1, "07:00"))
    with pytest.raises(orders.Rejected, match="返済できる建玉が足りない: 300 株 > 200 株"):
        _place(w, trade_type, CLOSE[trade_type], 300, jst(D1, "07:00"))
    w.bars(A, D1, [("09:00", 1000.0, 1_000_000)])
    _settle(w, D1)
    assert w.query("SELECT lot_id, qty FROM pt_margin_lots") == [(middle, 200)]


def test_a_margin_call_stops_genbiki_and_cancels_every_waiting_delivery(w) -> None:
    w.prices(A, 1000.0, SESSIONS[:2])
    w.prices(B, 500.0)
    w.account(cash=2_000_000)
    w.hold("a1", B, 200)
    lot, short = w.lot("a1", A, LONG, 5_000, 5_000_000), w.lot("a1", B, SHORT, 200, 100_000)
    waiting = [_deliver(w, lot, 100, jst(D0, "16:30")), _deliver(w, short, 200, jst(D0, "16:30"))]
    w.prices(A, 700.0, SESSIONS[2:])
    _settle(w, D0)
    for order in waiting:
        status, why = _order(w, order["order_id"])
        assert status == "cancelled" and "追証" in why
    with pytest.raises(orders.Rejected, match="追証"):
        _deliver(w, lot, 100, jst(D1, "06:01"))
    with pytest.raises(orders.Rejected, match="できるのは 0 株"):
        _deliver(w, short, 200, jst(D1, "06:01"))
    assert {r["deliverable"] for r in views.lots(w.paper, w.market, "a1", jst(D1, "06:01"))} == {0}


DUE_D2 = date(2025, 9, 25)


def test_a_lot_is_exchanged_until_the_session_before_it_is_due(w) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 200, 200_000, opened=DUE_D2)
    assert w.query("SELECT due_date FROM pt_margin_lots") == [(D2.isoformat(),)]
    with pytest.raises(orders.Rejected, match="弁済期限 2026-03-25 の前の営業日まで"):
        _deliver(w, lot, 100, jst(D1, "16:00"))
    _deliver(w, lot, 100, jst(D1, "15:59"))


def test_the_forced_close_of_a_due_lot_leaves_the_deliveries_of_the_others(w) -> None:
    _flat(w)
    w.account()
    due, later = w.lot("a1", A, LONG, 200, 200_000, opened=DUE_D2), w.lot("a1", A, LONG, 300, 300_000)
    _settle(w, D0)
    kept = _deliver(w, later, 100, jst(D1, "18:00"))["order_id"]
    cancelled = _place(w, LONG, "sell", 200, jst(D1, "18:00"))
    _settle(w, D1)
    assert _order(w, kept)[0] == "open"
    assert _order(w, cancelled)[0] == "cancelled"
    w.bars(A, D2, [("09:00", 1100.0, 1_000_000)])
    _settle(w, D2)
    assert _order(w, kept)[0] == "filled"
    assert w.query("SELECT lot_id, qty FROM pt_margin_lots") == [(later, 200)] and due != later


def _listed(w: World, lists: dict[date, tuple[date, bool, bool]]) -> None:
    with w.stock.begin() as conn:
        conn.exec_driver_sql("DELETE FROM lending_stops")
    for d in SESSIONS:
        w.stops(d, {A: lists[d]} if d in lists else None)


@pytest.mark.parametrize("lists,when,ok", [
    ({}, "06:00", True),
    ({D0: (D0, True, False)}, "06:00", False),
    ({D0: (D0, False, False)}, "06:00", True),
    ({D0: (D1, True, True)}, "12:29", True),
    ({D0: (D1, True, True)}, "12:30", False),
    ({D0: (D0, True, True)}, "06:00", False),
])
def test_genbiki_follows_the_stop_list_and_genwatashi_ignores_it(w, lists, when, ok) -> None:
    _flat(w)
    _listed(w, lists)
    w.account()
    w.hold("a1", A, 100)
    lot, short = w.lot("a1", A, LONG, 100, 100_000), w.lot("a1", A, SHORT, 100, 100_000)
    at = jst(D1, when)
    shown = {r["lot_id"]: r["deliverable"] for r in views.lots(w.paper, w.market, "a1", at)}
    assert shown == {lot: 100 if ok else 0, short: 100}
    _deliver(w, short, 100, at)
    if ok:
        order = _deliver(w, lot, 100, at)["order_id"]
        _settle(w, D1)
        assert _order(w, order) == ("filled", None)
    else:
        with pytest.raises(orders.Rejected, match="日証金の申込停止"):
            _deliver(w, lot, 100, at)


@pytest.mark.parametrize("afternoon,when,status", [(False, "06:00", "expired"), (True, "06:00", "filled"), (True, "12:29", "filled"),
                                                   (True, "12:30", "expired"), (True, "15:59", "expired")])
def test_a_stop_announced_on_the_day_expires_the_waiting_genbiki(w, afternoon, when, status) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000)
    order = _deliver(w, lot, 100, jst(D1, when))["order_id"]
    _listed(w, {D1: (D1, True, afternoon)})
    _settle(w, D1)
    got, reason = _order(w, order)
    assert got == status and (reason is None) == (status == "filled")
    if status == "expired":
        assert "2026-03-24 から" in reason and w.query("SELECT qty FROM pt_margin_lots") == [(100,)]
        assert _collateral(w, D2).reserved_cash == 0


def test_the_session_before_the_due_date_is_open_even_while_stopped(w) -> None:
    _flat(w)
    _listed(w, {d: (D0, True, False) for d in SESSIONS})
    w.account()
    due, later = w.lot("a1", A, LONG, 100, 100_000, opened=DUE_D2), w.lot("a1", A, LONG, 100, 100_000)
    with pytest.raises(orders.Rejected, match="日証金の申込停止"):
        _deliver(w, later, 100)
    order = _deliver(w, due, 100)["order_id"]
    _settle(w, D1)
    assert _order(w, order) == ("filled", None)


def test_genbiki_is_refused_until_a_first_list_exists(w) -> None:
    _flat(w)
    with w.stock.begin() as conn:
        conn.exec_driver_sql("DELETE FROM lending_stops WHERE taken_on < ?", (D1.isoformat(),))
    w.account()
    w.hold("a1", A, 100)
    lot, short = w.lot("a1", A, LONG, 100, 100_000), w.lot("a1", A, SHORT, 100, 100_000)
    with pytest.raises(orders.Rejected, match="一覧がまだ無く"):
        _deliver(w, lot, 100)
    _deliver(w, short, 100)


def test_an_old_list_still_decides_but_raises_an_alert(w) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000)
    order = _deliver(w, lot, 100, jst(D2, "06:00"))["order_id"]
    _settle(w, D1)
    assert not [line for line in w.logs if "lending_stops" in line]
    with w.stock.begin() as conn:
        conn.exec_driver_sql("DELETE FROM lending_stops WHERE taken_on >= ?", (D1.isoformat(),))
    _settle(w, D2)
    assert _order(w, order)[0] == "filled"
    lines = [line for line in w.logs if "lending_stops" in line]
    assert len(lines) == 1 and f"listed_on={D0}" in lines[0] and should_page("batch", lines[0])


@pytest.mark.parametrize("trade_type", [LONG, SHORT])
def test_the_margin_stays_tied_until_the_delivery_date(w, trade_type) -> None:
    _flat(w, 1000.0)
    w.account()
    w.hold("a1", A, 1000, 1000)
    lot = w.lot("a1", A, trade_type, 1000, 1_100_000 if trade_type == LONG else 900_000, required_margin=550_000, required_cash=220_000)
    _deliver(w, lot, 1000)
    _settle(w, D0)
    _settle(w, D1)
    tied, freed = _collateral(w, D2), _collateral(w, D3)
    assert (tied.required, tied.required_cash, tied.undelivered_margin, tied.engaged) == (550_000, 220_000, 550_000, True)
    assert (freed.required, freed.required_cash, freed.undelivered_margin, freed.engaged) == (0, 0, 0, False)
    assert tied.margin_pnl == freed.margin_pnl == tied.costs == 0
    assert freed.power - tied.power == 550_000 + 100_000
    assert tied.buying_power == min(tied.cash_power, tied.power) and tied.cash_power == freed.cash_power - 220_000
    assert tied.ratio == tied.deposit / (1_100_000 if trade_type == LONG else 900_000) and freed.ratio is None
    shown = views.summary(w.paper, w.market, "a1", jst(D2, "08:00"))["margin"]
    assert (shown["undelivered_margin"], shown["required_margin"], shown["margin_power"]) == (550_000, 550_000, tied.power)
    _settle(w, D2)
    _settle(w, D3)
    rows = w.query("SELECT date, margin_pnl, margin_long_value, margin_short_value, maintenance_ratio IS NULL FROM pt_daily_nav ORDER BY date")
    assert rows[1:] == [(D1.isoformat(), 0, 0, 0, 0), (D2.isoformat(), 0, 0, 0, 0), (D3.isoformat(), 0, 0, 0, 1)]


@pytest.mark.parametrize("trade_type", [LONG, SHORT])
@pytest.mark.parametrize("adj,ex_rt,close", [(0.5, "1", 500.0), (10.0, "2", 10_000.0), (2 / 3, "1", 1000 * 2 / 3)])
def test_a_split_before_the_delivery_date_makes_no_loss(w, trade_type, adj, ex_rt, close) -> None:
    w.prices(A, 1000.0, SESSIONS[:4])
    w.price(A, D2, close, adj=adj, ex_rt=ex_rt)
    w.prices(A, close, SESSIONS[5:])
    w.account()
    w.hold("a1", A, 1000, 1000)
    lot = w.lot("a1", A, trade_type, 1000, 1_000_000)
    _settle(w, D0)
    _deliver(w, lot, 1000)
    _settle(w, D1)
    pnl = [_collateral(w, D2).undelivered_pnl]
    _settle(w, D2)
    with w.paper.connect() as conn:
        pnl += [book.collateral(conn, w.market, "a1", D2).undelivered_pnl, book.collateral_at_close(conn, w.market, "a1", D2).undelivered_pnl]
    assert all(abs(value) <= 1 for value in pnl)


def test_an_account_with_only_undelivered_lots_never_gets_a_margin_call(w) -> None:
    w.prices(A, 1000.0, SESSIONS[:4])
    w.prices(A, 100.0, SESSIONS[4:])
    w.account(cash=2_400_000)
    lot = w.lot("a1", A, LONG, 2000, 2_000_000)
    _settle(w, D0)
    _deliver(w, lot, 2000)
    _settle(w, D1)
    _settle(w, D2)
    assert w.query("SELECT margin_call, maintenance_ratio < 0.2 FROM pt_daily_nav ORDER BY date DESC LIMIT 1") == [(0, 1)]
    assert w.query("SELECT COUNT(*) FROM pt_orders WHERE origin != 'agent'") == [(0,)]


@pytest.mark.parametrize("when", [jst(D1, "18:00"), jst(D2, "06:00"), jst(D2, "10:00")])
def test_an_ex_date_expires_the_deliveries_of_that_stock(w, when) -> None:
    w.prices(A, 1000.0, SESSIONS[:4])
    w.price(A, D2, 100.0, adj=0.1, ex_rt="1")
    w.prices(B, 500.0)
    w.account()
    w.hold("a1", A, 100)
    ids = [w.lot("a1", A, LONG, 100, 100_000), w.lot("a1", A, SHORT, 100, 100_000), w.lot("a1", B, LONG, 100, 50_000)]
    if when.date() == D2:
        _settle(w, D1)
    waiting = [_deliver(w, lot, 100, when)["order_id"] for lot in ids]
    if when.date() == D1:
        _settle(w, D1)
    _settle(w, D2)
    assert [_order(w, o)[0] for o in waiting] == ["expired", "expired", "filled"]
    if when.date() == D2:
        assert "権利落ち日" in _order(w, waiting[0])[1]
    assert w.query("SELECT qty FROM pt_margin_lots") == [(1000,), (1000,)]


def test_a_consolidation_that_removes_the_lot_expires_its_delivery(w) -> None:
    w.prices(A, 1000.0, SESSIONS[:4])
    w.price(A, D2, 1_000_000.0, adj=1000.0, ex_rt="2")
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000)
    _settle(w, D1)
    order = _deliver(w, lot, 100, jst(D2, "06:00"))["order_id"]
    _settle(w, D2)
    assert _order(w, order)[0] == "expired" and w.query("SELECT * FROM pt_margin_lots") == []


@pytest.mark.parametrize("trade_type,held,rights", [(LONG, 0, [("cash", 500)]), (SHORT, 500, [])])
def test_the_dividend_goes_to_what_is_held_after_the_exchange(w, trade_type, held, rights) -> None:
    _flat(w)
    w.statement(A, date(2025, 5, 10), "FY", date(2025, 3, 31), {"DivFY": "1"})
    w.account()
    if held:
        w.hold("a1", A, held)
    lot = w.lot("a1", A, trade_type, 500, 500_000)
    _deliver(w, lot, 500, jst(CUM, "15:00"))
    _settle(w, CUM)
    assert w.query("SELECT trade_type, qty FROM pt_dividend_rights") == rights


def test_a_delivery_needs_no_bars_but_waits_with_the_account(w) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000)
    delivery = _deliver(w, lot, 100)["order_id"]
    buy = _place(w, "cash", "buy", 100, jst(D1, "07:00"), B)
    assert _settle(w, D1).pending == [buy]
    assert _order(w, delivery)[0] == "open" and _collateral(w, D1).reserved_cash > 100_000
    w.bars(B, D1, [("09:00", 500.0, 100_000)])
    assert _settle(w, D1).complete and _order(w, delivery)[0] == "filled"


def test_a_same_day_delivery_after_the_close_settles_that_night(w) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000)
    placed = _deliver(w, lot, 100, jst(D1, "15:59"))
    assert (placed["session_date"], placed["cancel_until"]) == (D1.isoformat(), None)
    with pytest.raises(orders.Rejected, match="取消期限"):
        orders.cancel(w.paper, "a1", placed["order_id"], jst(D1, "16:00"))
    _settle(w, D1)
    assert _order(w, placed["order_id"], "status, closed_at >= received_at") == ("filled", 1)


def test_cancelling_a_genbiki_returns_its_cash(w) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000)
    placed = _deliver(w, lot, 100)
    assert _collateral(w, D1).reserved_cash == placed["reserved_cash"]
    done = orders.cancel(w.paper, "a1", placed["order_id"], jst(D1, "06:29"))
    assert done["released_cash"] == placed["reserved_cash"] and _collateral(w, D1).reserved_cash == 0
    _deliver(w, lot, 100)


@pytest.mark.parametrize("cancelled", [(), (0,), (1,), (0, 1)])
def test_pieces_of_one_lot_never_cost_more_than_they_reserved(w, cancelled) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 700, 1_000_003)
    with w.paper.begin() as conn:
        conn.exec_driver_sql("UPDATE pt_margin_lots SET premium = 1103, premium_through = ?", (D0.isoformat(),))
    placed = [_deliver(w, lot, qty) for qty in (100, 300, 100, 200)]
    for i in cancelled:
        orders.cancel(w.paper, "a1", placed[i]["order_id"], jst(D1, "06:10"))
    _settle(w, D1)
    paid = dict(w.query("SELECT order_id, -SUM(amount) FROM pt_cash_ledger WHERE order_id IS NOT NULL GROUP BY order_id"))
    assert len(paid) == 4 - len(cancelled)
    for p in placed:
        assert 0 <= p["reserved_cash"] - paid.get(p["order_id"], p["reserved_cash"]) <= 5
    if not cancelled:
        assert abs(sum(paid.values()) - (1_000_003 + 153 - 1103)) <= 3


@pytest.mark.parametrize("liquidated,cancelled", [("cash", {SHORT}), (LONG, {LONG}), (SHORT, {SHORT})])
def test_force_liquidation_cancels_the_deliveries_it_makes_impossible(w, liquidated, cancelled) -> None:
    _flat(w)
    w.account()
    w.hold("a1", A, 100)
    waiting = {t: _deliver(w, w.lot("a1", A, t, 100, 100_000), 100)["order_id"] for t in (LONG, SHORT)}
    settlement.liquidate(w.paper, "a1", A, 900.0, D1, "TOB", jst(D1, "07:00"), liquidated)
    assert {t for t, order in waiting.items() if _order(w, order)[0] == "cancelled"} == cancelled
    _settle(w, D1)


def test_cash_required_by_undelivered_lots_is_not_spare(w) -> None:
    _flat(w)
    w.account()
    lot = w.lot("a1", A, LONG, 100, 100_000, required_margin=50_000, required_cash=20_000)
    _settle(w, D0)
    _deliver(w, lot, 100)
    _settle(w, D1)
    with w.paper.connect() as conn:
        assert [margin_settlement.free_cash(conn, "a1", d) - book.cash(conn, "a1") for d in (D1, D2, D3)] == [-20_000, -20_000, 0]
