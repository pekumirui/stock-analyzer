from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from app.paper_trade.calendar import is_session
from app.research.panel import KNOWN, OUTCOMES, Benchmarks, Known, Outcomes, Panel
from app.research.portfolio import (CORE, SESSIONS_A_YEAR, Costs, Market, Picks, Record, Tilt, centred_ranks, combine, increment,
                                    simulate, whole_lots)
from app.research.spec import SPEC, CostTier

DAYS = tuple(d for n in range(140) if is_session(d := date(2019, 1, 4) + timedelta(days=n)))
START = 25
FREE = replace(SPEC, cost_tiers=(CostTier(0, 0.0),), impact_coefficient=0.0)
EVERY_FIVE = replace(FREE, tranches=1, horizon_sessions=5)


class World:
    def __init__(self, stocks: int, seed: int = 0, price: float | None = None) -> None:
        shape = (len(DAYS), stocks)
        rng = np.random.default_rng(seed)
        self.known = {i.name: np.full(shape, np.nan) for i in KNOWN}
        self.outcomes = {i.name: np.zeros(shape) for i in OUTCOMES}
        close = np.round(rng.uniform(300, 5000, stocks) * np.cumprod(1 + rng.normal(0, 0.02, shape), axis=0))
        opened = np.round(close * (1 + rng.normal(0, 0.005, shape)))
        if price is not None:
            close[:] = opened[:] = price
        self.known |= {"close": close, "open": opened, "index_close": close.copy(),
                       "adj_factor": np.ones(shape), "turnover": np.full(shape, 3e9), "volume": np.full(shape, 1e6),
                       "market_cap": close * rng.uniform(1e8, 1e9, stocks), "scale": np.ones(shape),
                       "sector33": np.tile(np.arange(stocks) % 5, (len(DAYS), 1)).astype(float),
                       "in_TOPIX500": np.ones(shape)}
        self.outcomes |= {"buyable": np.ones(shape), "sellable": np.ones(shape)}
        level = 1000 * np.cumprod(1 + rng.normal(0, 0.01, len(DAYS)))
        self.benchmarks = {"topix_tr": level * 1.5, "topix": level, "topix_open": level}

    def split(self, row: int, stock: int, factor: float) -> None:
        for name in ("open", "close"):
            self.known[name][row:, stock] *= factor
        self.known["adj_factor"][row, stock] = factor

    def silent(self, row: int, stock: int) -> None:
        for name in ("open", "close", "index_close", "market_cap", "turnover", "volume"):
            self.known[name][row, stock] = np.nan
        self.outcomes["buyable"][row, stock] = self.outcomes["sellable"][row, stock] = 0

    def delist(self, last_row: int, stock: int) -> None:
        self.outcomes["delisted"][last_row, stock] = 1
        for part in (self.known, self.outcomes):
            for values in part.values():
                values[last_row + 1:, stock] = np.nan
        self.known["in_TOPIX500"][last_row + 1:, stock] = 0

    def panel(self) -> Panel:
        return Panel(DAYS, tuple(f"{1000 + j}0" for j in range(self.known["close"].shape[1])),
                     Known({k: v.astype(np.float32) for k, v in self.known.items()}),
                     Outcomes({k: v.astype(np.float32) for k, v in self.outcomes.items()}), {SPEC.name: SPEC.version},
                     Benchmarks(self.benchmarks))

    def run(self, scores: np.ndarray, style, capital: float, universe: str = SPEC.primary_universe, **options) -> Record:
        return simulate(Market(self.panel(), universe), scores, style, capital,
                        **{"first": DAYS[START], "last": DAYS[-1], "spec": SPEC, **options})


def _best(stock: int, stocks: int = 2) -> np.ndarray:
    return np.tile(np.arange(stocks) == stock, (len(DAYS), 1)).astype(float)


def _only_first_then_only_second(change: int) -> np.ndarray:
    return np.where(np.arange(len(DAYS))[:, None] < change, [1.0, np.nan], [np.nan, 1.0])


def _eventful() -> World:
    world = World(40, seed=3)
    world.split(START + 7, 0, 0.5)
    world.split(START + 8, 1, 0.333333)
    world.split(START + 12, 2, 10.0)
    world.split(START + 14, 3, 0.909091)
    for stock in range(5, 20):
        world.outcomes["dividend"][START + 3 + stock, stock] = stock
    world.silent(START + 6, 4)
    world.silent(START + 11, 0)
    world.outcomes["buyable"][START + 16, 5:10] = 0
    world.outcomes["sellable"][START + 11, 10:20] = 0
    world.delist(START + 18, 20)
    return world


STYLES = [Tilt(0.02), Tilt(0.02, 0.01), Picks(8), Picks(8, share=0.5, max_per_sector=3)]


@pytest.mark.parametrize("fill", ["open", "close"])
@pytest.mark.parametrize("capital", [3_000_000, 100_000_000])
@pytest.mark.parametrize("style", STYLES)
def test_every_yen_is_explained_every_day(style, capital: int, fill: str) -> None:
    scores = np.random.default_rng(1).normal(size=(len(DAYS), 40))
    world = _eventful()
    record = world.run(scores, style, capital, fill=fill)
    d = record.daily
    explained = d["gain"] + d["dividend"] - record.trading_cost - d["core_expense"]
    np.testing.assert_allclose(np.diff(record.nav), explained[1:], atol=0.01)
    assert record.trading_cost.sum() > 0 and d["dividend"].sum() > 0
    assert d["cash"].min() >= -0.01
    held = record.shares[-1] @ np.nan_to_num(world.panel().known["close"][-1].astype(float))
    assert record.nav[-1] == pytest.approx(held + d["cash"][-1] + d["core"][-1], abs=1)


def test_one_purchase_by_hand() -> None:
    world = World(2, price=2000.0)
    world.known["open"][:] = 1980
    world.known["index_close"][::2, 1] = 2020
    record = world.run(_best(1), Picks(1), 1_010_000, last=DAYS[START + 1])
    assert record.shares[1].tolist() == [0, 500]
    order = 500 * 1980
    spread, impact = order * 3e-4, order * np.std([0.01, 1 / 1.01 - 1] * 10, ddof=1) * (order / 3e9) ** 0.5
    assert record.daily["spread"][1] == pytest.approx(spread)
    assert record.daily["impact"][1] == pytest.approx(impact, rel=1e-3)
    assert record.nav[1] == pytest.approx(1_010_000 + 500 * 20 - spread - impact)
    assert record.daily["cash"][1] == pytest.approx(1_010_000 - order - spread - impact)


def test_orders_are_in_lots_and_never_exceed_the_money() -> None:
    scores = np.random.default_rng(2).normal(size=(len(DAYS), 40))
    for style in STYLES:
        record = World(40, seed=5).run(scores, style, 5_000_000)
        assert (record.shares % SPEC.lot_shares == 0).all() and record.shares.any()
        assert record.daily["cash"].min() >= 0
    tiny = World(40, seed=5).run(scores, Picks(8), 20_000)
    assert (tiny.nav == 20_000).all() and not tiny.shares.any()


def test_plentiful_money_without_a_score_holds_the_index_weights() -> None:
    world = World(40, seed=7)
    record = world.run(np.zeros((len(DAYS), 40)), Tilt(0.01), 1e12, spec=FREE)
    caps, value = world.known["market_cap"][START + 1:], (record.shares * world.known["close"][START:])[1:]
    np.testing.assert_allclose(value / value.sum(axis=1, keepdims=True), caps / caps.sum(axis=1, keepdims=True), atol=2e-5)


@pytest.mark.parametrize(("factor", "before", "after"), [(0.5, 300, 600), (0.333333, 300, 900), (0.909091, 300, 330), (10.0, 300, 30)])
def test_a_split_changes_shares_and_not_wealth(factor: float, before: int, after: int) -> None:
    world = World(2, price=3000.0)
    world.split(START + 3, 0, factor)
    record = world.run(_best(0), Picks(1), 1_000_000, spec=FREE, last=DAYS[START + 4])
    assert record.shares[2:4, 0].tolist() == [before, after]
    assert record.nav == pytest.approx([1_000_000] * 5, abs=2)


def test_a_share_broken_by_a_split_is_paid_in_cash() -> None:
    world = World(2, price=600.0)
    world.split(START + 2, 0, 8.0)
    record = world.run(_best(0), Picks(1), 70_000, spec=FREE, last=DAYS[START + 3])
    assert record.shares[1:3, 0].tolist() == [100, 12]
    assert record.daily["cash"][1:3].tolist() == [10_000, 10_000 + 0.5 * 4800]
    assert record.nav.tolist() == [70_000] * 4


def test_a_dividend_goes_to_the_holder_at_the_previous_close() -> None:
    world = World(2, price=1000.0)
    world.outcomes["dividend"][START + 6] = [30, 70]
    record = world.run(_only_first_then_only_second(START + 5), Picks(1), 1_050_000, spec=EVERY_FIVE, last=DAYS[START + 7])
    assert record.shares[5:7].tolist() == [[1000, 0], [0, 1000]]
    assert record.daily["dividend"].tolist() == [0] * 6 + [30_000, 0]
    assert record.nav[-1] == 1_080_000


def test_a_delisted_stock_turns_into_cash_at_its_last_close() -> None:
    world = World(2, price=1000.0)
    world.known["close"][START + 2, 0] = 700
    world.delist(START + 2, 0)
    record = world.run(_best(0), Picks(1), 1_000_000, spec=FREE, last=DAYS[START + 4])
    assert record.shares[:, 0].tolist() == [0, 1000, 0, 0, 0]
    assert record.nav.tolist() == [1_000_000, 1_000_000, 700_000, 700_000, 700_000]
    assert record.daily["cash"][2] == 700_000


@pytest.mark.parametrize("blocked", ["stuck", "silent"])
def test_an_order_that_cannot_fill_expires_until_the_next_turn(blocked: str) -> None:
    world = World(2, price=1000.0)
    if blocked == "stuck":
        world.outcomes["buyable"][START + 1, 0] = 0
    else:
        world.silent(START + 1, 0)
    record = world.run(_best(0), Picks(1), 1_000_000, spec=FREE, last=DAYS[START + 7])
    assert record.shares[:, 0].tolist() == [0, 0, 0, 0, 0, 0, 1000, 1000]
    assert record.daily["expired_orders"].tolist() == [0, 1, 0, 0, 0, 0, 0, 0]
    assert record.daily["expired_value"][1] == 1_000_000


@pytest.mark.parametrize("stuck", [False, True])
def test_a_stock_outside_the_universe_is_never_bought_and_is_sold_when_it_leaves(stuck: bool) -> None:
    world = World(3, price=1000.0)
    entered, left = START + 5, START + 10
    world.known["in_OUTSIDE500"] = np.ones((len(DAYS), 3))
    world.known["in_OUTSIDE500"][:entered, 0] = world.known["in_OUTSIDE500"][left:, 0] = world.known["in_OUTSIDE500"][:, 1] = 0
    if stuck:
        world.outcomes["sellable"][left + 1, 0] = 0
    scores = np.tile([3.0, 2.0, 1.0], (len(DAYS), 1))
    scores[entered:left, 2] = np.nan
    record = world.run(scores, Picks(1), 1_000_000, "OUTSIDE500", spec=EVERY_FIVE, last=DAYS[left + 7])
    day = np.arange(len(record.shares))
    held = 1000 * ((day > entered - START) & (day <= left - START + 5 * stuck))
    np.testing.assert_array_equal(record.shares[:, 0], held)
    assert record.codes == ("10000", "10020")
    np.testing.assert_array_equal(record.shares[1:, 1], 1000 - held[1:])


def test_a_holding_stuck_at_the_limit_stays_and_nothing_is_bought_on_credit() -> None:
    world = World(2, price=1000.0)
    world.outcomes["sellable"][START + 6, 0] = 0
    record = world.run(_only_first_then_only_second(START + 5), Picks(1), 1_000_000, spec=EVERY_FIVE, last=DAYS[START + 12])
    assert record.shares[5:].tolist() == [[1000, 0]] * 6 + [[0, 1000]] * 2
    assert record.daily["cut_value"][6] == 1_000_000


def test_cost_tiers_start_at_their_own_turnover() -> None:
    edges = [t.min_daily_turnover for t in SPEC.cost_tiers][:-1]
    for multiplier in (1.0, 2.0):
        costs = Costs.of(np.array([*edges, *(e - 1 for e in edges)]), np.zeros(8), SPEC, multiplier)
        assert costs.half_spread * 1e4 == pytest.approx(np.array([3, 5, 6.1, 10.5, 5, 6.1, 10.5, 18.1]) * multiplier)
        assert costs.thinnest.tolist() == [False] * 7 + [True]
    impact = Costs.of(np.array([1e8]), np.array([0.02]), SPEC, 1.0).split(np.array([-1e6]))[1]
    assert impact == pytest.approx(1e6 * 0.02 * 0.1)


def test_orders_and_the_share_of_the_thinnest_tier_are_counted() -> None:
    world = World(2, price=1000.0)
    world.known["turnover"][:, 0] = 6e7
    record = world.run(np.ones((len(DAYS), 2)), Picks(2, share=0.8), 1_000_000, last=DAYS[START + 1])
    spread, core = record.daily["spread"][1], record.daily["core_cost"][1]
    summary = record.summary()
    assert record.daily["orders"].tolist() == [0, 3] and summary.orders_a_turn == 3
    traded = record.shares[1] * 1000
    assert summary.thinnest_traded_share == pytest.approx(traded[0] / record.daily["traded"][1])
    assert summary.thinnest_cost_share == pytest.approx(traded[0] * 18.1e-4 / (spread + core))


def test_costs_use_turnover_up_to_the_day_before() -> None:
    world = World(1, price=1000.0)
    world.known["turnover"][:] = 1.99e9
    world.known["turnover"][START + 1:] = 9e12
    record = world.run(_best(0, 1), Picks(1), 1_000_000, last=DAYS[START + 1])
    assert record.daily["spread"][1] / record.daily["traded"][1] == pytest.approx(5e-4)


def test_each_turn_replaces_one_tranche() -> None:
    scores = np.random.default_rng(4).normal(size=(len(DAYS), 40))
    record = World(40, price=1000.0).run(scores, Picks(8), 1e9, spec=FREE)
    held = record.shares > 0
    changed = np.flatnonzero((held[1:] != held[:-1]).any(axis=1)) + 1
    assert len(changed) > 5 and set((changed - 1) % 5) == {0}
    assert (held[1:].sum(axis=1) == 8).all()
    assert max((held[row] & ~held[row - 1]).sum() for row in changed[1:]) == 2


def test_later_values_never_change_earlier_trades() -> None:
    scores = np.random.default_rng(6).normal(size=(len(DAYS), 40))
    cut = START + 21
    for style in STYLES:
        whole = _eventful().run(scores, style, 30_000_000)
        changed = _eventful()
        rng = np.random.default_rng(8)
        for part in (changed.known, changed.outcomes):
            for name, values in part.items():
                if name not in ("in_TOPIX500", "scale", "sector33", "delisted"):
                    values[cut:] *= rng.uniform(0.5, 2.0, values[cut:].shape)
        changed.known["in_TOPIX500"][cut:, 30:] = 0
        for level in changed.benchmarks.values():
            level[cut:] *= 3
        later = np.where(np.arange(len(DAYS))[:, None] >= cut, -scores, scores)
        other = changed.run(later, style, 30_000_000)
        same = cut - START
        np.testing.assert_array_equal(whole.nav[:same], other.nav[:same])
        np.testing.assert_array_equal(whole.shares[:same], other.shares[:same])
        assert not np.array_equal(whole.shares, other.shares)


def _held_against_index(style: Tilt, scores: np.ndarray, world: World) -> tuple[np.ndarray, np.ndarray]:
    record = world.run(scores, style, 1e12, last=DAYS[START + 1], spec=FREE)
    value, cap = record.shares[1] * world.known["close"][START], world.known["market_cap"][START]
    away = value / value.sum() - cap / cap.sum()
    return away, np.bincount(world.known["sector33"][START].astype(int), away)


def test_a_tilt_respects_its_limits_and_follows_the_score() -> None:
    world = World(40, seed=11)
    scores = np.tile(np.random.default_rng(12).normal(size=40), (len(DAYS), 1))
    away, sectors = _held_against_index(Tilt(0.01), scores, world)
    assert np.abs(away).max() <= 0.01 + 1e-5
    assert np.corrcoef(away, scores[0])[0, 1] > 0.8
    assert np.abs(sectors).max() > 0.004
    away, sectors = _held_against_index(Tilt(0.01, 0.002), scores, world)
    assert np.abs(away).max() <= 0.01 + 1e-5
    assert np.abs(sectors).max() <= 0.002 + 1e-5
    assert np.corrcoef(away, scores[0])[0, 1] > 0.6


def test_picks_limit_names_in_a_sector() -> None:
    world = World(40, seed=11)
    scores = np.tile(np.where(np.arange(40) % 5 == 0, 10.0, 0.0) + np.arange(40) / 100, (len(DAYS), 1))
    free, limited = (world.run(scores, Picks(8, max_per_sector=n), 1e9, last=DAYS[START + 1]).shares[1] > 0 for n in (None, 2))
    assert (free[::5].sum(), free.sum()) == (8, 8)
    assert (limited[::5].sum(), limited.sum()) == (2, 8)


def test_without_a_score_the_core_is_the_index_less_its_expense() -> None:
    record = World(10, seed=13).run(np.full((len(DAYS), 10), np.nan), Picks(4, share=0.5), 10_000_000, spec=FREE)
    years = (len(record.nav) - 1) / SESSIONS_A_YEAR
    relative = record.nav[-1] / record.nav[0] / (record.benchmark[-1] / record.benchmark[0])
    assert relative == pytest.approx(1 - CORE.yearly_expense * years, abs=1e-5)


def test_leftover_money_goes_where_it_brings_weights_closest() -> None:
    wish, price = np.array([560.0, 530.0, 10.0]), np.full(3, 100.0)
    nothing, same = np.zeros(3), np.ones(3)
    assert whole_lots(wish, price, nothing, same, True).tolist() == [6, 5, 0]
    assert whole_lots(wish, price, nothing, same, False).tolist() == [6, 5, 0]
    assert whole_lots(wish, price, np.array([0, 6.0, 0]), same, False).tolist() == [6, 6, 0]


def test_ranks_give_ties_the_same_place() -> None:
    np.testing.assert_allclose(centred_ranks(np.array([1.0, np.nan, 1.0, 0.0, 5.0])), [0, np.nan, 0, -0.375, 0.375])


def test_adding_a_score_is_worth_what_it_adds() -> None:
    world = World(40, seed=15)
    market = Market(world.panel())
    close = world.known["close"]
    ahead = np.full(close.shape, np.nan)
    ahead[:-21] = close[21:] / close[1:-20] - 1
    noise = np.random.default_rng(16).normal(size=ahead.shape)
    span = {"first": DAYS[START], "last": DAYS[-22]}
    for style in (Tilt(0.02), Picks(8, share=0.5)):
        good = increment(market, [], ahead, style, 1e9, **span)
        assert good.yearly_excess > 0.05 and good.t > 2
        assert increment(market, [ahead], ahead, style, 1e9, **span).yearly_excess == 0
        assert increment(market, [ahead], noise, style, 1e9, **span).yearly_excess < 0
    with pytest.raises(ValueError, match="芯"):
        increment(market, [], ahead, Picks(8), 1e9, **span)
    np.testing.assert_allclose(combine(market, [ahead, -ahead])[:-21], 0, atol=1e-12)


def test_summary_of_a_hand_made_record() -> None:
    days = (date(2018, 12, 28), date(2019, 1, 4), date(2019, 1, 7), date(2020, 1, 6))
    nothing = dict.fromkeys(("dividend", "impact", "core_cost", "expired_value", "cash", "core", "names", "thinnest_traded", "thinnest_cost"),
                            np.zeros(4))
    record = Record(days, np.array([100.0, 110, 99, 99]), np.array([100.0, 100, 100, 110]),
                    {**nothing, "spread": np.array([0, 1.0, 0, 0]), "traded": np.array([0, 100.0, 0, 0]), "orders": np.array([0, 3.0, 0, 1])}, ("10000",), np.zeros((4, 1)), 5)
    s = record.summary()
    assert s.excess_by_year == pytest.approx({2019: -0.01, 2020: 1 / 1.1 - 1})
    assert s.worst_relative_drawdown == pytest.approx(99 / 110 / 1.1 - 1)
    assert s.yearly_turnover == pytest.approx(1 / 3 * SESSIONS_A_YEAR / 2)
    assert s.break_even_bps == pytest.approx(-900)
    assert s.orders_a_turn == 2
    assert np.isnan(s.hard_years_excess)
