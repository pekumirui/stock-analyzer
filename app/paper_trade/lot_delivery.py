from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, time

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection, Engine

from app.paper_trade import book, margin, tax
from app.paper_trade.book import CLOSE_AT
from app.paper_trade.calendar import previous_session
from app.paper_trade.db import DELIVER, OPEN_ORDER_STATES, Delivery, Order
from app.paper_trade.margin import Lot
from app.paper_trade.margin_settlement import ALERT, Log, keep_lots, post_closing, warn_unaccrued
from app.paper_trade.market import GenbikiStops, Market
from app.paper_trade.orders import LOT, Rejected, lock_for_order, naive, require_qty_and_reason, window_at
from app.paper_trade.schedule import Window, delivery_schedule

NAMES = {"margin_long": "現引き", "margin_short": "現渡し"}
LEDGER_KINDS = {"margin_long": "take_delivery", "margin_short": "make_delivery"}
AFTERNOON = time(12, 30)


def _stopped(stops: GenbikiStops | None, lot: Lot, session: date, received_at: datetime) -> str | None:
    if lot.trade_type != "margin_long" or previous_session(lot.due_date) == session:
        return None
    if stops is None:
        return "日証金の申込停止の一覧がまだ無く、現引きが止まっているか分からない"
    stop = stops.by_code.get(lot.code)
    if stop is None or (stop.afternoon and stop.effective_on == session and received_at < datetime.combine(session, AFTERNOON)):
        return None
    return f"日証金の申込停止（{stop.effective_on} から）で、現引きが止まっている"


def _refused(lot: Lot, called: bool, stops: GenbikiStops | None, session: date, received_at: datetime) -> str | None:
    if called and lot.trade_type == "margin_long":
        return "追証が出ているので、現引きはできない"
    if lot.due_date <= session:
        return f"弁済期限 {lot.due_date} の前の営業日までしか{NAMES[lot.trade_type]}できない"
    return _stopped(stops, lot, session, received_at)


def _stops(market: Market, trade_types: Collection[str], session: date) -> GenbikiStops | None:
    return market.genbiki_stops(session) if "margin_long" in trade_types else None


def _window(market: Market, now: datetime) -> Window:
    return window_at(market, now, delivery_schedule)


def _free_shares(conn: Connection, account_id: str, code: str) -> int:
    return book.positions(conn, account_id).get(code, 0) - book.leaving(conn, account_id, code).get(code, 0)


def deliverable(conn: Connection, market: Market, account_id: str, lots: Sequence[Lot], now: datetime) -> dict[int, int]:
    session, called = _window(market, now).session_date, book.margin_called(conn, account_id)
    stops, rooms = _stops(market, {lot.trade_type for lot in lots}, session), book.rooms(conn, account_id, lots)
    out = {}
    for lot in lots:
        room = 0 if _refused(lot, called, stops, session, naive(now)) else rooms[lot.lot_id].deliverable
        out[lot.lot_id] = min(room, _free_shares(conn, account_id, lot.code)) if room and lot.trade_type == "margin_short" else room
    return out


def _after_waiting(conn: Connection, account_id: str, lots: Sequence[Lot]) -> tuple[list[Lot], dict[int, Lot]]:
    waiting, exchanged, left = book.delivering(conn, account_id), [], {}
    for lot in lots:
        queued = [lot]
        for qty in waiting.get(lot.lot_id, ()):
            part, queued = margin.take(queued, qty)
            exchanged += part
        if queued:
            [left[lot.lot_id]] = queued
    return exchanged, left


def _dearest(lot: Lot, queued: Lot, qty: int) -> Lot:
    [last], _ = margin.take([queued], qty)
    [first], _ = margin.take([lot], qty)
    return replace(last, premium=first.premium)


def _check_power(conn: Connection, market: Market, account_id: str, exchanged: Sequence[Lot], left: Mapping[int, Lot], lot: Lot, qty: int,
                 cost: int, session: date) -> None:
    _, rest = margin.take([left[lot.lot_id]], qty)
    remaining = [other for lot_id, other in left.items() if lot_id != lot.lot_id] + rest
    moving = Counter()
    for part in exchanged:
        if part.trade_type == "margin_long":
            moving[part.code] += part.qty
    before = book.collateral(conn, market, account_id, session, moving, remaining)
    moving[lot.code] += lot.direction * qty
    after = book.collateral(conn, market, account_id, session, moving, remaining)
    usable = after.cash_power - max(0, margin.MINIMUM_DEPOSIT - before.substitute)
    if lot.trade_type == "margin_long" and usable < cost:
        raise Rejected(f"現引きの代金が足りない: 精算金額 {cost:,} 円 > 使える現金 {usable:,} 円")
    receivable = sum(margin.exchange(part, session).realized for part in exchanged if part.trade_type == "margin_short")
    needed = margin.required(after.notional, margin.DELIVERY_MARGIN_RATE) + after.reserved_margin - after.reserved_margin_cash
    power = usable - cost + receivable + after.substitute - needed + min(0, after.unrealized) - after.costs
    if power < 0:
        raise Rejected(f"{NAMES[lot.trade_type]}をすると、残りの建玉の保証金が {-power:,} 円足りなくなる")


def deliver(paper: Engine, market: Market, account_id: str, lot_id: int, qty: int, reason: str, now: datetime) -> dict:
    require_qty_and_reason(qty, reason)
    window = _window(market, now)
    session, received_at = window.session_date, naive(now)
    with paper.begin() as conn:
        lock_for_order(conn, account_id, session)
        lots = book.lots(conn, account_id)
        lot = next((lot for lot in lots if lot.lot_id == lot_id), None)
        if lot is None:
            raise Rejected(f"建玉が無い: {lot_id}")
        name = NAMES[lot.trade_type]
        if qty > lot.qty:
            raise Rejected(f"建玉 {lot_id} の株数を超えている: {qty} 株 > {lot.qty} 株")
        if refused := _refused(lot, book.margin_called(conn, account_id), _stops(market, {lot.trade_type}, session), session, received_at):
            raise Rejected(f"{lot.code}: {refused}")
        room = book.rooms(conn, account_id, lots)[lot_id].deliverable
        if qty > room:
            raise Rejected(f"建玉 {lot_id} で{name}できるのは {room} 株（{name}待ちの株は除く。約定待ちの返済は古い建玉から当たり、かかった建玉は{name}できない）: {qty} 株")
        if qty % LOT not in (0, room % LOT):
            raise Rejected(f"{name}は {LOT} 株単位。端数（{room % LOT} 株）はその株数を含めて出す: {qty}")
        if lot.trade_type == "margin_short" and qty > (free := _free_shares(conn, account_id, lot.code)):
            raise Rejected(f"現渡しに使える現物が足りない: {qty} 株 > {free} 株（保有から、約定待ちの売りと現渡しを引いた数）")
        exchanged, left = _after_waiting(conn, account_id, lots)
        cost = -margin.exchange(_dearest(lot, left[lot_id], qty), session).realized
        _check_power(conn, market, account_id, exchanged, left, lot, qty, cost, session)
        reserved = max(0, cost) if lot.trade_type == "margin_long" else 0
        order_id = conn.execute(insert(Order).values(
            account_id=account_id, code=lot.code, trade_type=lot.trade_type, side=margin.CLOSE_SIDE[lot.trade_type], order_type=DELIVER,
            qty=qty, reason=reason.strip(), received_at=received_at, session_date=session, start_at=naive(window.start_at),
            cancel_until=naive(window.cancel_until) if window.cancel_until else None, lot_id=lot_id, reserved_cash=reserved,
        )).inserted_primary_key[0]
    return {
        "order_id": order_id, "action": name, "lot_id": lot_id, "code": lot.code, "trade_type": lot.trade_type, "qty": qty,
        "cash_change": -cost, "reserved_cash": reserved, "session_date": session.isoformat(),
        "cancel_until": window.cancel_until.isoformat() if window.cancel_until else None,
        "settles_on": margin.delivery(session).isoformat(),
    }


def _exchange(conn: Connection, account_id: str, order, lot: Lot, day: date, booked: datetime) -> Lot:
    [part], rest = margin.take([lot], order.qty)
    keep_lots(conn, [lot], rest)
    closing = margin.exchange(part, day)
    post_closing(conn, account_id, booked, LEDGER_KINDS[lot.trade_type], closing, lot, order.order_id)
    held, opened = book.holding(conn, account_id, lot.code)
    if lot.trade_type == "margin_long":
        after = tax.acquire(held, order.qty, max(0, -closing.realized))
    else:
        after, gain = tax.release(held, order.qty, closing.realized)
        book.settle_tax(conn, account_id, booked, realized=gain, code=lot.code, order_id=order.order_id, trade_type=lot.trade_type)
    book.store_holding(conn, account_id, lot.code, after, opened or day)
    conn.execute(insert(Delivery).values(
        order_id=order.order_id, account_id=account_id, code=lot.code, trade_type=lot.trade_type, qty=part.qty, entry_value=part.entry_value,
        required_margin=part.required_margin, required_cash=part.required_cash, delivered_on=day, settles_on=margin.delivery(day)))
    conn.execute(update(Order).where(Order.order_id == order.order_id).values(
        status="filled", filled_qty=order.qty, avg_fill_price=part.entry_value / part.qty, closed_at=max(booked, order.received_at)))
    return part


def settle(conn: Connection, market: Market, account_id: str, day: date, log: Log) -> None:
    orders = conn.execute(select(Order).where(
        Order.account_id == account_id, Order.session_date == day, Order.order_type == DELIVER, Order.status.in_(OPEN_ORDER_STATES),
    ).order_by(Order.order_id)).all()
    if not orders:
        return
    booked, last_app_date = datetime.combine(day, CLOSE_AT), previous_session(day)
    stops = _stops(market, {order.trade_type for order in orders}, day)
    if stops is not None and stops.listed_on < last_app_date:
        log(f"{ALERT} lending_stops account={account_id} day={day} listed_on={stops.listed_on} "
            f"日証金の申込停止の一覧が前の営業日より古い。この一覧で現引きを判定する")
    for order in orders:
        price = market.day(order.code, day)
        if price is not None and price.split_kind:
            stopped = f"{day} が分割・併合の権利落ち日で、株数の単位が変わる"
        else:
            [lot] = [lot for lot in book.lots(conn, account_id, order.code) if lot.lot_id == order.lot_id]
            stopped = _stopped(stops, lot, day, order.received_at)
        if stopped:
            book.end_orders(conn, Order.order_id == order.order_id, "expired", booked, f"{stopped}ので失効させた")
            continue
        part = _exchange(conn, account_id, order, lot, day, booked)
        warn_unaccrued(account_id, day, order, [part], last_app_date, log)
        log(f"paper_trade delivered account={account_id} code={order.code} trade_type={order.trade_type} qty={order.qty} day={day}")
