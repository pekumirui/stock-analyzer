from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

from sqlalchemy import ColumnElement, and_, case, delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine

from app.paper_trade import book, corporate, fill, margin, margin_settlement, tax
from app.paper_trade.book import CLOSE_AT, OPEN_AT
from app.paper_trade.db import OPEN_ORDER_STATES, Account, CorporateAction, DailyNav, DividendRight, Order, Position
from app.paper_trade.margin_settlement import ALERT
from app.paper_trade.market import DayPrice, Market
from app.paper_trade.orders import Rejected, aware, lock, naive

CALENDAR_AHEAD = timedelta(days=45)
HELD_AS = {"cash": "現物", "margin_long": "買建", "margin_short": "売建"}

Log = Callable[[str], None]


@dataclass
class Outcome:
    account_id: str
    day: date
    fills: int = 0
    pending: list[int] = field(default_factory=list)
    nav: int | None = None

    @property
    def complete(self) -> bool:
        return not self.pending


def _waiting(account_id: str, day: date) -> ColumnElement[bool]:
    return and_(Order.account_id == account_id, Order.session_date == day, Order.status.in_(OPEN_ORDER_STATES))


def _orders(conn: Connection, account_id: str, day: date) -> Sequence:
    return conn.execute(select(Order).where(_waiting(account_id, day)).order_by(Order.received_at, Order.order_id)).all()


def _at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock)


def _yen(price: float, qty: int | Decimal) -> Fraction:
    return Fraction(Decimal(str(price))) * Fraction(qty)


def _lot(conn: Connection, account_id: str, code: str) -> tuple[tax.Lot, date | None]:
    row = conn.execute(select(Position.qty, Position.avg_cost, Position.opened_date)
                       .where(Position.account_id == account_id, Position.code == code)).first()
    return (tax.Lot(), None) if row is None else (tax.Lot(row.qty, Decimal(row.avg_cost)), row.opened_date)


def _store(conn: Connection, account_id: str, code: str, lot: tax.Lot, opened: date) -> None:
    conn.execute(delete(Position).where(Position.account_id == account_id, Position.code == code))
    if lot.qty:
        conn.execute(insert(Position).values(account_id=account_id, code=code, qty=lot.qty, avg_cost=int(lot.avg_cost),
                                             opened_date=opened))


def _split_position(conn: Connection, market: Market, account_id: str, code: str, day: date, price: DayPrice, kind: str) -> bool:
    done = conn.execute(select(CorporateAction.action_id).where(
        CorporateAction.account_id == account_id, CorporateAction.code == code, CorporateAction.trade_type == "cash",
        CorporateAction.effective_date == day, CorporateAction.kind == kind)).first()
    lot, opened = _lot(conn, account_id, code)
    if done is not None or not lot.qty or opened == day:
        return False
    after, fraction = corporate.apply_split(lot, price.adj_factor)
    _store(conn, account_id, code, after, opened or day)
    conn.execute(insert(CorporateAction).values(
        account_id=account_id, code=code, trade_type="cash", kind=kind, effective_date=day,
        adj_factor=price.adj_factor, qty_before=lot.qty, qty_after=after.qty, avg_cost_before=int(lot.avg_cost),
        avg_cost_after=int(after.avg_cost), note=f"端数 {fraction} 株" if fraction else None, applied_at=_at(day, OPEN_AT),
    ))
    if fraction:
        close = price.close if price.close is not None else market.prev_close(code, day)
        proceeds = math.floor(_yen(close, fraction))
        basis = max(0, lot.qty * int(lot.avg_cost) - after.qty * int(after.avg_cost))
        booked = _at(day, CLOSE_AT)
        book.post(conn, account_id, booked, "cash_in_lieu", proceeds, code, note=f"端数 {fraction} 株 × {close}")
        book.settle_tax(conn, account_id, booked, realized=proceeds - basis, code=code)
    return True


def _expire_before_ex_date(conn: Connection, market: Market, account_id: str, day: date) -> None:
    for code in {order.code for order in _orders(conn, account_id, day)}:
        price = market.day(code, day)
        if price is not None and price.split_kind is not None:
            conn.execute(update(Order).where(
                _waiting(account_id, day), Order.code == code, Order.origin == "agent", Order.received_at < _at(day, time(0)),
            ).values(status="expired", closed_at=_at(day, OPEN_AT)))


def _missing(market: Market, account_id: str, day: date, orders: Sequence, bars: Mapping[str, Sequence[fill.Bar]], log: Log) -> set[int]:
    missing: set[int] = set()
    for code in sorted(code for code, found in bars.items() if not found):
        price = market.day(code, day)
        if price is not None and (price.volume or 0) > 0:
            ids = [order.order_id for order in orders if order.code == code]
            missing.update(ids)
            log(f"{ALERT} pending_data account={account_id} code={code} day={day} orders={','.join(map(str, ids))} "
                f"日足に出来高があるのに 1 分足が無い")
    openings = [order.order_id for order in orders if margin_settlement.opens_lot(order)]
    if openings and not market.has_alerts(day):
        missing.update(openings)
        log(f"{ALERT} pending_data account={account_id} day={day} orders={','.join(map(str, openings))} "
            f"信用の新規があるのに、この日に公表された規制の一覧（margin_alerts）が無い")
    return missing


def _corporate_actions(conn: Connection, market: Market, account_id: str, day: date, log: Log) -> None:
    ordered = {order.code for order in _orders(conn, account_id, day)}
    held = set(book.positions(conn, account_id)) | {lot.code for lot in book.lots(conn, account_id)}
    for code in sorted(held | ordered):
        price = market.day(code, day)
        if price is None or price.adj_factor == 1.0:
            continue
        kind = price.split_kind
        if kind is None:
            log(f"{ALERT} adj_factor account={account_id} code={code} day={day} adj_factor={price.adj_factor} "
                f"ex_rt={price.ex_rt} 分割・併合ではないので保有は直さない")
            continue
        position = _split_position(conn, market, account_id, code, day, price, kind)
        lots = margin_settlement.split_lots(conn, market, account_id, code, day, price, kind)
        if position or lots:
            ahead = and_(Order.account_id == account_id, Order.code == code, Order.session_date > day, Order.origin == "agent")
            book.end_orders(conn, ahead, "expired", _at(day, CLOSE_AT),
                            f"{day} の{'分割' if kind == 'split' else '併合'}で保有か建玉を直す前に受けた注文なので失効させた。直した後の株数と値段で出し直す")


def _apply(conn: Connection, account_id: str, order, fills: Sequence[fill.Fill], day: date) -> int:
    booked = _at(day, CLOSE_AT)
    lot, opened = _lot(conn, account_id, order.code)
    kept: list[fill.Fill] = []
    money = 0
    gain = 0
    for f in fills:
        if order.side == "buy":
            cost = math.ceil(_yen(f.price, f.qty))
            if money + cost > order.reserved_cash:
                break
            lot = tax.buy(lot, f.qty, f.price)
            money += cost
        else:
            if f.qty > lot.qty:
                break
            lot, realized = tax.sell(lot, f.qty, f.price)
            money += math.floor(_yen(f.price, f.qty))
            gain += realized
        kept.append(f)
    if not kept:
        return 0
    book.record_fills(conn, order, kept, booked)
    _store(conn, account_id, order.code, lot, opened or day)
    book.post(conn, account_id, booked, order.side, money if order.side == "sell" else -money, order.code, order.order_id)
    if order.side == "sell":
        book.settle_tax(conn, account_id, booked, realized=gain, code=order.code, order_id=order.order_id)
    return len(kept)


def _fills(conn: Connection, market: Market, account, day: date, days: Sequence[date], bars: Mapping[str, Sequence[fill.Bar]],
           log: Log) -> int:
    orders = _orders(conn, account.account_id, day)
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for order in orders:
        groups[(order.code, order.side)].append(order)
    spare_cash = margin_settlement.free_cash(conn, account.account_id) if any(map(margin_settlement.opens_lot, orders)) else 0
    before = days[:bisect_left(days, day)]
    count = 0
    for (code, side), group in sorted(groups.items()):
        if not bars[code]:
            continue
        screened = margin_settlement.screen(conn, market, group, day)
        group = screened.orders
        made = fill.fill(
            [fill.Order(o.order_id, side, o.qty, o.order_type, o.limit_price, aware(o.start_at),
                        short_rule=screened.short_rule and o.order_id in screened.terms) for o in group],
            bars[code], market.prev_close(code, day), account.participation_rate, account.slippage_bps,
            triggered=screened.short_rule and bool(before) and market.fell_to_trigger(code, before[-1]),
        )
        by_order: dict[int, list[fill.Fill]] = defaultdict(list)
        for f in made:
            by_order[f.order_id].append(f)
        for order in group:
            fills = by_order[order.order_id]
            if not fills:
                continue
            if order.trade_type == "cash":
                count += _apply(conn, account.account_id, order, fills, day)
            elif order.order_id in screened.terms:
                n, used = margin_settlement.open_lot(conn, market, account, order, fills, screened.terms[order.order_id], day, spare_cash)
                count, spare_cash = count + n, spare_cash - used
            else:
                count += margin_settlement.close_lots(conn, account, order, fills, day, before[-1] if before else date.min, log)
    return count


def _dividends(conn: Connection, market: Market, account_id: str, day: date, days: Sequence[date]) -> None:
    held = Counter({(code, "cash"): qty for code, qty in book.positions(conn, account_id).items()})
    for lot in book.lots(conn, account_id):
        held[lot.code, lot.trade_type] += lot.qty
    for (code, trade_type), qty in held.items():
        for record in market.record_dates(code, day):
            if corporate.last_cum_date(record, days) == day:
                conn.execute(sqlite_insert(DividendRight).values(
                    account_id=account_id, code=code, trade_type=trade_type, period_end=record, last_cum_date=day, qty=qty,
                ).on_conflict_do_nothing())
    booked = _at(day, CLOSE_AT)
    unpaid = conn.execute(select(DividendRight).where(DividendRight.account_id == account_id,
                                                      DividendRight.per_share.is_(None))).all()
    for right in unpaid:
        per_share = market.dividend(right.code, right.period_end, day)
        if per_share is None:
            continue
        on_margin = right.trade_type != "cash"
        amount = margin.dividend_adjustment(per_share, right.qty) if on_margin else math.floor(_yen(per_share, right.qty))
        conn.execute(update(DividendRight).where(
            DividendRight.account_id == account_id, DividendRight.code == right.code,
            DividendRight.trade_type == right.trade_type, DividendRight.period_end == right.period_end,
        ).values(per_share=per_share, amount=amount, paid_on=day))
        if not amount:
            continue
        note = f"{right.period_end} 期末 {per_share} 円 × {right.qty} 株"
        if on_margin:
            signed = margin.DIRECTION[right.trade_type] * amount
            book.post(conn, account_id, booked, "dividend_adjustment", signed, right.code, note=note, trade_type=right.trade_type)
            book.settle_tax(conn, account_id, booked, realized=signed, code=right.code, trade_type=right.trade_type)
        else:
            book.post(conn, account_id, booked, "dividend", amount, right.code, note=note)
            book.settle_tax(conn, account_id, booked, dividends=amount, code=right.code)


def _expire(conn: Connection, account_id: str, day: date) -> None:
    conn.execute(update(Order).where(Order.account_id == account_id, Order.session_date <= day,
                                     Order.status.in_(OPEN_ORDER_STATES))
                 .values(status="expired", closed_at=_at(day, CLOSE_AT)))


def annualized_alpha(cum: float, bench: float, days: int) -> float:
    years = max(days, 365) / 365
    if cum <= -1 or bench <= -1:
        return cum - bench
    return (1 + cum) ** (1 / years) - (1 + bench) ** (1 / years)


def _stale(market: Market, account, code: str, held: set[str], day: date, log: Log) -> None:
    last = market.last_close(code, day + timedelta(days=1))
    log(f"{ALERT} stale account={account.account_id} code={code} day={day} "
        f"last={last[0] if last else None} trade_type={','.join(t for t in HELD_AS if t in held)} "
        f"{'・'.join(name for t, name in HELD_AS.items() if t in held)}の銘柄の日足が無い"
        f"（上場廃止なら trade_type ごとに force-liquidate --trade-type）")


def _nav(conn: Connection, market: Market, account, day: date, log: Log) -> tuple[int, margin.Collateral, bool]:
    value = 0
    positions, lots = book.positions(conn, account.account_id), book.lots(conn, account.account_id)
    held: dict[str, set[str]] = defaultdict(set)
    for code, trade_type in [*((code, "cash") for code in positions), *((lot.code, lot.trade_type) for lot in lots)]:
        held[code].add(trade_type)
    prices = {code: market.day(code, day) for code in sorted(held)}
    for code, price in prices.items():
        if price is None:
            _stale(market, account, code, held[code], day, log)
    for code, qty in positions.items():
        close = prices[code].close if prices[code] is not None else None
        if close is None:
            last = market.last_close(code, day + timedelta(days=1))
            close = last[1] if last else 0.0
        value += round(qty * close)
    money = book.cash(conn, account.account_id)
    at_close = book.collateral_at_close(conn, market, account.account_id, day) if lots else margin.Collateral(cash=money)
    called = bool(lots) and (at_close.below_maintenance or book.margin_called(conn, account.account_id, before=day))
    nav = money + value + at_close.margin_pnl
    topix = market.topix_close(day)
    prior = conn.execute(select(func.max(DailyNav.nav), func.max(DailyNav.max_drawdown))
                         .where(DailyNav.account_id == account.account_id, DailyNav.date < day)).first()
    peak = max(account.initial_cash, prior[0] or 0, nav)
    cum = nav / account.initial_cash - 1
    bench = topix / account.benchmark_close - 1
    values = {
        "cash": money, "market_value": value, "nav": nav, "topix_close": topix, "cum_return": cum, "topix_return": bench,
        "alpha_annualized": annualized_alpha(cum, bench, (day - account.opened_date).days),
        "max_drawdown": max(prior[1] or 0.0, 1 - nav / peak),
        "margin_pnl": at_close.margin_pnl, "margin_long_value": at_close.long_value, "margin_short_value": at_close.short_value,
        "maintenance_ratio": at_close.ratio, "margin_call": called,
    }
    conn.execute(sqlite_insert(DailyNav).values(account_id=account.account_id, date=day, **values)
                 .on_conflict_do_update(index_elements=["account_id", "date"], set_=values))
    return nav, at_close, called


def settle_day(paper: Engine, market: Market, account_id: str, day: date, days: Sequence[date],
               log: Log = print) -> Outcome | None:
    with paper.begin() as conn:
        account = lock(conn, account_id)
        last = book.last_settled(conn, account_id)
        if last is not None and day < last:
            return None
        _expire_before_ex_date(conn, market, account_id, day)
        orders = _orders(conn, account_id, day)
        bars = {code: market.bars(code, day) for code in {order.code for order in orders}}
        if missing := _missing(market, account_id, day, orders, bars, log):
            conn.execute(update(Order).where(_waiting(account_id, day)).values(
                status=case((Order.order_id.in_(missing), "pending_data"), else_="open")))
            return Outcome(account_id, day, pending=sorted(missing))
        margin_settlement.accrue_premiums(conn, market, account_id, day, days, log)
        _corporate_actions(conn, market, account_id, day, log)
        count = _fills(conn, market, account, day, days, bars, log)
        _dividends(conn, market, account_id, day, days)
        _expire(conn, account_id, day)
        nav, at_close, called = _nav(conn, market, account, day, log)
        if at_close.lots:
            margin_settlement.force_closes(conn, account_id, day, days[bisect_right(days, day)], called, at_close.ratio, log)
    return Outcome(account_id, day, count, nav=nav)


def next_day(paper: Engine, account) -> date:
    with paper.connect() as conn:
        last = book.last_settled(conn, account.account_id)
    return account.opened_date if last is None else last + timedelta(days=1)


def settle_through(paper: Engine, market: Market, until: date, log: Log = print) -> list[Outcome]:
    sessions = [d for d in market.sessions() if d <= until]
    days = market.trading_days(until + CALENDAR_AHEAD)
    with paper.connect() as conn:
        accounts = conn.execute(select(Account).order_by(Account.account_id)).all()
    outcomes = []
    for account in accounts:
        start = next_day(paper, account)
        for day in (d for d in sessions if d >= start):
            if not market.has_prices(day):
                log(f"{ALERT} no_prices day={day} 日足がまだ無いので {account.account_id} は {day} から先を精算しない")
                break
            outcome = settle_day(paper, market, account.account_id, day, days, log)
            if outcome is None:
                log(f"paper_trade skipped account={account.account_id} day={day} 重なった別の精算が、もうこの日より先へ進んでいる")
                continue
            outcomes.append(outcome)
            log(f"paper_trade settled account={outcome.account_id} day={day} fills={outcome.fills} "
                f"pending={len(outcome.pending)} nav={outcome.nav}")
            if not outcome.complete:
                break
    return outcomes


def liquidate(paper: Engine, account_id: str, code: str, price: float, day: date, note: str, now: datetime,
              trade_type: str = "cash") -> dict:
    if not price > 0:
        raise Rejected(f"清算価格は正の数: {price}")
    with paper.begin() as conn:
        lock(conn, account_id)
        booked = naive(now)
        if trade_type != "cash":
            return margin_settlement.liquidate(conn, account_id, code, trade_type, price, day, note, booked)
        lot, _ = _lot(conn, account_id, code)
        if not lot.qty:
            raise Rejected(f"{account_id} は {code} を持っていない")
        _, gain = tax.sell(lot, lot.qty, price)
        proceeds = math.floor(_yen(price, lot.qty))
        cancelled = conn.execute(update(Order).where(
            Order.account_id == account_id, Order.code == code, Order.trade_type == "cash", Order.side == "sell",
            Order.status.in_(OPEN_ORDER_STATES),
        ).values(status="cancelled", closed_at=booked)).rowcount
        _store(conn, account_id, code, tax.Lot(), day)
        conn.execute(insert(CorporateAction).values(
            account_id=account_id, code=code, trade_type="cash", kind="liquidation", effective_date=day, price=price,
            qty_before=lot.qty, qty_after=0, avg_cost_before=int(lot.avg_cost), avg_cost_after=0, note=note,
            applied_at=booked,
        ))
        book.post(conn, account_id, booked, "liquidation", proceeds, code, note=note)
        book.settle_tax(conn, account_id, booked, realized=gain, code=code)
    return {"account_id": account_id, "code": code, "qty": lot.qty, "price": price, "proceeds": proceeds,
            "realized": gain, "cancelled_sells": cancelled}
