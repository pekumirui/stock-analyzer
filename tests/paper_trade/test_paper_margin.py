from __future__ import annotations

import itertools
import random
from datetime import date, timedelta
from fractions import Fraction

import pytest

from app.market.margin import MARGIN_TYPES
from app.models import MarginAlert
from app.paper_trade import margin
from app.paper_trade.calendar import is_session
from app.paper_trade.db import SIDES, TRADE_TYPES
from app.paper_trade.margin import Collateral, Lot, Terms

D = date


def alert(reg_class: str, restricted: int, jsf: int) -> MarginAlert:
    return MarginAlert(code="72030", reg_class=reg_class, restricted=restricted, restricted_by_jsf=jsf)


ALERTS = {
    "規制なし": None, "001 注意喚起": alert("001", 0, 0), "001 売り禁": alert("001", 0, 1), "002 日々公表": alert("002", 0, 0),
    "003 1 次": alert("003", 1, 0), "003 1 次と売り禁": alert("003", 1, 1), "004 2 次": alert("004", 1, 0),
    "005 3 次": alert("005", 1, 0), "006 4 次": alert("006", 1, 0), "101 解除": alert("101", 0, 0), "未知の区分で規制中": alert("999", 1, 0),
}
RATES = {"003 1 次": ("0.5", "0.2"), "003 1 次と売り禁": ("0.5", "0.2"), "004 2 次": ("0.7", "0.4"), "005 3 次": ("0.9", "0.6"),
         "未知の区分で規制中": ("0.5", "0.2")}


def expected_terms(trade_type: str, margin_type: str | None, name: str) -> Terms | None:
    lendable = {"margin_long": ("貸借", "信用"), "margin_short": ("貸借",)}[trade_type]
    if margin_type not in lendable or name == "006 4 次" or (trade_type == "margin_short" and "売り禁" in name):
        return None
    rate, cash = RATES.get(name, ("0.3", "0"))
    return Terms(Fraction(rate), Fraction(cash))


@pytest.mark.parametrize("trade_type,margin_type,name", list(itertools.product(
    ("margin_long", "margin_short"), (*MARGIN_TYPES, None), ALERTS)))
def test_openings_follow_the_lending_class_and_the_regulation(trade_type, margin_type, name) -> None:
    leg = margin.LEGS[trade_type, "buy" if trade_type == "margin_long" else "sell"]
    want = expected_terms(trade_type, margin_type, name)
    if want is None:
        with pytest.raises(margin.Barred):
            margin.opening_terms(leg, margin_type, ALERTS[name])
    else:
        assert margin.opening_terms(leg, margin_type, ALERTS[name]) == want


def test_every_trade_type_and_side_is_one_leg() -> None:
    assert set(margin.LEGS) == set(itertools.product(TRADE_TYPES, SIDES))
    assert [k for k, leg in margin.LEGS.items() if leg.opens] == [("cash", "buy"), ("margin_long", "buy"), ("margin_short", "sell")]
    assert margin.DIRECTION == {"cash": 1, "margin_long": 1, "margin_short": -1}


def lot(qty=300, entry=300_100, trade_type="margin_long", opened=D(2026, 3, 23), lot_id=1, **over) -> Lot:
    values = {"required_margin": 90_030, "required_cash": 60_020, "premium": 0, **over}
    return Lot(lot_id, "72030", trade_type, lot_id, opened, margin.due_date(opened), qty, entry, **values)


def test_take_uses_the_oldest_lots_first_and_leaves_the_rounding_in_the_rest() -> None:
    old, mid, new = lot(100, 100_001, lot_id=5), lot(300, 300_100, opened=D(2026, 3, 24), lot_id=2, premium=100), lot(100, lot_id=9, opened=D(2026, 3, 24))
    taken, kept = margin.take([new, mid, old], 200)
    assert [(x.lot_id, x.qty, x.entry_value, x.required_margin, x.required_cash, x.premium) for x in taken] == [
        (5, 100, 100_001, 90_030, 60_020, 0), (2, 100, 100_033, 30_010, 20_006, 33)]
    assert [(x.lot_id, x.qty, x.entry_value, x.required_margin, x.required_cash, x.premium) for x in kept] == [
        (2, 200, 200_067, 60_020, 40_014, 67), (9, 100, 300_100, 90_030, 60_020, 0)]


@pytest.mark.parametrize("seed", range(20))
def test_taking_in_any_pieces_never_loses_a_yen(seed) -> None:
    rng = random.Random(seed)  # nosec B311
    whole = lot(700, rng.randint(1, 10**7), rng.choice(("margin_long", "margin_short")), required_margin=rng.randint(1000, 10**6),
                required_cash=rng.randint(0, 1000), premium=rng.randint(-500, 500))
    left, parts = [whole], []
    while left:
        taken, left = margin.take(left, 100 * rng.randint(1, left[0].qty // 100))
        parts += taken
    for name in ("qty", *margin.PRORATED):
        assert sum(getattr(p, name) for p in parts) == getattr(whole, name)
    assert all(0 <= p.required_cash <= p.required_margin for p in parts)


def test_taking_more_than_the_open_lots_is_an_error() -> None:
    with pytest.raises(ValueError):
        margin.take([lot(100)], 200)


@pytest.mark.parametrize("opened,due", [
    (D(2026, 3, 23), D(2026, 9, 18)),
    (D(2026, 6, 23), D(2026, 12, 23)),
    (D(2026, 8, 31), D(2027, 2, 26)),
    (D(2027, 8, 31), D(2028, 2, 29)),
    (D(2026, 6, 30), D(2026, 12, 30)),
    (D(2026, 7, 2), D(2026, 12, 30)),
    (D(2026, 10, 30), D(2027, 4, 30)),
])
def test_due_date_is_the_sixth_month_moved_earlier_when_closed(opened, due) -> None:
    assert margin.due_date(opened) == due


def test_due_dates_are_sessions_and_never_run_backwards_so_fifo_closes_the_due_lots() -> None:
    days = [d for i in range(3 * 366) if is_session(d := D(2026, 1, 1) + timedelta(days=i))]
    dues = [margin.due_date(d) for d in days]
    assert all(is_session(d) for d in dues)
    assert dues == sorted(dues)


@pytest.mark.parametrize("opened,closed,days", [
    (D(2026, 3, 23), D(2026, 3, 23), 1),
    (D(2026, 3, 23), D(2026, 3, 24), 2),
    (D(2026, 3, 18), D(2026, 3, 19), 2),
    (D(2026, 3, 17), D(2026, 3, 18), 5),
    (D(2026, 3, 25), D(2026, 3, 26), 4),
    (D(2026, 4, 28), D(2026, 4, 30), 7),
    (D(2026, 3, 23), D(2026, 4, 3), 14),
])
def test_interest_days_count_deliveries_two_sessions_later_with_both_ends(opened, closed, days) -> None:
    assert margin.held_days(opened, closed) == days


@pytest.mark.parametrize("trade_type,rate", [("margin_long", Fraction(28, 1000)), ("margin_short", Fraction(115, 10_000))])
def test_carry_is_simple_interest_over_365_days_rounded_down(trade_type, rate) -> None:
    x = lot(entry=1_234_567, trade_type=trade_type)
    assert margin.carry(x, D(2026, 4, 3)) == int(1_234_567 * rate * 14 / 365)
    assert margin.carry(lot(entry=-5_000, trade_type=trade_type), D(2026, 4, 3)) == 0


@pytest.mark.parametrize("trade_type,want", [("margin_long", 12_345 - 700), ("margin_short", 700 - 12_346)])
def test_closing_nets_the_difference_carry_and_premium(trade_type, want) -> None:
    sign = 1 if trade_type == "margin_long" else -1
    closing = margin.close([lot(entry=600, trade_type=trade_type), lot(entry=100, trade_type=trade_type, premium=30 * sign)],
                           Fraction("12345.5"), D(2026, 3, 23))
    assert (closing.difference, closing.carry, closing.premium) == (want, 0, 30 * sign)
    assert closing.realized == want + 30 * sign


@pytest.mark.parametrize("adj,qty,entry,want", [
    (0.5, 300, 300_100, (600, 300_100, None, 0)),
    (1 / 3, 300, 300_100, (900, 300_100, None, 0)),
    (0.1, 100, 300_100, (1_000, 300_100, None, 0)),
    (2 / 3, 300, 300_100, (300, 300_100 - 120_000, None, 0)),
    (20 / 21, 300, 300_100, (300, 300_100 - 17_142, None, 0)),
    (2.0, 300, 300_100, (150, 300_100, None, 0)),
    (10.0, 105, 300_100, (10, 300_100 - 14_290, 14_290, Fraction(1, 2))),
    (100.0, 50, 300_100, (None, None, 300_100, Fraction(1, 2))),
])
def test_only_whole_multiples_change_the_shares(adj, qty, entry, want) -> None:
    after, part, fraction = margin.split(lot(qty, entry), adj, 1200.0)
    assert (after and after.qty, after and after.entry_value, part and part.entry_value, fraction) == want
    if after and part:
        assert after.required_margin + part.required_margin == 90_030


def test_a_split_that_is_not_a_multiple_keeps_the_profit_of_both_sides() -> None:
    cum, adj, qty = 1200, 2 / 3, 300
    for trade_type in ("margin_long", "margin_short"):
        before = lot(qty, 300_000, trade_type)
        after, _, _ = margin.split(before, adj, float(cum))
        day = D(2026, 3, 24)
        assert margin.close([after], Fraction(cum * qty * 2, 3), day).difference == margin.close([before], Fraction(cum * qty), day).difference


@pytest.mark.parametrize("trade_type,sign", [("margin_long", 1), ("margin_short", -1)])
def test_premium_is_paid_by_shorts_to_longs_as_the_published_amount_per_share(trade_type, sign) -> None:
    x = margin.accrue(lot(300, trade_type=trade_type), D(2026, 3, 23), 0.15)
    x = margin.accrue(x, D(2026, 3, 24), 2.4, units=Fraction(1, 2))
    assert (x.premium, x.premium_through) == (sign * (45 + 360), D(2026, 3, 24))


@pytest.mark.parametrize("per_share,qty,amount", [(30, 100, 2_540), (30.5, 300, 7_748), (0, 100, 0), (7.25, 200, 1_227)])
def test_dividend_adjustment_is_the_dividend_after_the_national_tax(per_share, qty, amount) -> None:
    assert margin.dividend_adjustment(per_share, qty) == amount
    assert amount == int(Fraction(str(per_share)) * qty * Fraction(84_685, 100_000))


@pytest.mark.parametrize("terms,reserved,cash,budget", [
    (("0.3", "0"), 90_000, 0, 300_000),
    (("0.5", "0.2"), 90_000, 0, 0),
    (("0.5", "0.2"), 90_000, 1_000_000, 180_000),
    (("0.5", "0.2"), 90_000, 20_000, 100_000),
    (("0.3", "0"), 100, -5, 333),
    (("0.5", "0.2"), 100, -5, 0),
])
def test_an_opening_stays_within_the_reserved_margin_and_its_cash_part(terms, reserved, cash, budget) -> None:
    t = Terms(*map(Fraction, terms))
    assert margin.opening_budget(t, reserved, cash) == budget
    assert margin.required(budget, t.rate) <= reserved


def test_collateral_adds_stock_at_80_percent_and_nets_profits_before_deducting_losses() -> None:
    day = D(2026, 3, 23)
    longs, shorts = lot(100, 100_000, required_margin=30_000, required_cash=0), lot(200, 220_000, "margin_short", required_margin=154_000, required_cash=88_000)
    c = margin.collateral(1_000_000, [(301, 999.5), (100, 10)], [longs, shorts], {"72030": 1_050.0}, day,
                          reserved_cash=200_000, reserved_margin=50_000, reserved_margin_cash=20_000)
    assert c.substitute == int(Fraction(4, 5) * (Fraction("300849.5") + 1000))
    assert c.unrealized == 5_000 + 10_000
    assert c.costs == 100_000 * 28 // 365_000 + 220_000 * 115 // 3_650_000
    assert c.deposit == 1_000_000 - 200_000 + 241_479 - c.costs
    assert c.power == c.deposit - 184_000 - 50_000
    assert c.cash_power == 800_000 - 88_000 - 20_000
    assert c.buying_power == min(c.power, c.cash_power)
    assert c.ratio == c.deposit / 320_000


@pytest.mark.parametrize("close,loss", [(1_000.0, 0), (1_100.0, 0), (1_200.0, -10_000), (900.0, 0)])
def test_only_the_net_loss_reduces_the_deposit(close, loss) -> None:
    day = D(2026, 3, 23)
    lots = [lot(100, 100_000), lot(200, 210_000, "margin_short", lot_id=2)]
    c = margin.collateral(500_000, [], lots, {"72030": close}, day)
    assert c.unrealized == round(100 * close - 100_000 + 210_000 - 200 * close)
    assert c.deposit == 500_000 + loss - c.costs


@pytest.mark.parametrize("deposit,call", [(200_000, False), (199_999, True), (-1, True)])
def test_margin_call_starts_below_20_percent_of_the_contract_value(deposit, call) -> None:
    c = Collateral(cash=deposit, lots=1, notional=1_000_000)
    assert c.below_maintenance is call
    assert c.ratio == deposit / 1_000_000


def test_without_lots_or_margin_orders_the_buying_power_is_the_free_cash() -> None:
    c = margin.collateral(1_000, [(100, 500)], [], {}, D(2026, 3, 23), reserved_cash=400)
    assert (c.engaged, c.buying_power, c.ratio, c.below_maintenance) == (False, 600, None, False)
    ordered = margin.collateral(1_000, [], [], {}, D(2026, 3, 23), reserved_margin=700, reserved_margin_cash=100)
    assert (ordered.engaged, ordered.buying_power) == (True, 300)
