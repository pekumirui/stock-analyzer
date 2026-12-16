from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from itertools import permutations, product
import math

import pytest

from app.paper_trade.tax import Lot, TaxYear, annual_tax, buy, sell, settle


def test_nta_1466_official_example() -> None:
    lot = Lot()
    lot = buy(lot, 5000, 800)
    assert lot == Lot(5000, Decimal(800))

    lot = buy(lot, 2000, 850)
    assert lot == Lot(7000, Decimal(815))

    lot, gain1 = sell(lot, 3000, 900)
    assert lot == Lot(4000, Decimal(815))
    assert gain1 == 255_000

    lot = buy(lot, 5000, 870)
    assert lot == Lot(9000, Decimal(846))

    lot, gain2 = sell(lot, 6000, 950)
    assert lot == Lot(3000, Decimal(846))
    assert gain2 == 624_000


def test_buy_rounds_up_exact_and_fractional_boundaries() -> None:
    lot = buy(Lot(), 100, Decimal("1000.0"))
    assert lot == Lot(100, Decimal(1000))

    lot_frac = buy(Lot(), 100, Decimal("1000.5"))
    assert lot_frac == Lot(100, Decimal(1001))

    lot_exact_div3 = buy(buy(Lot(), 100, 1000), 200, 1003)
    assert lot_exact_div3 == Lot(300, Decimal(1002))

    lot_inexact_div3 = buy(buy(Lot(), 100, 1000), 200, 1001)
    assert lot_inexact_div3 == Lot(300, Decimal(1001))

    lot_small_slip = buy(Lot(), 100, Decimal("1000.01"))
    assert lot_small_slip == Lot(100, Decimal(1001))


def test_sell_full_and_fractional_price() -> None:
    lot = Lot(100, Decimal(1000))
    rem, gain = sell(lot, 100, Decimal("1000.5"))
    assert rem == Lot(0, Decimal(0))
    assert gain == 50

    rem2, gain2 = sell(Lot(1, Decimal(1000)), 1, Decimal("1000.9"))
    assert rem2 == Lot(0, Decimal(0))
    assert gain2 == 0

    rem3, gain3 = sell(Lot(100, Decimal("1000.2")), 40, 1010)
    assert rem3 == Lot(60, Decimal(1001))
    assert gain3 == 40 * 1010 - 40 * 1001


def test_buy_sell_exhaustive_combinations() -> None:
    q1s = (100, 300)
    p1s = (Decimal("500"), Decimal("800.5"))
    q2s = (100, 200)
    p2s = (Decimal("500"), Decimal("850.3"), Decimal("1001"))
    sell_ratios = (1, 2)
    sell_prices = (Decimal("400"), Decimal("850.5"), Decimal("1200"))

    for q1, p1, q2, p2, denom, sp in product(q1s, p1s, q2s, p2s, sell_ratios, sell_prices):
        l1 = buy(Lot(), q1, p1)
        expected_c1 = Decimal(math.ceil(Fraction(p1)))
        assert l1 == Lot(q1, expected_c1)

        l2 = buy(l1, q2, p2)
        expected_c2 = Decimal(math.ceil((Fraction(expected_c1) * q1 + Fraction(p2) * q2) / (q1 + q2)))
        assert l2 == Lot(q1 + q2, expected_c2)
        assert l2.avg_cost == l2.avg_cost.to_integral_value()

        sq = l2.qty // denom
        l3, gain = sell(l2, sq, sp)
        expected_proceeds = math.floor(Fraction(sp) * sq)
        assert gain == expected_proceeds - int(expected_c2) * sq
        if sq == l2.qty:
            assert l3 == Lot(0, Decimal(0))
        else:
            assert l3 == Lot(l2.qty - sq, expected_c2)


def test_annual_tax_separate_national_and_local_floor() -> None:
    assert annual_tax(-10_000) == 0
    assert annual_tax(0) == 0
    assert annual_tax(10) == 1
    assert annual_tax(1_005) == 203
    assert annual_tax(1_000_000) == 203_150

    diff_count = 0
    for income in range(0, 10_001):
        nat = math.floor(Fraction(income * 15_315, 100_000))
        loc = math.floor(Fraction(income * 5, 100))
        got = annual_tax(income)
        assert got == nat + loc
        combined = math.floor(Fraction(income * 20_315, 100_000))
        assert combined - got in (0, 1)
        if combined != got:
            diff_count += 1
    assert diff_count > 0


def test_settle_withhold_refund_and_rewithhold() -> None:
    ty = TaxYear(year=2026)

    ty, cash1 = settle(ty, realized_delta=100_000)
    assert ty == TaxYear(2026, realized=100_000, dividends=0, withheld=20_315)
    assert cash1 == -20_315

    ty, cash2 = settle(ty, realized_delta=-120_000)
    assert ty == TaxYear(2026, realized=-20_000, dividends=0, withheld=0)
    assert cash2 == 20_315

    ty, cash3 = settle(ty, dividend_delta=50_000)
    assert ty == TaxYear(2026, realized=-20_000, dividends=50_000, withheld=6_094)
    assert cash3 == -6_094

    assert cash1 + cash2 + cash3 == -ty.withheld


def test_settle_path_independence_across_all_permutations() -> None:
    event_sets = (
        (("r", 100_000), ("r", -120_000), ("d", 50_000), ("r", 30_000)),
        (("r", 1_005), ("r", -500), ("d", 500), ("r", -2_000)),
        (("d", 20_000), ("r", -15_000), ("r", -10_000), ("d", 10_000)),
    )
    for events in event_sets:
        expected_realized = sum(v for kind, v in events if kind == "r")
        expected_dividends = sum(v for kind, v in events if kind == "d")
        expected_withheld = annual_tax(expected_realized + expected_dividends)
        for order in permutations(events):
            ty = TaxYear(year=2026)
            total_cash = 0
            for kind, val in order:
                prev_withheld = ty.withheld
                prev_taxable = ty.realized + ty.dividends
                if kind == "r":
                    ty, cash = settle(ty, realized_delta=val)
                else:
                    ty, cash = settle(ty, dividend_delta=val)
                assert ty.withheld == prev_withheld - cash
                assert ty.withheld == annual_tax(ty.realized + ty.dividends)
                new_taxable = ty.realized + ty.dividends
                if new_taxable >= prev_taxable:
                    assert cash <= 0
                else:
                    assert cash >= 0
                total_cash += cash
            assert ty == TaxYear(2026, expected_realized, expected_dividends, expected_withheld)
            assert total_cash == -expected_withheld


def test_tax_year_rollover_no_loss_carryforward() -> None:
    y1_outcomes = (-500_000, -1_000, 0, 200_000)
    y2_realized = (-100_000, 0, 100_000, 300_000)
    y2_dividends = (0, 50_000)

    for r1, r2, d2 in product(y1_outcomes, y2_realized, y2_dividends):
        ty1, c1 = settle(TaxYear(2025), realized_delta=r1)
        assert c1 == -annual_tax(r1)
        assert ty1.withheld == annual_tax(r1)

        ty2_start = TaxYear(2026)
        ty2, c2_r = settle(ty2_start, realized_delta=r2)
        ty2, c2_d = settle(ty2, dividend_delta=d2)
        assert ty2 == TaxYear(2026, realized=r2, dividends=d2, withheld=annual_tax(r2 + d2))
        assert c2_r + c2_d == -annual_tax(r2 + d2)


def test_tax_validation_errors() -> None:
    with pytest.raises(ValueError):
        Lot(-1, Decimal(0))
    with pytest.raises(ValueError):
        Lot(0, Decimal(100))
    with pytest.raises(ValueError):
        Lot(100, Decimal(-1))
    with pytest.raises(TypeError):
        Lot(True, Decimal(0))
    with pytest.raises(ValueError):
        buy(Lot(), 0, 100)
    with pytest.raises(ValueError):
        buy(Lot(), -10, 100)
    with pytest.raises(ValueError):
        buy(Lot(), 100, -1)
    with pytest.raises(ValueError):
        buy(Lot(), 100, float("nan"))
    with pytest.raises(ValueError):
        buy(Lot(), 100, Decimal("Infinity"))
    with pytest.raises(TypeError):
        buy(Lot(), 100, True)
    with pytest.raises(ValueError):
        sell(Lot(100, Decimal(500)), 0, 600)
    with pytest.raises(ValueError):
        sell(Lot(100, Decimal(500)), 101, 600)
    with pytest.raises(ValueError):
        sell(Lot(100, Decimal(500)), 10, -1)
    with pytest.raises(ValueError):
        TaxYear(2026, dividends=-1)
    with pytest.raises(ValueError):
        TaxYear(2026, withheld=-1)
    with pytest.raises(ValueError):
        settle(TaxYear(2026), dividend_delta=-10)
    with pytest.raises(TypeError):
        settle(TaxYear(2026), realized_delta=True)
