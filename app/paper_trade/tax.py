from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import math

PriceLike = Decimal | int | float

NATIONAL_TAX_NUMERATOR = 15_315
NATIONAL_TAX_DENOMINATOR = 100_000
LOCAL_TAX_NUMERATOR = 5
LOCAL_TAX_DENOMINATOR = 100

_ZERO = Decimal(0)


def _to_decimal(value: PriceLike) -> Decimal:
    if isinstance(value, bool):
        raise TypeError("bool is not a valid price")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("price must be finite")
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("price must be finite")
        return Decimal(str(value))
    raise TypeError(f"unsupported price type: {type(value).__name__}")


def _require_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    return value


def _ceil_yen(value: Fraction) -> Decimal:
    return Decimal(math.ceil(value))


def _floor_yen(value: Fraction) -> int:
    return math.floor(value)


@dataclass(frozen=True)
class Lot:
    qty: int = 0
    avg_cost: Decimal = _ZERO

    def __post_init__(self) -> None:
        qty = _require_int(self.qty, "qty")
        if qty < 0:
            raise ValueError("qty must be non-negative")
        cost = _to_decimal(self.avg_cost)
        if cost < _ZERO:
            raise ValueError("avg_cost must be non-negative")
        if qty == 0 and cost != _ZERO:
            raise ValueError("avg_cost must be 0 when qty is 0")
        object.__setattr__(self, "avg_cost", cost)


def buy(lot: Lot, qty: int, price: PriceLike) -> Lot:
    qty = _require_int(qty, "qty")
    if qty <= 0:
        raise ValueError("qty must be positive")
    unit_price = _to_decimal(price)
    if unit_price < _ZERO:
        raise ValueError("price must be non-negative")
    new_qty = lot.qty + qty
    total_cost = Fraction(lot.avg_cost) * lot.qty + Fraction(unit_price) * qty
    return Lot(qty=new_qty, avg_cost=_ceil_yen(total_cost / new_qty))


def sell(lot: Lot, qty: int, price: PriceLike) -> tuple[Lot, int]:
    qty = _require_int(qty, "qty")
    if qty <= 0:
        raise ValueError("qty must be positive")
    if qty > lot.qty:
        raise ValueError("qty exceeds lot.qty")
    unit_price = _to_decimal(price)
    if unit_price < _ZERO:
        raise ValueError("price must be non-negative")
    unit_cost = _ceil_yen(Fraction(lot.avg_cost))
    proceeds = _floor_yen(Fraction(unit_price) * qty)
    realized_gain = proceeds - int(unit_cost) * qty
    remaining = lot.qty - qty
    next_lot = Lot() if remaining == 0 else Lot(qty=remaining, avg_cost=unit_cost)
    return next_lot, realized_gain


def annual_tax(taxable_income: int) -> int:
    taxable_income = _require_int(taxable_income, "taxable_income")
    if taxable_income <= 0:
        return 0
    national = (taxable_income * NATIONAL_TAX_NUMERATOR) // NATIONAL_TAX_DENOMINATOR
    local = (taxable_income * LOCAL_TAX_NUMERATOR) // LOCAL_TAX_DENOMINATOR
    return national + local


@dataclass(frozen=True)
class TaxYear:
    year: int
    realized: int = 0
    dividends: int = 0
    withheld: int = 0

    def __post_init__(self) -> None:
        _require_int(self.year, "year")
        _require_int(self.realized, "realized")
        dividends = _require_int(self.dividends, "dividends")
        withheld = _require_int(self.withheld, "withheld")
        if dividends < 0:
            raise ValueError("dividends must be non-negative")
        if withheld < 0:
            raise ValueError("withheld must be non-negative")


def settle(
    tax_year: TaxYear,
    realized_delta: int = 0,
    dividend_delta: int = 0,
) -> tuple[TaxYear, int]:
    realized_delta = _require_int(realized_delta, "realized_delta")
    dividend_delta = _require_int(dividend_delta, "dividend_delta")
    if dividend_delta < 0:
        raise ValueError("dividend_delta must be non-negative")
    new_realized = tax_year.realized + realized_delta
    new_dividends = tax_year.dividends + dividend_delta
    target_withheld = annual_tax(new_realized + new_dividends)
    tax_cash = tax_year.withheld - target_withheld
    updated = TaxYear(
        year=tax_year.year,
        realized=new_realized,
        dividends=new_dividends,
        withheld=target_withheld,
    )
    return updated, tax_cash
