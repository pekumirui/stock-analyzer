from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from app.market.price_limit import price_limit
from app.paper_trade.db import (
    OPEN_ORDER_STATES,
    ORDER_TYPES,
    SIDES,
    Account,
    CashEntry,
    Order,
    Position,
)
from app.paper_trade.market import TRADABLE, Market
from app.paper_trade.schedule import JST, schedule

LOT = 100
CODE_RE = re.compile(r"^[0-9][0-9A-Z]{2}[0-9A-Z]0?$")
WASH_SALE = "差金決済の禁止"
HORIZON = timedelta(days=30)


class Rejected(ValueError):
    pass


@dataclass(frozen=True)
class OrderRequest:
    code: str
    side: str
    qty: int
    order_type: str
    limit_price: float | None
    reason: str


def naive(moment: datetime) -> datetime:
    return moment.astimezone(JST).replace(tzinfo=None)


def aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=JST)


def normalize_code(raw: str) -> str:
    code = str(raw or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        raise Rejected(f"銘柄コードは 4 字か 5 字: {raw!r}")
    return code if len(code) == 5 else code + "0"


def lock(conn: Connection, account_id: str) -> Account:
    conn.execute(update(Account).where(Account.account_id == account_id).values(status=Account.status))
    row = conn.execute(select(Account).where(Account.account_id == account_id)).first()
    if row is None:
        raise Rejected(f"口座が無い: {account_id}")
    return row


def cash(conn: Connection, account_id: str) -> int:
    return int(conn.execute(select(func.coalesce(func.sum(CashEntry.amount), 0))
                            .where(CashEntry.account_id == account_id)).scalar_one())


def reserved(conn: Connection, account_id: str) -> int:
    return int(conn.execute(select(func.coalesce(func.sum(Order.reserved_cash), 0))
                            .where(Order.account_id == account_id, Order.side == "buy",
                                   Order.status.in_(OPEN_ORDER_STATES))).scalar_one())


def held(conn: Connection, account_id: str, code: str) -> int:
    qty = conn.execute(select(Position.qty).where(Position.account_id == account_id, Position.code == code,
                                                  Position.trade_type == "cash")).scalar_one_or_none()
    return int(qty or 0)


def open_qty(conn: Connection, account_id: str, side: str, code: str | None = None) -> dict[str, int]:
    query = (select(Order.code, func.sum(Order.qty - Order.filled_qty))
             .where(Order.account_id == account_id, Order.side == side, Order.status.in_(OPEN_ORDER_STATES))
             .group_by(Order.code))
    if code is not None:
        query = query.where(Order.code == code)
    return {c: int(q) for c, q in conn.execute(query)}


def buy_reserve(price: float, qty: int, slippage_bps: float) -> int:
    return math.ceil(Fraction(str(price)) * qty * (1 + Fraction(str(slippage_bps)) / 10_000))


def _validate(req: OrderRequest) -> None:
    if req.side not in SIDES:
        raise Rejected(f"side は {' / '.join(SIDES)}: {req.side!r}")
    if req.order_type not in ORDER_TYPES:
        raise Rejected(f"order_type は {' / '.join(ORDER_TYPES)}: {req.order_type!r}")
    if not isinstance(req.qty, int) or isinstance(req.qty, bool) or req.qty <= 0:
        raise Rejected(f"qty は正の整数: {req.qty!r}")
    if req.order_type == "limit" and not (isinstance(req.limit_price, int | float) and req.limit_price > 0):
        raise Rejected("指値（limit）には正の limit_price が要る")
    if req.order_type == "market" and req.limit_price is not None:
        raise Rejected("成行（market）に limit_price は付けない")
    if not str(req.reason or "").strip():
        raise Rejected("reason（売買の根拠）が要る")


def _check_buy(conn: Connection, account: Account, req: OrderRequest, code: str, basis: float) -> int:
    if req.qty % LOT:
        raise Rejected(f"買いは {LOT} 株単位: {req.qty}")
    price = req.limit_price if req.order_type == "limit" else basis + price_limit(basis)
    need = buy_reserve(price, req.qty, account.slippage_bps)
    power = cash(conn, account.account_id) - reserved(conn, account.account_id)
    if need > power:
        selling = open_qty(conn, account.account_id, "sell")
        hint = f"。売り注文の代金は夜間精算のあとに使える（{WASH_SALE}）" if selling else ""
        raise Rejected(f"買付余力が足りない: 拘束 {need:,} 円 > 余力 {power:,} 円{hint}")
    return need


def _check_sell(conn: Connection, account: Account, req: OrderRequest, code: str) -> None:
    sellable = held(conn, account.account_id, code) - open_qty(conn, account.account_id, "sell", code).get(code, 0)
    if req.qty > sellable:
        buying = open_qty(conn, account.account_id, "buy", code).get(code, 0)
        hint = f"。約定前の買い {buying} 株は夜間精算で保有になってから売れる（{WASH_SALE}）" if buying else ""
        raise Rejected(f"売却可能株数が足りない: {req.qty} 株 > {sellable} 株{hint}")
    if req.qty % LOT not in (0, sellable % LOT):
        raise Rejected(f"売りは {LOT} 株単位。端株（{sellable % LOT} 株）はその株数を含めて売る: {req.qty}")


def place(paper: Engine, market: Market, account_id: str, req: OrderRequest, now: datetime) -> dict:
    _validate(req)
    code = normalize_code(req.code)
    listing = market.listing(code)
    if listing is None or listing.product_category != TRADABLE:
        raise Rejected(f"{code} は対象外（内国株の普通株 product_category {TRADABLE} だけ）")
    window = schedule(now, market.trading_days(now.astimezone(JST).date() + HORIZON))
    last = market.last_close(code, window.session_date)
    if last is None:
        raise Rejected(f"{code} は終値が無いので値幅を決められない")
    with paper.begin() as conn:
        account = lock(conn, account_id)
        if account.status != "active":
            raise Rejected(f"口座 {account_id} は止まっている")
        if window.session_date < account.opened_date:
            raise Rejected(f"対象営業日 {window.session_date} は開設日 {account.opened_date} より前")
        need = _check_buy(conn, account, req, code, last[1]) if req.side == "buy" else 0
        if req.side == "sell":
            _check_sell(conn, account, req, code)
        order_id = conn.execute(insert(Order).values(
            account_id=account_id, code=code, trade_type="cash", side=req.side, order_type=req.order_type, qty=req.qty,
            limit_price=float(req.limit_price) if req.order_type == "limit" else None, reason=req.reason.strip(),
            received_at=naive(now), session_date=window.session_date, start_at=naive(window.start_at),
            cancel_until=naive(window.cancel_until) if window.cancel_until else None, reserved_cash=need,
            status="open", filled_qty=0,
        )).inserted_primary_key[0]
    return {
        "order_id": order_id, "code": code, "name": listing.name, "side": req.side, "qty": req.qty,
        "order_type": req.order_type, "limit_price": req.limit_price, "session_date": window.session_date.isoformat(),
        "start_at": window.start_at.isoformat(), "cancel_until": window.cancel_until.isoformat() if window.cancel_until else None,
        "reserved_cash": need, "last_close": {"date": last[0].isoformat(), "close": last[1]},
    }


def cancel(paper: Engine, account_id: str, order_id: int, now: datetime) -> dict:
    with paper.begin() as conn:
        lock(conn, account_id)
        order = conn.execute(select(Order).where(Order.order_id == order_id, Order.account_id == account_id)).first()
        if order is None:
            raise Rejected(f"注文が無い: {order_id}")
        if order.status not in OPEN_ORDER_STATES:
            raise Rejected(f"注文 {order_id} は {order.status} なので取り消せない")
        if order.cancel_until is None or naive(now) > order.cancel_until:
            limit = order.cancel_until.isoformat() if order.cancel_until else "受付時点で約定待ち"
            raise Rejected(f"注文 {order_id} は取消期限（{limit}）を過ぎた")
        conn.execute(update(Order).where(Order.order_id == order_id).values(status="cancelled", closed_at=naive(now)))
    return {"order_id": order_id, "status": "cancelled", "released_cash": int(order.reserved_cash)}
