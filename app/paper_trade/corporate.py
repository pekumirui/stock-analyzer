from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
import math

from .tax import Lot, PriceLike

SETTLEMENT_OFFSET_DAYS = 2
_MAX_FACTOR_DENOMINATOR = 1_000_000
_ZERO = Decimal(0)


def _require_date(value: date, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError(f"{name} must be a date")
    return value


def _factor_to_fraction(adj_factor: PriceLike) -> Fraction:
    if isinstance(adj_factor, bool):
        raise TypeError("bool is not a valid adj_factor")
    if isinstance(adj_factor, Decimal):
        if not adj_factor.is_finite() or adj_factor <= _ZERO:
            raise ValueError("adj_factor must be positive and finite")
        return Fraction(adj_factor)
    if isinstance(adj_factor, int):
        if adj_factor <= 0:
            raise ValueError("adj_factor must be positive")
        return Fraction(adj_factor)
    if isinstance(adj_factor, float):
        if not math.isfinite(adj_factor) or adj_factor <= 0.0:
            raise ValueError("adj_factor must be positive and finite")
        candidate = Fraction(adj_factor).limit_denominator(_MAX_FACTOR_DENOMINATOR)
        if math.isclose(float(candidate), adj_factor, rel_tol=1e-12, abs_tol=0.0):
            return candidate
        return Fraction(str(adj_factor))
    raise TypeError(f"unsupported adj_factor type: {type(adj_factor).__name__}")


def last_cum_date(record_date: date, trading_days: Sequence[date]) -> date:
    record_date = _require_date(record_date, "record_date")
    ordered = sorted({_require_date(d, "trading_days element") for d in trading_days})
    effective_idx = bisect_right(ordered, record_date) - 1
    cum_idx = effective_idx - SETTLEMENT_OFFSET_DAYS
    if cum_idx < 0:
        raise ValueError("not enough trading days before record_date")
    return ordered[cum_idx]


def apply_split(lot: Lot, adj_factor: PriceLike) -> tuple[Lot, Decimal]:
    ratio = _factor_to_fraction(adj_factor)
    if lot.qty == 0:
        return Lot(), _ZERO
    exact_qty = Fraction(lot.qty) / ratio
    whole_qty = exact_qty.numerator // exact_qty.denominator
    frac_part = exact_qty - whole_qty
    fractional_qty = _ZERO if frac_part == 0 else Decimal(frac_part.numerator) / Decimal(frac_part.denominator)
    if whole_qty == 0:
        return Lot(), fractional_qty
    new_avg_cost = Decimal(math.ceil(Fraction(lot.avg_cost) * ratio))
    return Lot(qty=whole_qty, avg_cost=new_avg_cost), fractional_qty
