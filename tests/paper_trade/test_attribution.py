from __future__ import annotations

import math

import pytest

from app.paper_trade import orders, views
from app.paper_trade.attribution import SettledDay, attribute
from app.paper_trade.settlement import settle_through
from tests.paper_trade.conftest import SESSIONS, World, jst

BEFORE, D0, D1, D2 = SESSIONS[1:5]
LONG, SHORT = "72030", "67580"
CASH = 1_000_000


def _split(*days: tuple[int, int, float | None], base: float | None = 100.0):
    return attribute(CASH, base, [SettledDay(*day) for day in days])


@pytest.mark.parametrize("days,exposure,selection,net_ratio", [
    pytest.param([(1_000_000, 0, 110.0), (1_000_000, 0, 121.0)], -0.21, 0.0, 0.0, id="all cash"),
    pytest.param([(1_000_000, 1_000_000, 100.0), (1_100_000, 1_100_000, 110.0), (1_210_000, 1_210_000, 121.0)], 0.0, 0.0, 1.0,
                 id="fully invested like the index"),
    pytest.param([(1_000_000, 500_000, 100.0), (1_050_000, 525_000, 110.0), (1_102_500, 551_250, 121.0)], -0.1075, 0.0, 0.5,
                 id="half invested like the index"),
    pytest.param([(1_000_000, 0, 100.0), (1_020_000, 0, 110.0)], -0.1, 0.02, 0.0, id="market neutral long and short"),
    pytest.param([(1_000_000, 1_500_000, 100.0), (1_150_000, 1_725_000, 110.0), (977_500, 1_466_250, 99.0)], -0.0125, 0.0, 1.5,
                 id="leverage up and down"),
    pytest.param([(1_030_000, 1_030_000, 101.0)], -0.01, 0.03, 1.0, id="stocks bought on the first day"),
])
def test_the_gap_splits_into_exposure_and_selection(days, exposure, selection, net_ratio) -> None:
    got = _split(*days)
    assert (got.exposure, got.selection, got.average_net_ratio) == pytest.approx((exposure, selection, net_ratio), abs=1e-12)
    assert (got.days, got.selection_volatility) == (len(days), None)


def test_a_missing_middle_close_joins_its_neighbours_and_keeps_the_sum() -> None:
    got = _split((1_000_000, 500_000, 100.0), (1_030_000, 515_000, None), (1_080_000, 540_000, 120.0))
    assert (got.exposure, got.selection) == pytest.approx((-0.1, -0.02))
    assert (got.days, got.average_net_ratio) == (3, pytest.approx(0.5))


@pytest.mark.parametrize("days,base", [
    pytest.param([], 100.0, id="nothing settled"),
    pytest.param([(1_000_000, 0, 100.0)], None, id="no base close"),
    pytest.param([(1_000_000, 0, 100.0), (1_000_000, 0, None)], 100.0, id="no latest close"),
])
def test_without_the_base_or_the_latest_day_there_is_no_attribution(days, base) -> None:
    assert _split(*days, base=base) is None


def test_selection_volatility_needs_twenty_days() -> None:
    cash = 10**12
    nav, close, days = cash, 100.0, [SettledDay(cash, cash, 100.0)]
    for i in range(1, 20):
        nav, close = round(nav * (1.03 if i % 2 else 1.01)), close * 1.01
        days.append(SettledDay(nav, nav, close))
    assert attribute(cash, 100.0, days[:19]).selection_volatility is None
    assert attribute(cash, 100.0, days).selection_volatility == pytest.approx(0.7 / math.sqrt(19))


@pytest.mark.parametrize("nav,selection", [(0, -0.7), (-100_000, -0.8)])
def test_a_wiped_out_account_still_splits_but_has_no_ratios(nav, selection) -> None:
    flat = [(1_000_000, 0, 100.0)] * 20
    got = _split(*flat, (1_000_000, 3_000_000, 100.0), (nav, 0, 90.0), (nav, 0, 90.0))
    assert (got.exposure, got.selection) == pytest.approx((-0.2, selection))
    assert (got.average_net_ratio, got.selection_volatility) == (None, None)


def test_a_trading_account_splits_its_gap_to_the_total_return_index(world: World) -> None:
    for code, closes in ((LONG, (1000.0, 1020.0, 1000.0, 1030.0)), (SHORT, (500.0, 500.0, 480.0, 490.0))):
        world.stock_row(code, margin_type="貸借")
        for day, close in zip((BEFORE, D0, D1, D2), closes):
            world.price(code, day, close)
    world.topix_tr({BEFORE: 3990.0, D0: 4000.0, D1: 4040.0, D2: 3838.0})
    for day in (BEFORE, D0, D1, D2):
        world.fees(day)
    world.account(slippage_bps=10.0)
    world.lot("a1", SHORT, "margin_short", 1000, 500_000)
    world.bars(LONG, D0, [("09:00", 1000.0, 100_000)])
    world.bars(LONG, D1, [("09:00", 1010.0, 100_000)])
    for day, side, qty in ((D0, "buy", 5000), (D1, "sell", 2000)):
        orders.place(world.paper, world.market, "a1", orders.OrderRequest(LONG, side, qty, "market", None, "x"), jst(day, "08:00"))
        settle_through(world.paper, world.market, day, world.log)
    settle_through(world.paper, world.market, D2, world.log)

    shown = views.summary(world.paper, world.market, "a1", jst(D2, "22:00"))
    got, gap = shown["attribution"], shown["last_settled"]["excess_return_tr"]
    assert world.query("SELECT market_value, margin_short_value FROM pt_daily_nav ORDER BY date") == [
        (5_100_000, 500_000), (3_000_000, 480_000), (3_090_000, 490_000)]
    assert got["exposure"] == pytest.approx((0.46 - 1) * 0.01 + (0.252 - 1.01) * -0.05)
    assert got["exposure"] + got["selection"] == pytest.approx(gap, abs=1e-12)
    assert (got["days"], got["selection_volatility"]) == (3, None)
