from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from fractions import Fraction

import pytest

from app.paper_trade import book, lot_delivery, margin, orders, settlement, tax
from tests.paper_trade.conftest import OPENED, SESSIONS, World, jst

PLAIN, LENT, SPLIT = "72030", "67580", "99840"
CODES = {PLAIN: 1000, LENT: 300, SPLIT: 2500}
TRADING, CLOSING = SESSIONS[2:9], SESSIONS[9:]
SIDES = [("cash", "buy"), ("cash", "sell"), ("margin_long", "buy"), ("margin_long", "sell"), ("margin_short", "sell"), ("margin_short", "buy")]
OPENINGS = [("margin_long", "buy"), ("margin_short", "sell")]
CLOSE_SIDE = {"cash": "sell", "margin_long": "sell", "margin_short": "buy"}
SIGN = {"margin_long": 1, "margin_short": -1}
BPS = 5.0
CLOCKS = ("08:00", "08:30", "09:40", "12:00", "14:00", "15:40", "18:00")
DELIVERIES = ("take_delivery", "make_delivery")


class Run:
    def __init__(self, world: World, seed: int, legs=SIDES) -> None:
        self.w, self.rng, self.legs = world, random.Random(seed), legs  # nosec B311
        self.closes: dict[tuple[str, date], float] = {}
        self.accepted: Counter = Counter()
        self.published: dict[date, list[tuple]] = defaultdict(list)
        self.stopped: dict[date, dict[str, tuple]] = {}
        rng, self.rough = self.rng, seed % 2 == 0
        moves = (-0.2, -0.17, -0.13, 0.13, 0.17, 0.2) if self.rough else (-0.13, -0.1, -0.03, 0, 0.02, 0.05, 0.12)
        volumes = (200_000,) if self.rough else (0, 700, 9_000, 200_000)
        split_day, factor = rng.choice(SESSIONS[3:8]), rng.choice((0.5, 2 / 3, 1 / 3, 5.0, 10.0))
        for code, start in CODES.items():
            world.stock_row(code)
            world.margin_type(code, "貸借", end=SESSIONS[6] if code == LENT else date(9999, 12, 31))
            price = float(start)
            for d in SESSIONS:
                adj = factor if code == SPLIT and d == split_day else 1.0
                base = price * adj
                quiet = d in CLOSING or d < OPENED
                price = max(20.0, round(base * (1 if quiet else 1 + rng.choice(moves))))
                path = [price] if quiet else [max(20.0, round(base + (price - base) * step + rng.choice((-3, 0, 3)))) for step in (0.2, 0.5, 1.2)] + [price]
                bars = [(clock, p, 1_000_000 if quiet else rng.choice(volumes)) for clock, p in zip(("09:00", "10:30", "13:00", "15:29"), path)]
                world.price(code, d, price, adj=adj, ex_rt=None if adj == 1 else "1" if adj < 1 else "2", low=min(path))
                world.bars(code, d, bars)
                self.closes[code, d] = price
                if not quiet and rng.random() < 0.25:
                    self.published[d].append((code, *rng.choice((("001", 0, 1), ("003", 1, 0), ("004", 1, 1), ("005", 1, 0), ("006", 1, 0)))))
        for d in SESSIONS:
            self.published[d].append(("99990", "002"))
            if rng.random() < 0.85:
                world.fees(d, {code: rng.choice((None, 0.0, 0.05, 1.35)) for code in CODES}, rng.choice((1, 3)))
        for code in CODES:
            world.statement(code, date(2025, 5, 10), "FY", date(2025, 3, 31), {"DivFY": "1"})
            world.statement(code, SESSIONS[8], "FY", date(2026, 3, 31), {"DivFY": "12.5"})
        for d in SESSIONS:
            self.stopped[d] = {code: (rng.choice((OPENED, d)), rng.random() < 0.7, rng.random() < 0.5) for code in CODES if rng.random() < 0.2}
        for d in SESSIONS[:2]:
            world.stops(d, self.stopped.pop(d))
        world.account(cash=2_000_000 if self.rough else rng.choice((1_000_000, 10_000_000, 60_000_000)), slippage_bps=BPS, participation_rate=0.5)

    def try_order(self, when) -> None:
        rng = self.rng
        trade_type, side = rng.choice(self.legs)
        code, qty = rng.choice(list(CODES)), 100 * rng.choice((1, 2, 5, 10, 30, 52))
        if (trade_type, side) in OPENINGS and rng.random() < (0.9 if self.rough else 0.4):
            with self.w.paper.connect() as conn:
                power = book.collateral(conn, self.w.market, "a1", when.date()).power
            qty = max(100, math.floor(power * rng.uniform(0.5, 1) / (self.closes[code, when.date()] * 0.4) / 100) * 100)
        limit = None
        if rng.random() < 0.5:
            limit = float(max(1, round(self.closes[code, max(d for d in SESSIONS if d <= when.date())] * rng.uniform(0.88, 1.1))))
        self.place(trade_type, side, code, qty, when, limit)

    def place(self, trade_type, side, code, qty, when, limit=None) -> bool:
        req = orders.OrderRequest(code, side, qty, "market" if limit is None else "limit", limit, "乱数", trade_type)
        try:
            placed = orders.place(self.w.paper, self.w.market, "a1", req, when)
        except orders.Rejected:
            return False
        self.accepted[trade_type, side] += 1
        with self.w.paper.connect() as conn:
            now = book.collateral(conn, self.w.market, "a1", date.fromisoformat(placed["session_date"]))
        if now.engaged and (trade_type, side) in SIDES[:2] + OPENINGS:
            assert now.power >= 0
            assert now.cash_power >= 0 or side == "sell"
        return True

    def try_delivery(self, when) -> None:
        lots = self.w.query("SELECT lot_id, code, trade_type, qty FROM pt_margin_lots ORDER BY lot_id")
        if not lots:
            return
        lot_id, code, trade_type, held = self.rng.choice(lots)
        shares = dict(self.w.query("SELECT code, qty FROM pt_positions"))
        if trade_type == "margin_short" and not shares.get(code):
            self.place("cash", "buy", code, math.ceil(held / 100) * 100, when)
            return
        qty = self.rng.choice((held, 100, max(100, held // 200 * 100)))
        self.deliver(lot_id, trade_type, min(qty, shares[code]) if trade_type == "margin_short" else qty, when)

    def deliver(self, lot_id: int, trade_type: str, qty: int, when) -> dict | None:
        try:
            placed = lot_delivery.deliver(self.w.paper, self.w.market, "a1", lot_id, qty, "乱数", when)
        except orders.Rejected:
            return None
        self.accepted["deliver", trade_type] += 1
        return placed

    def trade(self, day: date) -> None:
        for clock in CLOCKS:
            self.try_order(jst(day, clock))
            self.try_order(jst(day, clock))
            self.try_delivery(jst(day, clock))

    def publish(self, day: date) -> None:
        for code, *regulation in self.published.pop(day, ()):
            self.w.alert(code, day, *regulation)
        if (stopped := self.stopped.pop(day, None)) is not None:
            self.w.stops(day, stopped)

    def settle(self, day: date) -> None:
        w = self.w
        self.publish(day)
        before = dict(w.query("SELECT order_id, reserved_margin FROM pt_orders WHERE status IN ('open', 'pending_data')"))
        assert settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log).complete
        once = w.dump()
        settlement.settle_day(w.paper, w.market, "a1", day, w.days(), w.log)
        assert w.dump() == once
        for order_id, entry, need in w.query("SELECT order_id, entry_value, required_margin FROM pt_margin_lots WHERE opened_date = ?", day.isoformat()):
            assert need <= before[order_id]
            assert entry == self._traded(order_id)
        for spent, reserved in w.query("SELECT -l.amount, o.reserved_cash FROM pt_cash_ledger l JOIN pt_orders o USING (order_id) WHERE l.kind = 'buy'"):
            assert spent <= reserved
        for paid, reserved in w.query("SELECT -SUM(l.amount), o.reserved_cash FROM pt_cash_ledger l JOIN pt_orders o USING (order_id) "
                                      "WHERE o.order_type = 'deliver' AND o.trade_type = 'margin_long' GROUP BY order_id"):
            assert paid <= reserved
        self._check_nav(day)
        self._check_quantities(day)
        self._check_tax()

    def _traded(self, order_id: int) -> int:
        side, = self.w.query("SELECT side FROM pt_orders WHERE order_id = ?", order_id)[0]
        slip = 1 + (1 if side == "buy" else -1) * Fraction(str(BPS)) / 10_000
        value = sum(Fraction(str(base)) * slip * qty for base, qty in self.w.query("SELECT base_price, qty FROM pt_fills WHERE order_id = ?", order_id))
        return math.ceil(value) if side == "buy" else math.floor(value)

    def _check_nav(self, day: date) -> None:
        w = self.w
        cash, market_value, pnl, nav, called = w.query(
            "SELECT cash, market_value, margin_pnl, nav, margin_call FROM pt_daily_nav WHERE date = ?", day.isoformat())[0]
        assert nav == cash + market_value + pnl
        assert cash == w.query("SELECT SUM(amount) FROM pt_cash_ledger")[0][0]
        assert market_value == sum(round(qty * self.closes[code, day]) for code, qty in w.query("SELECT code, qty FROM pt_positions"))
        want, loss, need, costs = 0, 0, 0, 0
        for code, trade_type, qty, entry, premium, opened in w.query(
                "SELECT code, trade_type, qty, entry_value, premium, opened_date FROM pt_margin_lots"):
            rate = Fraction(28, 1000) if trade_type == "margin_long" else Fraction(115, 10_000)
            days = margin.held_days(date.fromisoformat(opened), day)
            gain = SIGN[trade_type] * round(qty * self.closes[code, day] - entry)
            cost = math.floor(max(0, entry) * rate * days / 365) - premium
            want, costs = want + gain - cost, costs + cost
            loss, need = loss + gain, need + entry
        assert pnl == want
        tied = w.query("SELECT code, trade_type, qty, entry_value, delivered_on FROM pt_deliveries WHERE settles_on > ?", day.isoformat())
        for code, trade_type, qty, entry, delivered_on in tied:
            price = w.market.mark(code, day + timedelta(days=1), date.fromisoformat(delivered_on))
            loss, need = loss + SIGN[trade_type] * round(qty * price - entry), need + entry
        stock = math.floor(sum(qty * Fraction(str(self.closes[code, day])) for code, qty in w.query("SELECT code, qty FROM pt_positions")) * Fraction(4, 5))
        if self._lots() and need > 0 and (cash + stock + min(0, loss) - costs) * 5 < need - 5 * len(tied):
            assert called == 1
        live = w.query("SELECT origin, trade_type, side, code, qty FROM pt_orders WHERE status = 'open'")
        if called:
            assert not [o for o in live if o[0] == "agent" and (o[1] != "cash" or o[2] == "buy")]
            assert Counter({(o[3], o[1]): o[4] for o in live if o[0] == "margin_call"}) == self._lots()

    def _lots(self) -> Counter:
        return Counter({(code, t): qty for code, t, qty in self.w.query("SELECT code, trade_type, SUM(qty) FROM pt_margin_lots GROUP BY code, trade_type")})

    def _check_quantities(self, day: date) -> None:
        lots = self._lots()
        for (code, trade_type), side in ((k, CLOSE_SIDE[k[1]]) for k in {(c, t) for c in CODES for t in SIGN}):
            filled = dict(self.w.query("SELECT side, SUM(filled_qty) FROM pt_orders WHERE code = ? AND trade_type = ? GROUP BY side", code, trade_type))
            closed, opened = filled.pop(side, 0), sum(filled.values())
            if code != SPLIT:
                assert lots[code, trade_type] == opened - closed >= 0
                [(waiting,)] = self.w.query("SELECT COALESCE(SUM(qty), 0) FROM pt_orders WHERE code = ? AND trade_type = ? AND side = ? AND status = 'open'", code, trade_type, side)
                assert waiting <= lots[code, trade_type]

    def _check_tax(self) -> None:
        rows = self.w.query("SELECT realized, dividends, withheld FROM pt_tax_years")
        booked = Counter(dict(self.w.query("SELECT kind, SUM(amount) FROM pt_cash_ledger GROUP BY kind")))
        assert len(rows) <= 1
        realized, dividends, withheld = rows[0] if rows else (0, 0, 0)
        assert withheld == tax.annual_tax(realized + dividends) == -booked["tax_withheld"] - booked["tax_refund"]
        assert dividends == booked["dividend"]

    def close_everything(self, day: date) -> None:
        for (code, trade_type), qty in self._lots().items():
            self.place(trade_type, CLOSE_SIDE[trade_type], code, qty, jst(day, "08:00"))
        self.settle(day)


@pytest.mark.parametrize("seed", range(16))
def test_random_trading_keeps_every_invariant(world, seed) -> None:
    run = Run(world, seed)
    for day in TRADING:
        run.trade(day)
        run.settle(day)
    assert run.accepted
    for day in CLOSING:
        run.close_everything(day)
    assert run._lots() == Counter()
    booked = Counter(dict(world.query("SELECT kind, SUM(amount) FROM pt_cash_ledger WHERE trade_type != 'cash' AND code != ? GROUP BY kind", SPLIT)))
    signed = sum(
        SIGN[t] * (1 if side == CLOSE_SIDE[t] else -1) * run._traded(oid) for oid, t, side in
        world.query("SELECT order_id, trade_type, side FROM pt_orders WHERE trade_type != 'cash' AND order_type != 'deliver' AND filled_qty > 0 AND code != ?", SPLIT))
    assert sum(booked[kind] for kind in ("margin_settlement", *DELIVERIES)) == signed
    [(realized,)] = world.query("SELECT COALESCE(SUM(realized), 0) FROM pt_tax_years")
    everything = Counter(dict(world.query("SELECT kind, SUM(amount) FROM pt_cash_ledger GROUP BY kind")))
    if not {k for k in run.accepted if k[0] in ("cash", "deliver")}:
        assert realized == sum(everything[k] for k in ("margin_settlement", "margin_interest", "stock_loan", "lending_premium", "dividend_adjustment"))


@pytest.mark.parametrize("seed", range(100, 108))
def test_a_margin_only_account_ends_with_gains_less_costs_and_tax(world, seed) -> None:
    run = Run(world, seed, SIDES[2:])
    start = world.query("SELECT SUM(amount) FROM pt_cash_ledger")[0][0]
    for day in TRADING:
        for clock in ("08:00", "09:40", "14:00", "15:40", "18:00"):
            run.try_order(jst(day, clock))
            run.try_order(jst(day, clock))
        run.settle(day)
    for day in CLOSING:
        run.close_everything(day)
    assert run._lots() == Counter()
    money = Counter(dict(world.query("SELECT kind, SUM(amount) FROM pt_cash_ledger WHERE kind != 'deposit' GROUP BY kind")))
    [(cash, nav)] = world.query("SELECT cash, nav FROM pt_daily_nav ORDER BY date DESC LIMIT 1")
    gains = sum(money[k] for k in ("margin_settlement", "margin_interest", "stock_loan", "lending_premium", "dividend_adjustment"))
    assert cash == nav == start + gains - tax.annual_tax(gains)
    assert set(money) <= {"margin_settlement", "margin_interest", "stock_loan", "lending_premium", "dividend_adjustment", "tax_withheld", "tax_refund"}
