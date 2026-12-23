import itertools
from datetime import datetime, timedelta

import pytest

from app.paper_trade.fill import Bar, Fill, Order, fill, hits_trigger
from app.paper_trade.schedule import schedule

START = datetime.fromisoformat("2026-12-16T09:00:00+09:00")
MINUTE = timedelta(minutes=1)


def bar(i, volume, price=1000):
    return Bar(START + i * MINUTE, price, price, price, price, volume)


@pytest.mark.parametrize("side,blocked", [("buy", 1300), ("sell", 700)])
@pytest.mark.parametrize("price", [700, 1000, 1300])
@pytest.mark.parametrize("volume", [0, 500, 1000, 1500, 2500])
@pytest.mark.parametrize("kind", ["market", "touch", "miss"])
@pytest.mark.parametrize("tail", [25, 100])
def test_volume_limit_fifo_and_expiry(side, blocked, price, volume, kind, tail):
    sign = 1 if side == "buy" else -1
    limit = price - sign if kind == "miss" else price
    orders = [
        Order(key, side, qty, "market" if kind == "market" else "limit",
              None if kind == "market" else limit, START)
        for key, qty in [(2, 100), (1, 100 + tail)]
    ]
    bars = [bar(-1, 5000, price), bar(0, 500, price), bar(1, volume, price), bar(2, 250, price)]
    expected = []
    if price != blocked and kind != "miss":
        adjusted = price * (1 + sign * 0.0005)
        if volume >= 500:
            expected.append(Fill(2, bars[2].time, 100, price, adjusted))
        if volume >= 1500:
            qty = 100 + tail if volume == 2500 else 100
            expected.append(Fill(1, bars[2].time, qty, price, adjusted))
        if volume == 1500 and tail == 25:
            expected.append(Fill(1, bars[3].time, 25, price, adjusted))
    assert fill(orders, reversed(bars), 1000) == expected


@pytest.mark.parametrize("side,limit,base", [
    ("buy", 989, None), ("buy", 990, 990), ("buy", 1005, 1000),
    ("sell", 1011, None), ("sell", 1010, 1010), ("sell", 995, 1000),
])
def test_limit_on_extreme_or_better_open(side, limit, base):
    order = Order(1, side, 100, "limit", limit, START)
    candle = Bar(START, 1000, 1010, 990, 1000, 1000)
    expected = [] if base is None else [Fill(1, START, 100, base, base)]
    assert fill([order], [candle], 1000, slippage_bps=0) == expected


@pytest.mark.parametrize("side,close", [("buy", 1300), ("sell", 700)])
def test_close_at_limit_with_range_is_tradable(side, close):
    order = Order(1, side, 100, "market", None, START)
    candle = Bar(START, 1000, max(close, 1000), min(close, 1000), close, 1000)
    assert fill([order], [candle], 1000, slippage_bps=10)[0].price == pytest.approx(
        1001 if side == "buy" else 999)


def test_carry_only_for_eligible_orders():
    orders = [
        Order(1, "buy", 100, "limit", 1000, START),
        Order(2, "buy", 100, "market", None, START + MINUTE),
    ]
    bars = [bar(0, 500), bar(1, 500, 1010), bar(2, 500, 1020), bar(3, 500, 990)]
    assert fill(orders, bars, 1000, slippage_bps=0) == [
        Fill(2, bars[2].time, 100, 1020, 1020),
        Fill(1, bars[3].time, 100, 990, 990),
    ]


def test_fractional_capacity_reaches_lot_without_rounding_down():
    order = Order(1, "sell", 10, "market", None, START)
    bars = [bar(i, 1) for i in range(100)]
    assert fill([order], bars, 1000, participation_rate=0.1, lot=10)[0].time == bars[-1].time


@pytest.mark.parametrize("hour,minute,offsets,hit", [
    (11, 29, [149, 150, 210], 150),
    (11, 29, [149, 210], 210),
    (15, 24, [384], None),
    (15, 24, [384, 390], 390),
])
def test_last_minute_uses_only_available_bars(hour, minute, offsets, hit):
    window = schedule(START.replace(hour=hour, minute=minute), [START.date()])
    order = Order(1, "buy", 100, "market", None, window.start_at)
    fills = fill([order], [bar(i, 1000) for i in offsets], 1000)
    assert [f.time for f in fills] == ([] if hit is None else [START + hit * MINUTE])


@pytest.mark.parametrize("side,blocked", [("buy", 1300), ("sell", 700)])
def test_spill_carries_across_skipped_bars_until_next_price(side, blocked):
    orders = [Order(i, side, 100, "market", None, START) for i in (1, 2)]
    bars = [bar(0, 750), bar(1, 1000, blocked), bar(2, 0), bar(3, 250, 980)]
    assert fill(orders, bars, 1000, participation_rate=0.2, slippage_bps=0) == [
        Fill(1, START, 100, 1000, 1000),
        Fill(2, bars[3].time, 100, 980, 980),
    ]


def test_spare_capacity_expires_before_next_order_starts():
    first = Order(1, "sell", 25, "market", None, START)
    second = Order(2, "sell", 100, "market", None, START + MINUTE)
    assert fill([first, second], [bar(0, 1500), bar(1, 500)], 1000, slippage_bps=0) == [
        Fill(1, START, 25, 1000, 1000),
    ]


@pytest.mark.parametrize("low,base,hit", [
    (900.0, 1000.0, True), (900.1, 1000.0, False), (1107.0, 1230.0, True), (1107.1, 1230.0, False),
    (2.7, 3.0, True), (2.8, 3.0, False), (299.9, 1000 / 3, True), (300.1, 1000 / 3, False),
])
def test_trigger_is_exactly_ten_percent_below_the_base_price(low, base, hit):
    assert hits_trigger(low, base) is hit


def _allowed_by_the_exchange(limit, closes, i, carried):
    prices = [1000, *closes[:i]]
    last = prices[-1]
    if not (carried or any(c <= 900 for c in closes[:i + 1])):
        return limit > 900
    different = [p for p in prices if p != last]
    return limit > last or (limit == last and bool(different) and last > different[-1])


PRICES = (1000, 950, 901, 900, 880)


@pytest.mark.parametrize("carried", [False, True])
@pytest.mark.parametrize("limit", [880, 900, 901, 950, 1000])
def test_short_rule_over_every_path_of_four_bars(carried, limit):
    for closes in itertools.product(PRICES, repeat=4):
        bars = [bar(i, 1000, c) for i, c in enumerate(closes)]
        order = Order(1, "sell", 100, "limit", limit, START, short_rule=True)
        hit = next((i for i, c in enumerate(closes) if c >= limit and _allowed_by_the_exchange(limit, closes, i, carried)), None)
        want = [] if hit is None else [Fill(1, bars[hit].time, 100, closes[hit], closes[hit])]
        assert fill([order], bars, 1000, slippage_bps=0, triggered=carried) == want, closes


@pytest.mark.parametrize("carried", [False, True])
@pytest.mark.parametrize("order_type,limit", [("market", None), ("limit", 880)])
def test_orders_outside_the_short_rule_ignore_the_trigger(carried, order_type, limit):
    order = Order(1, "sell", 100, order_type, limit, START)
    assert fill([order], [bar(0, 1000, 890)], 1000, slippage_bps=0, triggered=carried) == [Fill(1, START, 100, 890, 890)]


@pytest.mark.parametrize("triggered_low,limit,filled", [
    (900, 960, 960), (900, 950, None), (901, 950, 950), (901, 900, None), (901, 901, 940),
])
def test_the_bar_that_hits_the_trigger_is_already_restricted(triggered_low, limit, filled):
    bars = [bar(0, 1, 950), Bar(START + MINUTE, 940, 970, triggered_low, 910, 1000)]
    order = Order(1, "sell", 100, "limit", limit, START + MINUTE, short_rule=True)
    assert [f.price for f in fill([order], bars, 1000, slippage_bps=0)] == ([] if filled is None else [filled])


def test_last_price_advances_through_bars_that_trade_only_at_the_limit():
    bars = [bar(0, 1000, 700), bar(1, 1000, 720), bar(2, 1000, 720)]
    order = Order(1, "sell", 100, "limit", 720, START, short_rule=True)
    assert [f.time for f in fill([order], bars, 1000, slippage_bps=0)] == [bars[1].time]
    same = Order(1, "sell", 100, "limit", 720, bars[2].time, short_rule=True)
    assert [f.time for f in fill([same], bars, 1000, slippage_bps=0)] == [bars[2].time]


def test_market_short_under_the_rule_never_fills_but_leaves_the_volume_to_others():
    orders = [Order(1, "sell", 5_100, "market", None, START, short_rule=True), Order(2, "sell", 100, "market", None, START)]
    assert fill(orders, [bar(0, 1000)], 1000, slippage_bps=0) == [Fill(2, START, 100, 1000, 1000)]
