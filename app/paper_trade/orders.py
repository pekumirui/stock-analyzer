from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from fractions import Fraction

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from app.market.price_limit import price_limit
from app.paper_trade import book, margin
from app.paper_trade.db import OPEN_ORDER_STATES, SIDES, TRADE_TYPES, TRADED_ORDER_TYPES, Account, Order
from app.paper_trade.fill import SHORT_RULE_QTY
from app.paper_trade.margin import LEGS, Leg
from app.paper_trade.market import TRADABLE, Market
from app.paper_trade.schedule import JST, Window, schedule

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
    trade_type: str = "cash"

    @property
    def leg(self) -> Leg:
        return LEGS[self.trade_type, self.side]


@dataclass(frozen=True)
class Ticket:
    req: OrderRequest
    code: str
    session: date
    basis: float

    @property
    def stop_high(self) -> float:
        return self.basis + price_limit(self.basis)


@dataclass(frozen=True)
class Reserve:
    reserved_cash: int = 0
    reserved_margin: int = 0
    reserved_margin_cash: int = 0
    margin_rate: float | None = None


def naive(moment: datetime) -> datetime:
    return moment.astimezone(JST).replace(tzinfo=None)


def aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=JST)


def normalize_code(raw: str) -> str:
    code = str(raw or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        raise Rejected(f"銘柄コードは 4 字か 5 字: {raw!r}")
    return code if len(code) == 5 else code + "0"


def window_at(market: Market, now: datetime, clock: Callable[[datetime, Sequence[date]], Window] = schedule) -> Window:
    return clock(now, market.trading_days(now.astimezone(JST).date() + HORIZON))


def lock(conn: Connection, account_id: str) -> Account:
    conn.execute(update(Account).where(Account.account_id == account_id).values(status=Account.status))
    row = conn.execute(select(Account).where(Account.account_id == account_id)).first()
    if row is None:
        raise Rejected(f"口座が無い: {account_id}")
    return row


def lock_for_order(conn: Connection, account_id: str, session: date) -> Account:
    account = lock(conn, account_id)
    if account.status != "active":
        raise Rejected(f"口座 {account_id} は止まっている")
    if session < account.opened_date:
        raise Rejected(f"対象営業日 {session} は開設日 {account.opened_date} より前")
    return account


def require_qty_and_reason(qty: object, reason: object) -> None:
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        raise Rejected(f"qty は正の整数: {qty!r}")
    if not str(reason or "").strip():
        raise Rejected("reason（売買の根拠）が要る")


def buy_reserve(price: float, qty: int, slippage_bps: float) -> int:
    return math.ceil(Fraction(str(price)) * qty * (1 + Fraction(str(slippage_bps)) / 10_000))


def _validate(req: OrderRequest) -> None:
    if req.trade_type not in TRADE_TYPES:
        raise Rejected(f"trade_type は {' / '.join(TRADE_TYPES)}: {req.trade_type!r}")
    if req.side not in SIDES:
        raise Rejected(f"side は {' / '.join(SIDES)}: {req.side!r}")
    if req.order_type not in TRADED_ORDER_TYPES:
        raise Rejected(f"order_type は {' / '.join(TRADED_ORDER_TYPES)}: {req.order_type!r}")
    if req.order_type == "limit" and not (isinstance(req.limit_price, int | float) and req.limit_price > 0):
        raise Rejected("指値（limit）には正の limit_price が要る")
    if req.order_type == "market" and req.limit_price is not None:
        raise Rejected("成行（market）に limit_price は付けない")
    require_qty_and_reason(req.qty, req.reason)


def _check_buy(conn: Connection, market: Market, account: Account, t: Ticket) -> Reserve:
    req = t.req
    if req.qty % LOT:
        raise Rejected(f"買いは {LOT} 株単位: {req.qty}")
    need = buy_reserve(req.limit_price if req.order_type == "limit" else t.stop_high, req.qty, account.slippage_bps)
    power = book.collateral(conn, market, account.account_id, t.session).buying_power
    if need > power:
        selling = book.open_qty(conn, account.account_id, "sell")
        hint = f"。売り注文の代金は夜間精算のあとに使える（{WASH_SALE}）" if selling else ""
        raise Rejected(f"買付余力が足りない: 拘束 {need:,} 円 > 余力 {power:,} 円{hint}")
    return Reserve(reserved_cash=need)


def _check_sell(conn: Connection, market: Market, account: Account, t: Ticket) -> Reserve:
    req, code = t.req, t.code
    held = book.positions(conn, account.account_id).get(code, 0)
    sellable = held - book.leaving(conn, account.account_id, code).get(code, 0)
    if req.qty > sellable:
        buying = book.open_qty(conn, account.account_id, "buy", code).get(code, 0)
        hint = f"。約定前の買い {buying} 株は夜間精算で保有になってから売れる（{WASH_SALE}）" if buying else ""
        raise Rejected(f"売却可能株数が足りない: {req.qty} 株 > {sellable} 株{hint}")
    if req.qty % LOT not in (0, sellable % LOT):
        raise Rejected(f"売りは {LOT} 株単位。端株（{sellable % LOT} 株）はその株数を含めて売る: {req.qty}")
    after = book.collateral(conn, market, account.account_id, t.session, moving={code: -req.qty})
    if after.engaged and after.power < 0:
        raise Rejected(f"代用有価証券の評価が減り、委託保証金余力が {after.power:,} 円になるので売れない。先に建玉を返済する")
    return Reserve()


def _shorts_that_day(conn: Connection, account_id: str, t: Ticket) -> int:
    return int(conn.execute(select(func.coalesce(func.sum(Order.qty), 0)).where(
        Order.account_id == account_id, Order.code == t.code, Order.trade_type == "margin_short", Order.side == "sell",
        Order.session_date == t.session, Order.status.in_(OPEN_ORDER_STATES))).scalar_one())


def _check_open(conn: Connection, market: Market, account: Account, t: Ticket) -> Reserve:
    req, leg = t.req, t.req.leg
    if req.qty % LOT:
        raise Rejected(f"{leg.label}は {LOT} 株単位: {req.qty}")
    try:
        terms = margin.opening_terms(leg, market.margin_type(t.code, t.session), market.alert(t.code, t.session))
    except margin.Barred as exc:
        raise Rejected(f"{t.code}: {exc}") from None
    short = leg.direction < 0
    if short and req.order_type == "market":
        total = _shorts_that_day(conn, account.account_id, t) + req.qty
        if total >= SHORT_RULE_QTY:
            raise Rejected(f"51 単元以上の空売りは成行にできない（この日のこの銘柄の合計 {total:,} 株）。指値にする")
    worst = t.stop_high if req.order_type == "market" else max(req.limit_price, t.stop_high) if short else req.limit_price
    value = buy_reserve(worst, req.qty, account.slippage_bps)
    need, need_cash = margin.required(value, terms.rate), margin.required(value, terms.cash_rate)
    now = book.collateral(conn, market, account.account_id, t.session)
    if now.deposit < margin.MINIMUM_DEPOSIT:
        raise Rejected(f"受入保証金 {now.deposit:,} 円が、信用の新規に要る {margin.MINIMUM_DEPOSIT:,} 円に届かない")
    if need > now.power:
        raise Rejected(f"委託保証金余力が足りない: 拘束 {need:,} 円（保証金率 {float(terms.rate):.0%}）> 余力 {now.power:,} 円")
    if need_cash > now.cash_power:
        raise Rejected(f"現金の保証金が足りない: 増し担保で要る現金 {need_cash:,} 円（{float(terms.cash_rate):.0%}）"
                       f"> 余力 {now.cash_power:,} 円")
    return Reserve(reserved_margin=need, reserved_margin_cash=need_cash, margin_rate=float(terms.rate))


def _check_close(conn: Connection, _market: Market, account: Account, t: Ticket) -> Reserve:
    req, account_id = t.req, account.account_id
    lots = book.lots(conn, account_id, t.code, req.trade_type)
    closable = sum(room.closable for room in book.rooms(conn, account_id, lots).values())
    if req.qty > closable:
        opening = book.open_qty(conn, account_id, "sell" if req.side == "buy" else "buy", t.code, req.trade_type).get(t.code, 0)
        hint = f"。約定前の新規 {opening} 株は夜間精算で建玉になってから返済できる" if opening else ""
        raise Rejected(f"返済できる建玉が足りない: {req.qty} 株 > {closable} 株{hint}")
    if req.qty % LOT not in (0, closable % LOT):
        raise Rejected(f"{req.leg.label}は {LOT} 株単位。端数（{closable % LOT} 株）はその株数を含めて返済する: {req.qty}")
    return Reserve()


def place(paper: Engine, market: Market, account_id: str, req: OrderRequest, now: datetime) -> dict:
    _validate(req)
    code, leg, on_margin = normalize_code(req.code), req.leg, req.trade_type != "cash"
    listing = market.listing(code)
    if (leg.opens or not on_margin) and (listing is None or listing.product_category != TRADABLE):
        raise Rejected(f"{code} は対象外（内国株の普通株だけ）")
    window = window_at(market, now)
    last = market.last_close(code, window.session_date)
    if last is None:
        raise Rejected(f"{code} は終値が無いので値幅を決められない")
    check = (_check_open if leg.opens else _check_close) if on_margin else (_check_buy if leg.opens else _check_sell)
    with paper.begin() as conn:
        account = lock_for_order(conn, account_id, window.session_date)
        if leg.opens and book.margin_called(conn, account_id):
            raise Rejected("追証が出ているので、全部の建玉が返済されるまで現物の買いと信用の新規はできない")
        reserve = check(conn, market, account, Ticket(req, code, window.session_date, last[1]))
        order_id = conn.execute(insert(Order).values(
            account_id=account_id, code=code, trade_type=req.trade_type, side=req.side, order_type=req.order_type, qty=req.qty,
            limit_price=float(req.limit_price) if req.order_type == "limit" else None, reason=req.reason.strip(),
            received_at=naive(now), session_date=window.session_date, start_at=naive(window.start_at),
            cancel_until=naive(window.cancel_until) if window.cancel_until else None, status="open", filled_qty=0,
            **asdict(reserve),
        )).inserted_primary_key[0]
    placed = {
        "order_id": order_id, "code": code, "name": listing.name if listing else code, "trade_type": req.trade_type, "side": req.side,
        "qty": req.qty, "order_type": req.order_type, "limit_price": req.limit_price, "session_date": window.session_date.isoformat(),
        "start_at": window.start_at.isoformat(), "cancel_until": window.cancel_until.isoformat() if window.cancel_until else None,
        "reserved_cash": reserve.reserved_cash, "last_close": {"date": last[0].isoformat(), "close": last[1]},
    }
    if on_margin:
        placed |= {"reserved_margin": reserve.reserved_margin, "reserved_margin_cash": reserve.reserved_margin_cash,
                   "margin_rate": reserve.margin_rate}
    return placed


def cancel(paper: Engine, account_id: str, order_id: int, now: datetime) -> dict:
    with paper.begin() as conn:
        lock(conn, account_id)
        order = conn.execute(select(Order).where(Order.order_id == order_id, Order.account_id == account_id)).first()
        if order is None:
            raise Rejected(f"注文が無い: {order_id}")
        if order.status not in OPEN_ORDER_STATES:
            raise Rejected(f"注文 {order_id} は {order.status} なので取り消せない")
        if order.origin != "agent":
            raise Rejected(f"注文 {order_id} は取り消せない（{order.reason}）")
        if order.cancel_until is None or naive(now) > order.cancel_until:
            limit = order.cancel_until.isoformat() if order.cancel_until else "受付時点で約定待ち"
            raise Rejected(f"注文 {order_id} は取消期限（{limit}）を過ぎた")
        conn.execute(update(Order).where(Order.order_id == order_id).values(status="cancelled", closed_at=naive(now)))
    released = {"order_id": order_id, "status": "cancelled", "released_cash": int(order.reserved_cash)}
    return released if order.trade_type == "cash" else {**released, "released_margin": int(order.reserved_margin)}
