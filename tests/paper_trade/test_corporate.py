from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import product
import math

import pytest

from app.paper_trade.corporate import apply_split, last_cum_date
from app.paper_trade.tax import Lot, TaxYear, annual_tax, buy, sell, settle


def _sample_trading_days(start: date, end: date, holidays: set[date]) -> list[date]:
    out = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5 and cur not in holidays:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def test_last_cum_date_known_tse_dates() -> None:
    holidays = {
        date(2023, 12, 30),
        date(2023, 12, 31),
        date(2024, 1, 1),
        date(2024, 1, 2),
        date(2024, 1, 3),
        date(2024, 3, 20),
        date(2025, 3, 20),
    }
    days = _sample_trading_days(date(2023, 12, 1), date(2025, 4, 10), holidays)

    assert last_cum_date(date(2023, 12, 31), days) == date(2023, 12, 27)
    assert last_cum_date(date(2024, 3, 31), days) == date(2024, 3, 27)
    assert last_cum_date(date(2024, 3, 29), days) == date(2024, 3, 27)
    assert last_cum_date(date(2025, 3, 31), days) == date(2025, 3, 27)

    assert last_cum_date(date(2024, 3, 31), list(reversed(days)) + days[:5]) == date(2024, 3, 27)


def test_last_cum_date_exhaustive_t_plus_2_invariant() -> None:
    holidays = {
        date(2024, 1, 1),
        date(2024, 1, 2),
        date(2024, 1, 3),
        date(2024, 1, 8),
        date(2024, 2, 12),
        date(2024, 2, 23),
        date(2024, 3, 20),
        date(2024, 4, 29),
        date(2024, 5, 3),
        date(2024, 5, 6),
        date(2024, 7, 15),
        date(2024, 8, 12),
        date(2024, 9, 16),
        date(2024, 9, 23),
        date(2024, 10, 14),
        date(2024, 11, 4),
        date(2024, 12, 31),
        date(2025, 1, 1),
        date(2025, 1, 2),
        date(2025, 1, 3),
    }
    days = _sample_trading_days(date(2023, 12, 15), date(2025, 1, 15), holidays)
    idx_of = {d: i for i, d in enumerate(days)}

    cur = date(2024, 1, 1)
    while cur <= date(2024, 12, 31):
        cum = last_cum_date(cur, days)
        cum_i = idx_of[cum]
        settlement_if_bought_on_cum = days[cum_i + 2]
        settlement_if_bought_next_day = days[cum_i + 3]
        assert settlement_if_bought_on_cum <= cur
        assert settlement_if_bought_next_day > cur
        cur += timedelta(days=1)


def test_last_cum_date_errors() -> None:
    days = [date(2024, 3, 27), date(2024, 3, 28)]
    with pytest.raises(ValueError):
        last_cum_date(date(2024, 3, 28), days)
    with pytest.raises(ValueError):
        last_cum_date(date(2024, 3, 26), [date(2024, 3, 27), date(2024, 3, 28), date(2024, 3, 29)])
    with pytest.raises(TypeError):
        last_cum_date(datetime(2024, 3, 29, 9, 0), days)


def test_apply_split_real_jquants_factors_and_consolidation_cases() -> None:
    lot2, frac2 = apply_split(Lot(100, Decimal(1000)), 0.5)
    assert lot2 == Lot(200, Decimal(500))
    assert frac2 == Decimal(0)

    lot3, frac3 = apply_split(Lot(100, Decimal(1000)), 0.3333333333333333)
    assert lot3 == Lot(300, Decimal(334))
    assert frac3 == Decimal(0)

    lot15, frac15 = apply_split(Lot(100, Decimal(1500)), 0.06666666666666667)
    assert lot15 == Lot(1500, Decimal(100))
    assert frac15 == Decimal(0)

    odd_lot, frac_odd = apply_split(Lot(100, Decimal(200)), 5.0)
    assert odd_lot == Lot(20, Decimal(1000))
    assert frac_odd == Decimal(0)

    cons3, frac_c3 = apply_split(Lot(100, Decimal(200)), 3.0)
    assert cons3 == Lot(33, Decimal(600))
    assert frac_c3 == Decimal(1) / Decimal(3)

    squeeze, frac_sq = apply_split(Lot(50, Decimal(200)), 100.0)
    assert squeeze == Lot(0, Decimal(0))
    assert frac_sq == Decimal("0.5")

    empty, frac_empty = apply_split(Lot(), 0.5)
    assert empty == Lot(0, Decimal(0))
    assert frac_empty == Decimal(0)


def test_apply_split_exhaustive_combinations() -> None:
    qtys = (0, 1, 50, 100, 101, 300)
    costs = (Decimal(100), Decimal(1001), Decimal(1500))
    factors = (
        (0.5, Fraction(1, 2)),
        (0.2, Fraction(1, 5)),
        (0.3333333333333333, Fraction(1, 3)),
        (0.06666666666666667, Fraction(1, 15)),
        (1.0, Fraction(1, 1)),
        (2.0, Fraction(2, 1)),
        (3.0, Fraction(3, 1)),
        (5.0, Fraction(5, 1)),
        (10.0, Fraction(10, 1)),
        (100.0, Fraction(100, 1)),
    )

    for qty, cost, (factor, exact_ratio) in product(qtys, costs, factors):
        lot = Lot() if qty == 0 else Lot(qty, cost)
        new_lot, frac = apply_split(lot, factor)
        if qty == 0:
            assert new_lot == Lot()
            assert frac == Decimal(0)
            continue

        exact_qty = Fraction(qty) / exact_ratio
        expected_whole = exact_qty.numerator // exact_qty.denominator
        expected_frac = exact_qty - expected_whole

        assert new_lot.qty == expected_whole
        assert Decimal(0) <= frac < Decimal(1)
        if expected_frac == 0:
            assert frac == Decimal(0)
        else:
            assert frac == Decimal(expected_frac.numerator) / Decimal(expected_frac.denominator)

        if expected_whole == 0:
            assert new_lot == Lot(0, Decimal(0))
        else:
            assert new_lot.avg_cost == Decimal(math.ceil(Fraction(cost) * exact_ratio))


def test_apply_split_errors() -> None:
    lot = Lot(100, Decimal(1000))
    for bad in (0.0, -0.5, float("nan"), float("inf"), Decimal(0), Decimal(-1)):
        with pytest.raises(ValueError):
            apply_split(lot, bad)
    with pytest.raises(TypeError):
        apply_split(lot, True)


def test_end_to_end_lifecycle_combinations() -> None:
    days = _sample_trading_days(date(2025, 3, 1), date(2026, 4, 10), {date(2025, 3, 20), date(2026, 3, 20)})
    cum_2025 = last_cum_date(date(2025, 3, 31), days)
    assert cum_2025 == date(2025, 3, 27)

    split_factors = (0.5, 0.3333333333333333, 3.0, 5.0)
    sell_prices_1 = (Decimal("950"), Decimal("750"))
    sell_prices_2 = (Decimal("600"), Decimal("1400"))
    div_per_share = (0, 25)
    next_year_gains = (-50_000, 80_000)

    for factor, sp1, sp2, dps, ny_gain in product(
        split_factors, sell_prices_1, sell_prices_2, div_per_share, next_year_gains
    ):
        lot = buy(Lot(), 200, 800)
        lot = buy(lot, 100, 860)
        assert lot == Lot(300, Decimal(820))

        lot, g1 = sell(lot, 100, sp1)
        assert lot == Lot(200, Decimal(820))

        ty_2025 = TaxYear(2025)
        ty_2025, tc1 = settle(ty_2025, realized_delta=g1)

        div_total = lot.qty * dps
        ty_2025, tc_div = settle(ty_2025, dividend_delta=div_total)

        lot_after, frac = apply_split(lot, factor)
        if factor == 3.0:
            assert lot_after.qty == 66
            assert frac == Decimal(2) / Decimal(3)
        else:
            assert frac == Decimal(0)

        adj_sell_price = sp2 * Decimal(str(factor)) if factor < 1 else sp2 * Decimal(str(int(factor)))
        lot_end, g2 = sell(lot_after, lot_after.qty, adj_sell_price)
        assert lot_end == Lot(0, Decimal(0))

        ty_2025, tc2 = settle(ty_2025, realized_delta=g2)
        assert tc1 + tc_div + tc2 == -ty_2025.withheld
        assert ty_2025.withheld == annual_tax(g1 + g2 + div_total)

        ty_2026 = TaxYear(2026)
        ty_2026, tc_2026 = settle(ty_2026, realized_delta=ny_gain)
        assert ty_2026.withheld == annual_tax(ny_gain)
        assert tc_2026 == -annual_tax(ny_gain)
