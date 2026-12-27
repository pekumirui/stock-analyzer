from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from fractions import Fraction

from .tax import Lot, PriceLike

SETTLEMENT_DAYS = 2
SETTLEMENT_DAYS_BEFORE = (date(2019, 7, 16), 3)


def split_ratio(adj_factor: PriceLike) -> Fraction:
    if adj_factor <= 0:
        raise ValueError("adj_factor must be positive")
    if not isinstance(adj_factor, float):
        return Fraction(adj_factor)
    candidate = Fraction(adj_factor).limit_denominator(1_000_000)
    if math.isclose(float(candidate), adj_factor, rel_tol=1e-12, abs_tol=0.0):
        return candidate
    return Fraction(str(adj_factor))


def last_cum_date(record_date: date, trading_days: Sequence[date]) -> date:
    settled = bisect_right(trading_days, record_date) - 1
    i = settled - SETTLEMENT_DAYS
    changed, days = SETTLEMENT_DAYS_BEFORE
    if i >= 0 and trading_days[i] < changed:
        i = settled - days
    if i < 0 or trading_days[-1] < record_date:
        raise ValueError("trading_days must cover record_date")
    return trading_days[i]


def apply_split(lot: Lot, adj_factor: PriceLike) -> tuple[Lot, Decimal]:
    ratio = split_ratio(adj_factor)
    exact_qty = lot.qty / ratio
    whole_qty = math.floor(exact_qty)
    frac = exact_qty - whole_qty
    fractional_qty = Decimal(frac.numerator) / Decimal(frac.denominator) if frac else Decimal(0)
    if whole_qty == 0:
        return Lot(), fractional_qty
    return Lot(whole_qty, Decimal(math.ceil(Fraction(lot.avg_cost) * ratio))), fractional_qty
