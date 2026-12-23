from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, fields
from datetime import date, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Connection

from app.paper_trade import margin
from app.paper_trade.calendar import previous_session
from app.paper_trade.db import OPEN_ORDER_STATES, Account, CashEntry, DailyNav, MarginLot, Order, Position
from app.paper_trade.market import Market

LOT_COLUMNS = [getattr(MarginLot, f.name) for f in fields(margin.Lot)]


def cash(conn: Connection, account_id: str) -> int:
    return int(conn.execute(select(func.coalesce(func.sum(CashEntry.amount), 0))
                            .where(CashEntry.account_id == account_id)).scalar_one())


def positions(conn: Connection, account_id: str) -> dict[str, int]:
    return dict(conn.execute(select(Position.code, Position.qty).where(Position.account_id == account_id)).all())


def open_qty(conn: Connection, account_id: str, side: str, code: str | None = None, trade_type: str = "cash") -> dict[str, int]:
    query = (select(Order.code, func.sum(Order.qty - Order.filled_qty))
             .where(Order.account_id == account_id, Order.trade_type == trade_type, Order.side == side,
                    Order.status.in_(OPEN_ORDER_STATES))
             .group_by(Order.code))
    if code is not None:
        query = query.where(Order.code == code)
    return {c: int(q) for c, q in conn.execute(query)}


def lots(conn: Connection, account_id: str, code: str | None = None, trade_type: str | None = None) -> list[margin.Lot]:
    query = select(*LOT_COLUMNS).where(MarginLot.account_id == account_id).order_by(MarginLot.opened_date, MarginLot.lot_id)
    if code is not None:
        query = query.where(MarginLot.code == code)
    if trade_type is not None:
        query = query.where(MarginLot.trade_type == trade_type)
    return [margin.Lot(*row) for row in conn.execute(query)]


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


def _settled_through(conn: Connection, account_id: str) -> date:
    last = conn.execute(select(func.max(DailyNav.date)).where(DailyNav.account_id == account_id)).scalar()
    if last is not None:
        return last
    return conn.execute(select(Account.opened_date).where(Account.account_id == account_id)).scalar_one() - timedelta(days=1)


def collateral_at_close(conn: Connection, market: Market, account_id: str, day: date) -> margin.Collateral:
    held, open_lots = positions(conn, account_id), lots(conn, account_id)
    codes = sorted(set(held) | {lot.code for lot in open_lots})
    closes = {code: market.mark(code, day + timedelta(days=1), day) for code in codes}
    return margin.collateral(cash(conn, account_id), [(qty, closes[code]) for code, qty in held.items()], open_lots, closes, day)


def collateral(conn: Connection, market: Market, account_id: str, session: date,
               selling: Mapping[str, int] | None = None) -> margin.Collateral:
    held, open_lots = Counter(positions(conn, account_id)), lots(conn, account_id)
    held.subtract(open_qty(conn, account_id, "sell"))
    held.subtract(selling or {})
    settled = _settled_through(conn, account_id)
    closes = {code: market.mark(code, session, settled) for code in sorted(set(held) | {lot.code for lot in open_lots})}
    return margin.collateral(cash(conn, account_id), [(qty, closes[code]) for code, qty in held.items()], open_lots, closes,
                             previous_session(session), *reservations(conn, account_id))
