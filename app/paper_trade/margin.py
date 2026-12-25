from __future__ import annotations

import math
from calendar import monthrange
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from fractions import Fraction

from app.models import MarginAlert
from app.paper_trade.calendar import is_session, next_session
from app.paper_trade.corporate import SETTLEMENT_DAYS, split_ratio
from app.paper_trade.tax import NATIONAL_TAX, PriceLike

BUY_INTEREST_RATE = Fraction("0.0280")
STOCK_LOAN_RATE = Fraction("0.0115")
SUBSTITUTE_RATE = Fraction("0.80")
MAINTENANCE_RATE = Fraction("0.20")
DELIVERY_MARGIN_RATE = Fraction("0.302")
MINIMUM_DEPOSIT = 300_000
DUE_MONTHS = 6
YEAR_DAYS = 365


@dataclass(frozen=True)
class Leg:
    label: str
    opens: bool
    direction: int
    lendable: tuple[str, ...] | None = None


LEGS = {
    ("cash", "buy"): Leg("現物買", True, 1),
    ("cash", "sell"): Leg("現物売", False, 1),
    ("margin_long", "buy"): Leg("信用新規買", True, 1, ("貸借", "信用")),
    ("margin_long", "sell"): Leg("信用返済売", False, 1),
    ("margin_short", "sell"): Leg("信用新規売", True, -1, ("貸借",)),
    ("margin_short", "buy"): Leg("信用返済買", False, -1),
}
DIRECTION = {trade_type: leg.direction for (trade_type, _), leg in LEGS.items()}
CLOSE_SIDE = {trade_type: side for (trade_type, side), leg in LEGS.items() if not leg.opens}
CARRY = {"margin_long": ("margin_interest", BUY_INTEREST_RATE), "margin_short": ("stock_loan", STOCK_LOAN_RATE)}


@dataclass(frozen=True)
class Terms:
    rate: Fraction
    cash_rate: Fraction


STANDARD = Terms(Fraction("0.30"), Fraction(0))
FIRST_STAGE = Terms(Fraction("0.50"), Fraction("0.20"))
REGULATED = {
    "003": FIRST_STAGE,
    "004": Terms(Fraction("0.70"), Fraction("0.40")),
    "005": Terms(Fraction("0.90"), Fraction("0.60")),
}
SUSPENDED = "006"


class Barred(ValueError):
    pass


def opening_terms(leg: Leg, margin_type: str | None, alert: MarginAlert | None) -> Terms:
    if margin_type not in (leg.lendable or ()):
        raise Barred(f"貸借区分が{margin_type or '不明'}の銘柄は{leg.label}ができない（{'・'.join(leg.lendable or ())}だけ）")
    if alert is None:
        return STANDARD
    if alert.reg_class == SUSPENDED:
        raise Barred("東証の信用規制（4 次）で、信用の新規が止まっている")
    if leg.direction < 0 and alert.restricted_by_jsf:
        raise Barred("日証金の貸株申込制限（売り禁）で、信用新規売が止まっている")
    return REGULATED.get(alert.reg_class, FIRST_STAGE if alert.restricted else STANDARD)


def exact(value: PriceLike | Fraction) -> Fraction:
    return value if isinstance(value, Fraction) else Fraction(str(value))


def required(value: int, rate: Fraction) -> int:
    return math.ceil(value * rate)


def opening_budget(terms: Terms, margin: int, cash: int) -> int:
    limits = [Fraction(margin) / terms.rate]
    if terms.cash_rate:
        limits.append(Fraction(cash) / terms.cash_rate)
    return max(0, math.floor(min(limits)))


@dataclass(frozen=True)
class Lot:
    lot_id: int
    code: str
    trade_type: str
    order_id: int
    opened_date: date
    due_date: date
    qty: int
    entry_value: int
    required_margin: int
    required_cash: int
    premium: int = 0
    premium_through: date | None = None

    @property
    def direction(self) -> int:
        return DIRECTION[self.trade_type]


PRORATED = ("entry_value", "required_margin", "required_cash", "premium")


def _cut(lot: Lot, share: Fraction, qty: int, rest_qty: int) -> tuple[Lot, Lot]:
    part = {name: math.floor(getattr(lot, name) * share) for name in PRORATED}
    rest = {name: getattr(lot, name) - value for name, value in part.items()}
    return replace(lot, qty=qty, **part), replace(lot, qty=rest_qty, **rest)


def take(lots: Iterable[Lot], qty: int) -> tuple[list[Lot], list[Lot]]:
    taken, kept = [], []
    for lot in sorted(lots, key=lambda x: (x.opened_date, x.lot_id)):
        n = min(qty, lot.qty)
        qty -= n
        if n == lot.qty:
            taken.append(lot)
        elif n:
            part, rest = _cut(lot, Fraction(n, lot.qty), n, lot.qty - n)
            taken.append(part)
            kept.append(rest)
        else:
            kept.append(lot)
    if qty:
        raise ValueError("qty must be at most the open lots")
    return taken, kept


def split(lot: Lot, adj_factor: PriceLike, cum_close: PriceLike) -> tuple[Lot | None, Lot | None, Fraction]:
    ratio = split_ratio(adj_factor)
    after = lot.qty / ratio
    if (1 / ratio).denominator == 1:
        return replace(lot, qty=int(after)), None, Fraction(0)
    if ratio < 1:
        rights = math.floor(exact(cum_close) * (1 - ratio) * lot.qty)
        return replace(lot, entry_value=lot.entry_value - rights), None, Fraction(0)
    whole = math.floor(after)
    fraction = after - whole
    if not fraction:
        return replace(lot, qty=whole), None, fraction
    part, rest = _cut(lot, fraction / after, 0, whole)
    return rest if whole else None, part, fraction


def due_date(opened: date) -> date:
    years, month = divmod(opened.month - 1 + DUE_MONTHS, 12)
    year = opened.year + years
    day = date(year, month + 1, min(opened.day, monthrange(year, month + 1)[1]))
    while not is_session(day):
        day -= timedelta(days=1)
    return day


def delivery(day: date) -> date:
    for _ in range(SETTLEMENT_DAYS):
        day = next_session(day)
    return day


def held_days(opened: date, closed: date) -> int:
    return (delivery(closed) - delivery(opened)).days + 1


def carry(lot: Lot, day: date) -> int:
    _, rate = CARRY[lot.trade_type]
    return math.floor(max(0, lot.entry_value) * rate * held_days(lot.opened_date, day) / YEAR_DAYS)


def accrue(lot: Lot, app_date: date, fee: PriceLike, units: Fraction = Fraction(1)) -> Lot:
    amount = math.floor(exact(fee) * lot.qty * units)
    return replace(lot, premium=lot.premium + lot.direction * amount, premium_through=app_date)


def dividend_adjustment(per_share: PriceLike, qty: int) -> int:
    return math.floor(exact(per_share) * qty * (1 - NATIONAL_TAX))


@dataclass(frozen=True)
class Closing:
    difference: int
    carry: int
    premium: int

    @property
    def costs(self) -> int:
        return self.carry - self.premium

    @property
    def realized(self) -> int:
        return self.difference - self.costs


def rounded(value: Fraction, side_pays: bool) -> int:
    return math.ceil(value) if side_pays else math.floor(value)


def difference(direction: int, value: Fraction, entry_value: int) -> int:
    return direction * (rounded(value, direction < 0) - entry_value)


def close(lots: Sequence[Lot], value: Fraction, day: date) -> Closing:
    return Closing(
        difference=difference(lots[0].direction, value, sum(lot.entry_value for lot in lots)),
        carry=sum(carry(lot, day) for lot in lots),
        premium=sum(lot.premium for lot in lots),
    )


def exchange(lot: Lot, day: date) -> Closing:
    return close([lot], Fraction(0), day)


@dataclass(frozen=True)
class Undelivered:
    code: str
    trade_type: str
    qty: int
    entry_value: int
    required_margin: int
    required_cash: int
    delivered_on: date

    def pnl(self, price: PriceLike) -> int:
        return difference(DIRECTION[self.trade_type], exact(price) * self.qty, self.entry_value)


@dataclass(frozen=True)
class Collateral:
    cash: int
    reserved_cash: int = 0
    substitute: int = 0
    lots: int = 0
    unrealized: int = 0
    costs: int = 0
    long_value: int = 0
    short_value: int = 0
    notional: int = 0
    required: int = 0
    required_cash: int = 0
    reserved_margin: int = 0
    reserved_margin_cash: int = 0
    undelivered: int = 0
    undelivered_pnl: int = 0
    undelivered_margin: int = 0

    @property
    def deposit(self) -> int:
        return self.cash - self.reserved_cash + self.substitute + min(0, self.unrealized + self.undelivered_pnl) - self.costs

    @property
    def margin_pnl(self) -> int:
        return self.unrealized - self.costs

    @property
    def power(self) -> int:
        return self.deposit - self.required - self.reserved_margin

    @property
    def cash_power(self) -> int:
        return self.cash - self.reserved_cash - self.required_cash - self.reserved_margin_cash

    @property
    def engaged(self) -> bool:
        return bool(self.lots or self.undelivered or self.reserved_margin)

    @property
    def buying_power(self) -> int:
        return min(self.cash_power, self.power) if self.engaged else self.cash_power

    @property
    def ratio(self) -> float | None:
        return self.deposit / self.notional if self.notional > 0 else None

    @property
    def below_maintenance(self) -> bool:
        return self.lots > 0 and self.deposit < self.notional * MAINTENANCE_RATE


def collateral(cash: int, holdings: Iterable[tuple[int, PriceLike]], lots: Sequence[Lot], closes: Mapping[str, PriceLike],
               day: date, reserved_cash: int = 0, reserved_margin: int = 0, reserved_margin_cash: int = 0,
               undelivered: Sequence[tuple[Undelivered, PriceLike]] = ()) -> Collateral:
    values = [exact(closes[lot.code]) * lot.qty for lot in lots]
    marks = [close([lot], value, day) for lot, value in zip(lots, values)]
    long_value, short_value = (round(sum(v for lot, v in zip(lots, values) if lot.direction == side)) for side in (1, -1))
    bound = [*lots, *(d for d, _ in undelivered)]
    return Collateral(
        cash=cash, reserved_cash=reserved_cash,
        substitute=math.floor(sum((exact(price) * qty for qty, price in holdings), Fraction(0)) * SUBSTITUTE_RATE),
        lots=len(lots), unrealized=sum(m.difference for m in marks), costs=sum(m.costs for m in marks),
        long_value=long_value, short_value=short_value, notional=sum(b.entry_value for b in bound), required=sum(b.required_margin for b in bound),
        required_cash=sum(b.required_cash for b in bound),
        reserved_margin=reserved_margin, reserved_margin_cash=reserved_margin_cash,
        undelivered=len(undelivered), undelivered_pnl=sum(d.pnl(price) for d, price in undelivered),
        undelivered_margin=sum(d.required_margin for d, _ in undelivered),
    )
