from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, delete, func, insert, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection

from app.paper_trade import fill, margin, tax
from app.paper_trade.calendar import previous_session
from app.paper_trade.db import (
    DELIVER,
    OPEN_ORDER_STATES,
    Account,
    CashEntry,
    DailyNav,
    Delivery,
    Fill,
    MarginLot,
    Order,
    Position,
    TaxYear,
)
from app.paper_trade.market import Market
from app.paper_trade.schedule import JST

OPEN_AT, CLOSE_AT = time(9), time(15, 30)
LOT_COLUMNS = [getattr(MarginLot, f.name) for f in fields(margin.Lot)]
UNDELIVERED_COLUMNS = [getattr(Delivery, f.name) for f in fields(margin.Undelivered)]
LEAVES_HOLDING = or_(and_(Order.trade_type == "cash", Order.side == "sell"),
                     and_(Order.order_type == DELIVER, Order.trade_type == "margin_short"))


@dataclass(frozen=True)
class Room:
    closable: int = 0
    deliverable: int = 0


def cash(conn: Connection, account_id: str) -> int:
    return int(conn.execute(select(func.coalesce(func.sum(CashEntry.amount), 0))
                            .where(CashEntry.account_id == account_id)).scalar_one())


def positions(conn: Connection, account_id: str) -> dict[str, int]:
    return dict(conn.execute(select(Position.code, Position.qty).where(Position.account_id == account_id)).all())


def holding(conn: Connection, account_id: str, code: str) -> tuple[tax.Lot, date | None]:
    row = conn.execute(select(Position.qty, Position.avg_cost, Position.opened_date)
                       .where(Position.account_id == account_id, Position.code == code)).first()
    return (tax.Lot(), None) if row is None else (tax.Lot(row.qty, Decimal(row.avg_cost)), row.opened_date)


def store_holding(conn: Connection, account_id: str, code: str, lot: tax.Lot, opened: date) -> None:
    conn.execute(delete(Position).where(Position.account_id == account_id, Position.code == code))
    if lot.qty:
        conn.execute(insert(Position).values(account_id=account_id, code=code, qty=lot.qty, avg_cost=int(lot.avg_cost),
                                             opened_date=opened))


def _waiting(conn: Connection, account_id: str, orders: ColumnElement[bool], code: str | None) -> dict[str, int]:
    query = (select(Order.code, func.sum(Order.qty - Order.filled_qty))
             .where(Order.account_id == account_id, orders, Order.status.in_(OPEN_ORDER_STATES))
             .group_by(Order.code))
    if code is not None:
        query = query.where(Order.code == code)
    return {c: int(q) for c, q in conn.execute(query)}


def open_qty(conn: Connection, account_id: str, side: str, code: str | None = None, trade_type: str = "cash") -> dict[str, int]:
    return _waiting(conn, account_id, and_(Order.trade_type == trade_type, Order.side == side, Order.order_type != DELIVER), code)


def leaving(conn: Connection, account_id: str, code: str | None = None) -> dict[str, int]:
    return _waiting(conn, account_id, LEAVES_HOLDING, code)


def delivering(conn: Connection, account_id: str) -> dict[int, list[int]]:
    out: dict[int, list[int]] = defaultdict(list)
    for lot_id, qty in conn.execute(select(Order.lot_id, Order.qty).where(
            Order.account_id == account_id, Order.order_type == DELIVER, Order.status.in_(OPEN_ORDER_STATES)).order_by(Order.order_id)):
        out[lot_id].append(qty)
    return out


def lots(conn: Connection, account_id: str, code: str | None = None, trade_type: str | None = None) -> list[margin.Lot]:
    query = select(*LOT_COLUMNS).where(MarginLot.account_id == account_id).order_by(MarginLot.opened_date, MarginLot.lot_id)
    if code is not None:
        query = query.where(MarginLot.code == code)
    if trade_type is not None:
        query = query.where(MarginLot.trade_type == trade_type)
    return [margin.Lot(*row) for row in conn.execute(query)]


def rooms(conn: Connection, account_id: str, held: Sequence[margin.Lot]) -> dict[int, Room]:
    taken = delivering(conn, account_id)
    groups: dict[tuple[str, str], list[margin.Lot]] = defaultdict(list)
    for lot in held:
        if left := lot.qty - sum(taken.get(lot.lot_id, ())):
            groups[lot.code, lot.trade_type].append(replace(lot, qty=left))
    out = {lot.lot_id: Room() for lot in held}
    for (code, trade_type), group in groups.items():
        closing = open_qty(conn, account_id, margin.CLOSE_SIDE[trade_type], code, trade_type).get(code, 0)
        _, free = margin.take(group, min(closing, sum(lot.qty for lot in group)))
        before = {lot.lot_id: lot.qty for lot in group}
        out |= {lot.lot_id: Room(lot.qty, lot.qty if lot.qty == before[lot.lot_id] else 0) for lot in free}
    return out


def undelivered(conn: Connection, account_id: str, day: date) -> list[margin.Undelivered]:
    query = select(*UNDELIVERED_COLUMNS).where(Delivery.account_id == account_id, Delivery.settles_on > day).order_by(Delivery.order_id)
    return [margin.Undelivered(*row) for row in conn.execute(query)]


def post(conn: Connection, account_id: str, booked_at: datetime, kind: str, amount: int, code: str | None = None,
         order_id: int | None = None, note: str | None = None, trade_type: str = "cash") -> None:
    if amount:
        conn.execute(insert(CashEntry).values(account_id=account_id, booked_at=booked_at, kind=kind, amount=amount, code=code,
                                              trade_type=trade_type if code else None, order_id=order_id, note=note))


def settle_tax(conn: Connection, account_id: str, booked_at: datetime, realized: int = 0, dividends: int = 0,
               code: str | None = None, order_id: int | None = None, trade_type: str = "cash") -> None:
    year = booked_at.year
    row = conn.execute(select(TaxYear.realized, TaxYear.dividends, TaxYear.withheld)
                       .where(TaxYear.account_id == account_id, TaxYear.year == year)).first()
    after, refund = tax.settle(tax.TaxYear(year, *row) if row else tax.TaxYear(year), realized, dividends)
    values = {"realized": after.realized, "dividends": after.dividends, "withheld": after.withheld}
    conn.execute(sqlite_insert(TaxYear).values(account_id=account_id, year=year, **values)
                 .on_conflict_do_update(index_elements=["account_id", "year"], set_=values))
    post(conn, account_id, booked_at, "tax_refund" if refund > 0 else "tax_withheld", refund, code, order_id,
         f"{year} 年の特定口座の損益通算", trade_type)


def record_fills(conn: Connection, order, fills: Sequence[fill.Fill], booked: datetime, reason: str | None = None) -> None:
    for f in fills:
        conn.execute(insert(Fill).values(order_id=order.order_id, bar_time=f.time.astimezone(JST).replace(tzinfo=None), qty=f.qty,
                                         base_price=f.base_price, price=f.price))
    filled = sum(f.qty for f in fills)
    conn.execute(update(Order).where(Order.order_id == order.order_id).values(
        filled_qty=filled, avg_fill_price=sum(f.price * f.qty for f in fills) / filled,
        status="filled" if filled == order.qty else "expired", closed_at=booked, closed_reason=reason,
    ))


def end_orders(conn: Connection, orders: ColumnElement[bool], status: str, closed_at: datetime, reason: str) -> int:
    ended = conn.execute(select(Order.order_id, Order.received_at).where(orders, Order.status.in_(OPEN_ORDER_STATES))).all()
    for order_id, received_at in ended:
        conn.execute(update(Order).where(Order.order_id == order_id).values(
            status=status, closed_at=max(closed_at, received_at), closed_reason=reason))
    return len(ended)


def save_lot(conn: Connection, lot: margin.Lot) -> None:
    conn.execute(update(MarginLot).where(MarginLot.lot_id == lot.lot_id).values(**asdict(lot)))


def drop_lot(conn: Connection, lot: margin.Lot) -> None:
    conn.execute(delete(MarginLot).where(MarginLot.lot_id == lot.lot_id))


def reservations(conn: Connection, account_id: str) -> tuple[int, int, int]:
    columns = (Order.reserved_cash, Order.reserved_margin, Order.reserved_margin_cash)
    return tuple(conn.execute(select(*(func.coalesce(func.sum(c), 0) for c in columns)).where(
        Order.account_id == account_id, Order.status.in_(OPEN_ORDER_STATES))).one())


def margin_called(conn: Connection, account_id: str, before: date = date.max) -> bool:
    return bool(conn.execute(select(DailyNav.margin_call).where(DailyNav.account_id == account_id, DailyNav.date < before)
                             .order_by(DailyNav.date.desc()).limit(1)).scalar_one_or_none())


def last_settled(conn: Connection, account_id: str) -> date | None:
    return conn.execute(select(func.max(DailyNav.date)).where(DailyNav.account_id == account_id)).scalar()


def marks(conn: Connection, market: Market, account_id: str, codes: Iterable[str], session: date) -> dict[str, float]:
    settled = last_settled(conn, account_id)
    if settled is None:
        settled = conn.execute(select(Account.opened_date).where(Account.account_id == account_id)).scalar_one() - timedelta(days=1)
    return {code: market.mark(code, session, settled) for code in sorted(codes)}


def collateral_at_close(conn: Connection, market: Market, account_id: str, day: date) -> margin.Collateral:
    held, open_lots, after = positions(conn, account_id), lots(conn, account_id), day + timedelta(days=1)
    closes = {code: market.mark(code, after, day) for code in sorted(set(held) | {lot.code for lot in open_lots})}
    return margin.collateral(cash(conn, account_id), [(qty, closes[code]) for code, qty in held.items()], open_lots, closes, day,
                             undelivered=[(d, market.mark(d.code, after, d.delivered_on)) for d in undelivered(conn, account_id, day)])


def collateral(conn: Connection, market: Market, account_id: str, session: date, moving: Mapping[str, int] | None = None,
               remaining: Sequence[margin.Lot] | None = None) -> margin.Collateral:
    held = Counter(positions(conn, account_id))
    held.subtract(leaving(conn, account_id))
    held.update(moving or {})
    open_lots = lots(conn, account_id) if remaining is None else remaining
    waiting = undelivered(conn, account_id, session) if remaining is None else []
    closes = marks(conn, market, account_id, set(held) | {lot.code for lot in open_lots}, session)
    return margin.collateral(cash(conn, account_id), [(qty, closes[code]) for code, qty in held.items()], open_lots, closes,
                             previous_session(session), *reservations(conn, account_id),
                             undelivered=[(d, market.mark(d.code, session, d.delivered_on)) for d in waiting])
