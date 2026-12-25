from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from fractions import Fraction

from sqlalchemy import insert, or_, select, update
from sqlalchemy.engine import Connection

from app.paper_trade import book, corporate, fill, margin
from app.paper_trade.book import CLOSE_AT, OPEN_AT
from app.paper_trade.db import DELIVER, MARGIN_TRADES, OPEN_ORDER_STATES, CorporateAction, MarginLot, Order
from app.paper_trade.margin import LEGS, Lot
from app.paper_trade.market import DayPrice, Market
from app.paper_trade.orders import LOT, Rejected

ALERT = "WARNING paper_trade"

Log = Callable[[str], None]


def _exact_price(f: fill.Fill, side: str, slippage_bps: float) -> Fraction:
    cost = margin.exact(slippage_bps) / 10_000
    return margin.exact(f.base_price) * (1 + cost if side == "buy" else 1 - cost)


def post_closing(conn: Connection, account_id: str, booked: datetime, kind: str, closing: margin.Closing, lot: Lot,
                 order_id: int | None = None, note: str | None = None) -> None:
    carry_kind, _ = margin.CARRY[lot.trade_type]
    for name, amount in ((kind, closing.difference), (carry_kind, -closing.carry), ("lending_premium", closing.premium)):
        book.post(conn, account_id, booked, name, amount, lot.code, order_id, note, lot.trade_type)


def _settle(conn: Connection, account_id: str, lots: Sequence[Lot], value: Fraction, day: date, booked: datetime,
            order_id: int | None = None, note: str | None = None) -> margin.Closing:
    closing = margin.close(lots, value, day)
    post_closing(conn, account_id, booked, "margin_settlement", closing, lots[0], order_id, note)
    book.settle_tax(conn, account_id, booked, realized=closing.realized, code=lots[0].code, order_id=order_id,
                    trade_type=lots[0].trade_type)
    return closing


def keep_lots(conn: Connection, before: Sequence[Lot], after: Sequence[Lot]) -> None:
    kept = {lot.lot_id: lot for lot in after}
    for lot in before:
        if lot.lot_id not in kept:
            book.drop_lot(conn, lot)
        elif kept[lot.lot_id] != lot:
            book.save_lot(conn, kept[lot.lot_id])


def _average(lots: Sequence[Lot]) -> int:
    qty = sum(lot.qty for lot in lots)
    return math.ceil(Fraction(sum(lot.entry_value for lot in lots), qty)) if qty else 0


def _share_units(conn: Connection, account_id: str, lot: Lot, app_date: date) -> Fraction:
    factors = conn.execute(select(CorporateAction.adj_factor).where(
        CorporateAction.account_id == account_id, CorporateAction.code == lot.code, CorporateAction.trade_type == lot.trade_type,
        CorporateAction.effective_date > app_date, CorporateAction.qty_before != CorporateAction.qty_after,
        CorporateAction.adj_factor.is_not(None))).scalars()
    return math.prod((corporate.split_ratio(f) for f in factors), start=Fraction(1))


def accrue_premiums(conn: Connection, market: Market, account_id: str, day: date, days: Sequence[date], log: Log) -> None:
    lots = book.lots(conn, account_id)
    if not lots:
        return
    waiting = {lot.lot_id: lot.premium_through + timedelta(days=1) if lot.premium_through else lot.opened_date for lot in lots}
    app_dates = [d for d in days if min(waiting.values()) <= d < day]
    fees = {d: market.lending_fees(d) for d in app_dates}
    published = max((d for d, table in fees.items() if table is not None), default=date.min)
    missing: dict[date, set[str]] = defaultdict(set)
    for lot in lots:
        accrued = lot
        for app_date in app_dates:
            if app_date < waiting[lot.lot_id]:
                continue
            table = fees[app_date]
            if table is None:
                missing[app_date].add(lot.code)
                if app_date > published:
                    break
                accrued = replace(accrued, premium_through=app_date)
                continue
            accrued = margin.accrue(accrued, app_date, table.get(lot.code, 0.0), _share_units(conn, account_id, lot, app_date))
        if accrued != lot:
            book.save_lot(conn, accrued)
    for app_date, codes in sorted(missing.items()):
        fate = "次の精算で表があれば積む" if app_date > published else "後の申込日の表が先に入ったので、この日の分は積まずに進む"
        log(f"{ALERT} lending_fee account={account_id} day={day} app_date={app_date} codes={','.join(sorted(codes))} "
            f"品貸料の表が無い。{fate}")


def split_lots(conn: Connection, market: Market, account_id: str, code: str, day: date, price: DayPrice, kind: str) -> bool:
    changed = False
    for trade_type in MARGIN_TRADES:
        lots = [lot for lot in book.lots(conn, account_id, code, trade_type) if lot.opened_date < day]
        done = conn.execute(select(CorporateAction.action_id).where(
            CorporateAction.account_id == account_id, CorporateAction.code == code, CorporateAction.trade_type == trade_type,
            CorporateAction.effective_date == day, CorporateAction.kind == kind)).first()
        if not lots or done is not None:
            continue
        changed = True
        cum = market.last_close(code, day)
        results = [margin.split(lot, price.adj_factor, cum[1] if cum else 0.0) for lot in lots]
        after = [lot for lot, _, _ in results if lot is not None]
        parts = [part for _, part, _ in results if part is not None]
        fraction = sum((f for _, _, f in results), Fraction(0))
        keep_lots(conn, lots, after)
        rights = sum(lot.entry_value for lot in lots) - sum(lot.entry_value for lot in (*after, *parts))
        note = f"端数 {float(fraction):g} 株" if parts else f"権利処理で約定代金を {rights:,} 円減らす" if rights else None
        conn.execute(insert(CorporateAction).values(
            account_id=account_id, code=code, trade_type=trade_type, kind=kind, effective_date=day, adj_factor=price.adj_factor,
            qty_before=sum(lot.qty for lot in lots), qty_after=sum(lot.qty for lot in after), avg_cost_before=_average(lots),
            avg_cost_after=_average(after), note=note, applied_at=datetime.combine(day, OPEN_AT)))
        if parts:
            close = price.close if price.close is not None else market.prev_close(code, day)
            _settle(conn, account_id, parts, margin.exact(close) * fraction, day, datetime.combine(day, CLOSE_AT),
                    note=f"端数 {float(fraction):g} 株 × {close}")
    _resize_forced(conn, account_id, code, day)
    return changed


def _resize_forced(conn: Connection, account_id: str, code: str, day: date) -> None:
    forced = conn.execute(select(Order).where(
        Order.account_id == account_id, Order.code == code, Order.session_date == day, Order.origin != "agent",
        Order.status.in_(OPEN_ORDER_STATES))).all()
    for order in forced:
        qty = sum(lot.qty for lot in book.lots(conn, account_id, code, order.trade_type)
                  if order.origin == "margin_call" or lot.due_date <= day)
        if qty:
            conn.execute(update(Order).where(Order.order_id == order.order_id).values(qty=qty))
        else:
            book.end_orders(conn, Order.order_id == order.order_id, "expired", datetime.combine(day, OPEN_AT), "併合の端数の清算で建玉が無くなった")


@dataclass(frozen=True)
class Screened:
    orders: list
    terms: Mapping[int, margin.Terms]
    short_rule: bool


def _terms(market: Market, order, day: date, short_rule: bool) -> margin.Terms:
    if short_rule and order.order_type == "market":
        raise margin.Barred("この日のこの銘柄の空売りが合計 51 単元以上になり、成行は約定させない")
    return margin.opening_terms(LEGS[order.trade_type, order.side], market.margin_type(order.code, day), market.alert(order.code, day))


def opens_lot(order) -> bool:
    return order.trade_type != "cash" and LEGS[order.trade_type, order.side].opens


def screen(conn: Connection, market: Market, orders: Sequence, day: date) -> Screened:
    kept, terms = [], {}
    short_rule = sum(o.qty for o in orders if opens_lot(o) and o.trade_type == "margin_short") >= fill.SHORT_RULE_QTY
    for order in orders:
        if opens_lot(order):
            try:
                terms[order.order_id] = _terms(market, order, day, short_rule)
            except margin.Barred as exc:
                book.end_orders(conn, Order.order_id == order.order_id, "expired", datetime.combine(day, CLOSE_AT), str(exc))
                continue
        kept.append(order)
    return Screened(kept, terms, short_rule)


def free_cash(conn: Connection, account_id: str, day: date) -> int:
    reserved_cash, _, reserved_margin_cash = book.reservations(conn, account_id)
    held = margin.Collateral(cash=book.cash(conn, account_id), reserved_cash=reserved_cash, reserved_margin_cash=reserved_margin_cash,
                             required_cash=sum(b.required_cash for b in (*book.lots(conn, account_id), *book.undelivered(conn, account_id, day))))
    return max(0, held.cash_power)


def _short_of_margin(market: Market, order, wanted: Fraction, terms: margin.Terms, day: date) -> str:
    reserved_rate, price, causes = margin.exact(order.margin_rate), market.day(order.code, day), []
    if terms.rate > reserved_rate:
        causes.append(f"保証金率が発注時の {order.margin_rate:.0%} から {float(terms.rate):.0%} に上がり、")
    if price is not None and price.split_kind == "consolidation" and wanted * reserved_rate > order.reserved_margin:
        causes.append(f"{day} が併合の権利落ち日で、併合前の終値で決めた拘束が足りず、")
    return "".join(causes)


def open_lot(conn: Connection, market: Market, account, order, fills: Sequence[fill.Fill], terms: margin.Terms, day: date,
             spare_cash: int) -> tuple[int, int]:
    budget = margin.opening_budget(terms, order.reserved_margin, order.reserved_margin_cash + spare_cash)
    kept, value = [], Fraction(0)
    for f in fills:
        price = _exact_price(f, order.side, account.slippage_bps)
        qty = min(f.qty, math.floor((budget - value) / price) // LOT * LOT)
        if qty:
            kept.append(replace(f, qty=qty))
            value += price * qty
        if qty < f.qty:
            break
    qty, booked, reason = sum(f.qty for f in kept), datetime.combine(day, CLOSE_AT), None
    if qty < sum(f.qty for f in fills):
        wanted = sum((_exact_price(f, order.side, account.slippage_bps) * f.qty for f in fills), Fraction(0))
        reason = f"{_short_of_margin(market, order, wanted, terms, day)}拘束した保証金で建てられる {qty} 株に減らした"
    if not kept:
        book.end_orders(conn, Order.order_id == order.order_id, "expired", booked, reason)
        return 0, 0
    book.record_fills(conn, order, kept, booked, reason)
    entry = margin.rounded(value, order.side == "buy")
    required_cash = margin.required(entry, terms.cash_rate)
    conn.execute(insert(MarginLot).values(
        account_id=account.account_id, code=order.code, trade_type=order.trade_type, order_id=order.order_id, opened_date=day,
        due_date=margin.due_date(day), qty=qty, entry_value=entry, required_margin=margin.required(entry, terms.rate),
        required_cash=required_cash))
    return len(kept), max(0, required_cash - order.reserved_margin_cash)


def warn_unaccrued(account_id: str, day: date, order, closed: Sequence[Lot], last_app_date: date, log: Log) -> None:
    if any((lot.premium_through or date.min) < last_app_date for lot in closed):
        log(f"{ALERT} lending_fee account={account_id} day={day} order={order.order_id} code={order.code} "
            f"返済した建玉に、表が無くて積んでいない品貸料が残っている（後から積まない）")


def close_lots(conn: Connection, account, order, fills: Sequence[fill.Fill], day: date, last_app_date: date, log: Log) -> int:
    lots = [lot for lot in book.lots(conn, account.account_id, order.code, order.trade_type) if lot.opened_date < day]
    left, kept, value = sum(lot.qty for lot in lots), [], Fraction(0)
    for f in fills:
        qty = min(f.qty, left)
        if not qty:
            break
        kept.append(replace(f, qty=qty))
        value += _exact_price(f, order.side, account.slippage_bps) * qty
        left -= qty
    if not kept:
        return 0
    booked = datetime.combine(day, CLOSE_AT)
    book.record_fills(conn, order, kept, booked)
    taken, rest = margin.take(lots, sum(f.qty for f in kept))
    keep_lots(conn, lots, rest)
    _settle(conn, account.account_id, taken, value, day, booked, order.order_id)
    warn_unaccrued(account.account_id, day, order, taken, last_app_date, log)
    return len(kept)


def force_closes(conn: Connection, account_id: str, day: date, session: date, called: bool, ratio: float | None, log: Log) -> None:
    lots, at = book.lots(conn, account_id), datetime.combine(day, CLOSE_AT)
    mine = (Order.account_id == account_id) & (Order.origin == "agent") & (Order.session_date > day)
    if called:
        shown = "計算できない" if ratio is None else f"{ratio:.2%}"
        origin, reason = "margin_call", f"追証（{day} の大引けの維持率 {shown}）で全部の建玉を返済する"
        log(f"{ALERT} margin_call account={account_id} day={day} ratio={ratio} {session} の寄付きで全部の建玉を返済する")
        opening = or_(*((Order.trade_type == t) & (Order.side == s) for (t, s), leg in LEGS.items() if leg.opens))
        book.end_orders(conn, mine & opening, "cancelled", at, "追証が出たので取り消した")
    else:
        origin, reason = "due", f"弁済期限 {session} までの建玉を返済する"
        mine &= Order.order_type != DELIVER
        lots = [lot for lot in lots if lot.due_date <= session]
    wanted: dict[tuple[str, str], int] = defaultdict(int)
    for lot in lots:
        wanted[lot.code, lot.trade_type] += lot.qty
    for (code, trade_type), qty in sorted(wanted.items()):
        side = margin.CLOSE_SIDE[trade_type]
        same = (Order.code == code) & (Order.trade_type == trade_type) & (Order.side == side)
        standing = conn.execute(select(Order.qty).where(
            Order.account_id == account_id, Order.origin != "agent", Order.session_date == session, same,
            Order.status.in_(OPEN_ORDER_STATES))).scalars()
        if qty <= sum(standing):
            continue
        book.end_orders(conn, mine & same, "cancelled", at, f"強制決済と同じ建玉の返済なので取り消した（{reason}）")
        conn.execute(insert(Order).values(
            account_id=account_id, code=code, trade_type=trade_type, side=side, order_type="market", qty=qty, reason=reason,
            received_at=at, session_date=session, start_at=datetime.combine(session, OPEN_AT), origin=origin))
        if origin == "due":
            log(f"paper_trade due account={account_id} code={code} trade_type={trade_type} qty={qty} session={session}")


def liquidate(conn: Connection, account_id: str, code: str, trade_type: str, price: float, day: date, note: str,
              booked: datetime) -> dict:
    lots = book.lots(conn, account_id, code, trade_type)
    if not lots:
        raise Rejected(f"{account_id} は {code} の建玉（{trade_type}）を持っていない")
    if day < lots[-1].opened_date:
        raise Rejected(f"清算日 {day} が建日 {lots[-1].opened_date} より前")
    qty = sum(lot.qty for lot in lots)
    side = margin.CLOSE_SIDE[trade_type]
    closes = (Order.account_id == account_id) & (Order.code == code) & (Order.trade_type == trade_type) & (Order.side == side)
    cancelled = book.end_orders(conn, closes, "cancelled", booked, f"強制清算で建玉が無くなった（{note}）")
    keep_lots(conn, lots, [])
    conn.execute(insert(CorporateAction).values(
        account_id=account_id, code=code, trade_type=trade_type, kind="liquidation", effective_date=day, price=price, qty_before=qty,
        qty_after=0, avg_cost_before=_average(lots), avg_cost_after=0, note=note, applied_at=booked))
    closing = _settle(conn, account_id, lots, margin.exact(price) * qty, day, booked, note=note)
    return {"account_id": account_id, "code": code, "trade_type": trade_type, "qty": qty, "price": price,
            "difference": closing.difference, "costs": closing.costs, "realized": closing.realized, "cancelled_closes": cancelled}
