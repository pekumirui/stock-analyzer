from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

PriceLike = Decimal | int | float

NATIONAL_TAX = Fraction(15_315, 100_000)
LOCAL_TAX = Fraction(5, 100)


@dataclass(frozen=True)
class Lot:
    qty: int = 0
    avg_cost: Decimal = Decimal(0)


def buy(lot: Lot, qty: int, price: PriceLike) -> Lot:
    return acquire(lot, qty, Fraction(Decimal(str(price))) * qty)


def acquire(lot: Lot, qty: int, cost: Fraction | int) -> Lot:
    if qty <= 0:
        raise ValueError("qty must be positive")
    new_qty = lot.qty + qty
    return Lot(new_qty, Decimal(math.ceil((Fraction(lot.avg_cost) * lot.qty + cost) / new_qty)))


def sell(lot: Lot, qty: int, price: PriceLike) -> tuple[Lot, int]:
    return release(lot, qty, math.floor(Fraction(Decimal(str(price))) * qty))


def release(lot: Lot, qty: int, proceeds: int) -> tuple[Lot, int]:
    if not 0 < qty <= lot.qty:
        raise ValueError("qty must be positive and at most lot.qty")
    unit_cost = math.ceil(lot.avg_cost)
    remaining = lot.qty - qty
    next_lot = Lot(remaining, Decimal(unit_cost)) if remaining else Lot()
    return next_lot, proceeds - unit_cost * qty


def annual_tax(taxable_income: int) -> int:
    if taxable_income <= 0:
        return 0
    return math.floor(taxable_income * NATIONAL_TAX) + math.floor(taxable_income * LOCAL_TAX)


@dataclass(frozen=True)
class TaxYear:
    year: int
    realized: int = 0
    dividends: int = 0
    withheld: int = 0


def settle(tax_year: TaxYear, realized_delta: int = 0, dividend_delta: int = 0) -> tuple[TaxYear, int]:
    realized = tax_year.realized + realized_delta
    dividends = tax_year.dividends + dividend_delta
    withheld = annual_tax(realized + dividends)
    return TaxYear(tax_year.year, realized, dividends, withheld), tax_year.withheld - withheld
