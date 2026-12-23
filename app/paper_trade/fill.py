from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Literal

from app.market.price_limit import at_limit

TRIGGER_RATE = Fraction("0.90")
SHORT_RULE_QTY = 5_100


@dataclass(frozen=True)
class Bar:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class Order:
    order_id: str | int
    side: Literal["buy", "sell"]
    qty: int
    order_type: Literal["market", "limit"]
    limit_price: float | None
    start_at: datetime
    short_rule: bool = False


@dataclass(frozen=True)
class Fill:
    order_id: str | int
    time: datetime
    qty: int
    base_price: float
    price: float


def hits_trigger(low: float, base: float) -> bool:
    return Fraction(str(low)) <= Fraction(str(base)) * TRIGGER_RATE


@dataclass(frozen=True)
class ShortRule:
    base: float
    last: float
    triggered: bool
    rising: bool = False

    def step(self, bar: Bar) -> tuple["ShortRule", "ShortRule"]:
        now = replace(self, triggered=self.triggered or hits_trigger(bar.low, self.base))
        return now, now if bar.close == now.last else replace(now, last=bar.close, rising=bar.close > now.last)

    def allows(self, order: Order) -> bool:
        limit = order.limit_price
        if limit is None:
            return False
        if self.triggered:
            return limit > self.last or (limit == self.last and self.rising)
        return not hits_trigger(limit, self.base)


def _base_price(order: Order, bar: Bar, rule: ShortRule) -> float | None:
    if order.short_rule and not rule.allows(order):
        return None
    if order.order_type == "market":
        return bar.open
    limit = order.limit_price
    if limit is None:
        raise ValueError("指値注文には指値が必要です")
    if order.side == "buy":
        return min(bar.open, limit) if bar.low <= limit else None
    return max(bar.open, limit) if bar.high >= limit else None


def fill(
    orders: Sequence[Order], bars: Iterable[Bar], prev_close: float,
    participation_rate: float = 0.10, slippage_bps: float = 5, lot: int = 100, triggered: bool = False,
) -> list[Fill]:
    if not orders:
        return []
    direction = 1 if orders[0].side == "buy" else -1
    factor = 1 + direction * slippage_bps / 10000
    rate = Decimal(str(participation_rate))
    remaining = [order.qty for order in orders]
    carry = [Decimal(0)] * len(orders)
    fills = []
    following = ShortRule(prev_close, prev_close, triggered)
    for bar in sorted(bars, key=lambda b: b.time):
        if bar.volume <= 0:
            continue
        rule, following = following.step(bar)
        if (bar.low == bar.high and at_limit(prev_close, bar.close)
                and direction * (bar.close - prev_close) > 0):
            continue
        capacity = rate * bar.volume
        for i, order in enumerate(orders):
            if not capacity:
                break
            if not remaining[i] or bar.time < order.start_at:
                continue
            base = _base_price(order, bar, rule)
            if base is None:
                continue
            allocated = min(capacity, remaining[i] - carry[i])
            capacity -= allocated
            carry[i] += allocated
            qty = remaining[i] if carry[i] == remaining[i] else int(carry[i]) // lot * lot
            if qty:
                fills.append(Fill(order.order_id, bar.time, qty, base, base * factor))
                remaining[i] -= qty
                carry[i] -= qty
    return fills
