from __future__ import annotations

import random
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Barrier

import pytest
from sqlalchemy import delete, insert, select

from app.models import LendingFee
from app.paper_trade import db as pt_db
from app.paper_trade import lot_delivery, margin_settlement, orders, settlement
from app.paper_trade.market import Market
from tests.paper_trade.conftest import World, results
from tests.paper_trade.test_margin_invariants import CODES, SIDES, TRADING, Run

DUE_SOON = (date(2025, 9, 24), date(2025, 9, 26), date(2025, 9, 30))


class Late(Market):
    without_bars: frozenset[str] = frozenset()

    def bars(self, code: str, day: date) -> list:
        return [] if code in self.without_bars else super().bars(code, day)


class Twins(Run):
    def __init__(self, world: World, seed: int, legs=SIDES) -> None:
        super().__init__(world, seed, legs)
        self.chance, self.seen = random.Random(-seed - 1), Counter()  # nosec B311
        if len(legs) > 2:
            for opened in DUE_SOON:
                code, trade_type = self.chance.choice(list(CODES)), self.chance.choice(("margin_long", "margin_short"))
                world.lot("a1", code, trade_type, 200, 200 * CODES[code], opened)
        self.fees_to_come = {TRADING[i + 1 + self.chance.choice((1, 2))]: self._withhold_fees(TRADING[i]) for i in (0, 3)}
        self.delayed_path = world.root / "delayed.db"
        shutil.copy(world.paper_path, self.delayed_path)
        self.delayed, self.market = pt_db.open_engine(self.delayed_path), Late(world.stock, world.intraday)

    def _withhold_fees(self, app_date: date) -> list[dict]:
        with self.w.stock.begin() as conn:
            rows = [dict(row) for row in conn.execute(select(LendingFee.__table__).where(LendingFee.app_date == app_date)).mappings()]
            conn.execute(delete(LendingFee).where(LendingFee.app_date == app_date))
        return rows

    def publish(self, day: date) -> None:
        super().publish(day)
        if rows := self.fees_to_come.pop(day, None):
            with self.w.stock.begin() as conn:
                conn.execute(insert(LendingFee), rows)

    def place(self, trade_type, side, code, qty, when, limit=None) -> bool:
        if not super().place(trade_type, side, code, qty, when, limit):
            return False
        req = orders.OrderRequest(code, side, qty, "market" if limit is None else "limit", limit, "乱数", trade_type)
        orders.place(self.delayed, self.market, "a1", req, when)
        return True

    def deliver(self, lot_id: int, trade_type: str, qty: int, when) -> dict | None:
        placed = super().deliver(lot_id, trade_type, qty, when)
        if placed is not None:
            assert lot_delivery.deliver(self.delayed, self.market, "a1", lot_id, qty, "乱数", when) == placed
        return placed

    def settle_delayed(self, day: date) -> settlement.Outcome | None:
        return settlement.settle_day(self.delayed, self.market, "a1", day, self.w.days(), self.w.log)

    def _to_fill(self, day: date) -> list:
        with self.delayed.connect() as conn:
            waiting = conn.execute(select(pt_db.Order).where(
                pt_db.Order.session_date == day, pt_db.Order.order_type != pt_db.DELIVER, pt_db.Order.status.in_(pt_db.OPEN_ORDER_STATES)).order_by(pt_db.Order.order_id)).all()
        split = {code for code in CODES if self.market.day(code, day).split_kind}
        return [o for o in waiting if o.origin != "agent" or o.code not in split or o.received_at.date() == day]

    def _everything_but_orders(self) -> dict[str, list[tuple]]:
        return {name: rows for name, rows in results(self.delayed_path).items() if name != "pt_orders"}

    def try_without_the_data(self, day: date) -> None:
        live = self._to_fill(day)
        codes, forced = sorted({o.code for o in live}), {o.code for o in live if o.origin != "agent"}
        for _ in range(self.chance.choice((1, 2, 3))):
            hidden = forced | set(self.chance.sample(codes, self.chance.randint(0, len(codes))))
            unregulated = {o.order_id for o in live if day in self.published and margin_settlement.opens_lot(o)}
            missing = sorted({o.order_id for o in live if o.code in hidden} | unregulated)
            if not missing:
                continue
            self.market.without_bars = frozenset(hidden)
            before = self._everything_but_orders()
            assert self.settle_delayed(day) == settlement.Outcome("a1", day, pending=missing)
            assert self._everything_but_orders() == before
            waited = [o.origin for o in live if o.code in hidden]
            self.seen.update({"waits": 1, "for bars": bool(hidden), "for regulations": bool(unregulated),
                              "due order without bars": "due" in waited, "margin call without bars": "margin_call" in waited,
                              "on an ex-date": any(self.market.day(code, day).split_kind for code in CODES)})
        self.market.without_bars = frozenset()

    def catch_up(self, day: date) -> None:
        runs = self.chance.choice((1, 2))
        together = Barrier(runs)

        def run(_n: int) -> None:
            together.wait()
            settlement.settle_through(self.delayed, self.market, day, self.w.log)

        with ThreadPoolExecutor(runs) as pool:
            list(pool.map(run, range(runs)))
        self.seen["two settlements at once"] += runs == 2
        if day != TRADING[0]:
            assert self.settle_delayed(TRADING[0]) is None
        prompt, delayed = self.w.results(), results(self.delayed_path)
        for table in prompt:
            assert delayed[table] == prompt[table], (day, table)


def run_twins(root: Path, seed: int, legs=SIDES) -> Counter:
    twins, unsettled = Twins(World(root), seed, legs), []
    for day in TRADING:
        twins.trade(day)
        unsettled.append(day)
        if day != TRADING[-1] and twins.chance.random() < 0.25:
            twins.try_without_the_data(unsettled[0])
            twins.publish(day)
            twins.seen["orders placed while an earlier day waits"] += 1
            continue
        for late in unsettled:
            twins.try_without_the_data(late)
            twins.settle(late)
            twins.catch_up(late)
        unsettled.clear()
    for what, query in (("due", "origin = 'due'"), ("margin call", "origin = 'margin_call'"), ("stopped or cut", "closed_reason IS NOT NULL"),
                        ("genbiki", "order_type = 'deliver' AND trade_type = 'margin_long' AND status = 'filled'"),
                        ("genwatashi", "order_type = 'deliver' AND trade_type = 'margin_short' AND status = 'filled'"),
                        ("delivery stopped", "order_type = 'deliver' AND status = 'expired'")):
        twins.seen[what] += bool(twins.w.query(f"SELECT 1 FROM pt_orders WHERE {query}"))  # nosec B608
    twins.seen["split applied"] += bool(twins.w.query("SELECT 1 FROM pt_corporate_actions"))
    return +twins.seen


@pytest.mark.parametrize("seed", range(5))
def test_an_account_whose_data_came_late_ends_like_one_settled_on_time(tmp_path, seed) -> None:
    assert run_twins(tmp_path, seed)["waits"]
