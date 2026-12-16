from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine

from app.paper_trade import corporate, fill, tax
from app.paper_trade.db import (
    OPEN_ORDER_STATES,
    Account,
    CashEntry,
    CorporateAction,
    DailyNav,
    DividendRight,
    Order,
    Position,
    TaxYear,
)
from app.paper_trade.db import Fill as FillRow
from app.paper_trade.market import Market
from app.paper_trade.orders import Rejected, aware, cash, lock, naive

ALERT = "WARNING paper_trade"
OPEN_AT = time(9)
CLOSE_AT = time(15, 30)
SPLIT_KINDS = {"1": "split", "2": "consolidation"}
CALENDAR_AHEAD = timedelta(days=45)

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


def _at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock)


def _yen(price: float, qty: int | Decimal) -> Fraction:
    return Fraction(Decimal(str(price))) * Fraction(qty)


def _lot(conn: Connection, account_id: str, code: str) -> tuple[tax.Lot, date | None]:
    row = conn.execute(select(Position.qty, Position.avg_cost, Position.opened_date)
                       .where(Position.account_id == account_id, Position.code == code, Position.trade_type == "cash")).first()
    return (tax.Lot(), None) if row is None else (tax.Lot(row.qty, Decimal(row.avg_cost)), row.opened_date)


def _store(conn: Connection, account_id: str, code: str, lot: tax.Lot, opened: date) -> None:
    conn.execute(delete(Position).where(Position.account_id == account_id, Position.code == code,
                                        Position.trade_type == "cash"))
    if lot.qty:
        conn.execute(insert(Position).values(account_id=account_id, code=code, trade_type="cash", qty=lot.qty,
                                             avg_cost=int(lot.avg_cost), opened_date=opened))


def _book(conn: Connection, account_id: str, booked_at: datetime, kind: str, amount: int,
          code: str | None = None, order_id: int | None = None, note: str | None = None) -> None:
    if amount:
        conn.execute(insert(CashEntry).values(account_id=account_id, booked_at=booked_at, kind=kind, amount=amount,
                                              code=code, trade_type="cash" if code else None, order_id=order_id, note=note))


def _tax(conn: Connection, account_id: str, booked_at: datetime, realized: int = 0, dividends: int = 0,
         code: str | None = None, order_id: int | None = None) -> None:
    year = booked_at.year
    row = conn.execute(select(TaxYear.realized, TaxYear.dividends, TaxYear.withheld)
                       .where(TaxYear.account_id == account_id, TaxYear.year == year)).first()
    after, refund = tax.settle(tax.TaxYear(year, *row) if row else tax.TaxYear(year), realized, dividends)
    values = {"realized": after.realized, "dividends": after.dividends, "withheld": after.withheld}
    conn.execute(sqlite_insert(TaxYear).values(account_id=account_id, year=year, **values)
                 .on_conflict_do_update(index_elements=["account_id", "year"], set_=values))
    _book(conn, account_id, booked_at, "tax_refund" if refund > 0 else "tax_withheld", refund, code, order_id,
          f"{year} 年の特定口座の損益通算")


def _positions(conn: Connection, account_id: str) -> dict[str, int]:
    return dict(conn.execute(select(Position.code, Position.qty)
                             .where(Position.account_id == account_id, Position.trade_type == "cash")).all())


def _corporate_actions(conn: Connection, market: Market, account_id: str, day: date, log: Log) -> None:
    ordered = conn.execute(select(Order.code).where(Order.account_id == account_id, Order.session_date == day,
                                                    Order.status.in_(OPEN_ORDER_STATES))).scalars()
    for code in sorted(set(_positions(conn, account_id)) | set(ordered)):
        price = market.day(code, day)
        if price is None or price.adj_factor == 1.0:
            continue
        kind = SPLIT_KINDS.get(price.ex_rt or "")
        if kind is None:
            log(f"{ALERT} adj_factor account={account_id} code={code} day={day} adj_factor={price.adj_factor} "
                f"ex_rt={price.ex_rt} 分割・併合ではないので保有は直さない")
            continue
        conn.execute(update(Order).where(
            Order.account_id == account_id, Order.code == code, Order.session_date == day,
            Order.status.in_(OPEN_ORDER_STATES), Order.received_at < _at(day, time(0)),
        ).values(status="expired", closed_at=_at(day, OPEN_AT)))
        done = conn.execute(select(CorporateAction.action_id).where(
            CorporateAction.account_id == account_id, CorporateAction.code == code,
            CorporateAction.effective_date == day, CorporateAction.kind == kind)).first()
        lot, opened = _lot(conn, account_id, code)
        if done is not None or not lot.qty:
            continue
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
            _book(conn, account_id, booked, "cash_in_lieu", proceeds, code, note=f"端数 {fraction} 株 × {close}")
            _tax(conn, account_id, booked, realized=proceeds - basis, code=code)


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
    for f in kept:
        conn.execute(insert(FillRow).values(order_id=order.order_id, bar_time=naive(f.time), qty=f.qty,
                                            base_price=f.base_price, price=f.price))
    _store(conn, account_id, order.code, lot, opened or day)
    filled = sum(f.qty for f in kept)
    conn.execute(update(Order).where(Order.order_id == order.order_id).values(
        filled_qty=filled, avg_fill_price=sum(f.price * f.qty for f in kept) / filled,
        status="filled" if filled == order.qty else "expired", closed_at=booked,
    ))
    _book(conn, account_id, booked, order.side, money if order.side == "sell" else -money, order.code, order.order_id)
    if order.side == "sell":
        _tax(conn, account_id, booked, realized=gain, code=order.code, order_id=order.order_id)
    return len(kept)


def _fills(conn: Connection, market: Market, account, day: date, log: Log) -> int:
    orders = conn.execute(select(Order).where(Order.account_id == account.account_id, Order.session_date == day,
                                              Order.status.in_(OPEN_ORDER_STATES))
                          .order_by(Order.received_at, Order.order_id)).all()
    groups: dict[tuple[str, str], list] = defaultdict(list)
    for order in orders:
        groups[(order.code, order.side)].append(order)
    count = 0
    for (code, side), group in sorted(groups.items()):
        bars = market.bars(code, day)
        if not bars:
            price = market.day(code, day)
            if price is not None and (price.volume or 0) > 0:
                ids = [o.order_id for o in group]
                conn.execute(update(Order).where(Order.order_id.in_(ids)).values(status="pending_data"))
                log(f"{ALERT} pending_data account={account.account_id} code={code} day={day} "
                    f"orders={','.join(map(str, ids))} 日足に出来高があるのに 1 分足が無い")
            continue
        made = fill.fill(
            [fill.Order(o.order_id, side, o.qty, o.order_type, o.limit_price, aware(o.start_at)) for o in group],
            bars, market.prev_close(code, day), account.participation_rate, account.slippage_bps,
        )
        by_order: dict[int, list[fill.Fill]] = defaultdict(list)
        for f in made:
            by_order[f.order_id].append(f)
        for order in group:
            if by_order[order.order_id]:
                count += _apply(conn, account.account_id, order, by_order[order.order_id], day)
    return count


def _dividends(conn: Connection, market: Market, account_id: str, day: date, days: Sequence[date]) -> None:
    for code, qty in _positions(conn, account_id).items():
        for record in market.record_dates(code, day):
            if corporate.last_cum_date(record, days) == day:
                conn.execute(sqlite_insert(DividendRight).values(
                    account_id=account_id, code=code, trade_type="cash", period_end=record, last_cum_date=day, qty=qty,
                ).on_conflict_do_nothing())
    booked = _at(day, CLOSE_AT)
    unpaid = conn.execute(select(DividendRight).where(DividendRight.account_id == account_id,
                                                      DividendRight.per_share.is_(None))).all()
    for right in unpaid:
        per_share = market.dividend(right.code, right.period_end, day)
        if per_share is None:
            continue
        amount = math.floor(_yen(per_share, right.qty))
        conn.execute(update(DividendRight).where(
            DividendRight.account_id == account_id, DividendRight.code == right.code,
            DividendRight.trade_type == right.trade_type, DividendRight.period_end == right.period_end,
        ).values(per_share=per_share, amount=amount, paid_on=day))
        if amount:
            _book(conn, account_id, booked, "dividend", amount, right.code,
                  note=f"{right.period_end} 期末 {per_share} 円 × {right.qty} 株")
            _tax(conn, account_id, booked, dividends=amount, code=right.code)


def _expire(conn: Connection, account_id: str, day: date) -> None:
    conn.execute(update(Order).where(Order.account_id == account_id, Order.session_date <= day, Order.status == "open")
                 .values(status="expired", closed_at=_at(day, CLOSE_AT)))


def annualized_alpha(cum: float, bench: float, days: int) -> float:
    years = max(days, 365) / 365
    if cum <= -1 or bench <= -1:
        return cum - bench
    return (1 + cum) ** (1 / years) - (1 + bench) ** (1 / years)


def _nav(conn: Connection, market: Market, account, day: date, log: Log) -> int:
    value = 0
    for code, qty in sorted(_positions(conn, account.account_id).items()):
        price = market.day(code, day)
        close = price.close if price is not None else None
        if close is None:
            last = market.last_close(code, day + timedelta(days=1))
            if price is None:
                log(f"{ALERT} stale account={account.account_id} code={code} day={day} "
                    f"last={last[0] if last else None} 保有銘柄の日足が無い（上場廃止なら force-liquidate）")
            close = last[1] if last else 0.0
        value += round(qty * close)
    money = cash(conn, account.account_id)
    nav = money + value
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
    }
    conn.execute(sqlite_insert(DailyNav).values(account_id=account.account_id, date=day, **values)
                 .on_conflict_do_update(index_elements=["account_id", "date"], set_=values))
    return nav


def settle_day(paper: Engine, market: Market, account_id: str, day: date, days: Sequence[date],
               log: Log = print) -> Outcome:
    with paper.begin() as conn:
        account = lock(conn, account_id)
        _corporate_actions(conn, market, account_id, day, log)
        count = _fills(conn, market, account, day, log)
        pending = list(conn.execute(select(Order.order_id).where(
            Order.account_id == account_id, Order.session_date <= day, Order.status == "pending_data")).scalars())
        if not pending:
            _dividends(conn, market, account_id, day, days)
        _expire(conn, account_id, day)
        nav = None if pending else _nav(conn, market, account, day, log)
    return Outcome(account_id, day, count, pending, nav)


def next_day(paper: Engine, account) -> date:
    with paper.connect() as conn:
        last = conn.execute(select(func.max(DailyNav.date)).where(DailyNav.account_id == account.account_id)).scalar()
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
            outcomes.append(outcome)
            log(f"paper_trade settled account={outcome.account_id} day={day} fills={outcome.fills} "
                f"pending={len(outcome.pending)} nav={outcome.nav}")
            if not outcome.complete:
                break
    return outcomes


def liquidate(paper: Engine, account_id: str, code: str, price: float, day: date, note: str, now: datetime) -> dict:
    if not price > 0:
        raise Rejected(f"清算価格は正の数: {price}")
    with paper.begin() as conn:
        lock(conn, account_id)
        lot, _ = _lot(conn, account_id, code)
        if not lot.qty:
            raise Rejected(f"{account_id} は {code} を持っていない")
        _, gain = tax.sell(lot, lot.qty, price)
        proceeds = math.floor(_yen(price, lot.qty))
        booked = naive(now)
        cancelled = conn.execute(update(Order).where(
            Order.account_id == account_id, Order.code == code, Order.side == "sell", Order.status.in_(OPEN_ORDER_STATES),
        ).values(status="cancelled", closed_at=booked)).rowcount
        _store(conn, account_id, code, tax.Lot(), day)
        conn.execute(insert(CorporateAction).values(
            account_id=account_id, code=code, trade_type="cash", kind="liquidation", effective_date=day, price=price,
            qty_before=lot.qty, qty_after=0, avg_cost_before=int(lot.avg_cost), avg_cost_after=0, note=note,
            applied_at=booked,
        ))
        _book(conn, account_id, booked, "liquidation", proceeds, code, note=note)
        _tax(conn, account_id, booked, realized=gain, code=code)
    return {"account_id": account_id, "code": code, "qty": lot.qty, "price": price, "proceeds": proceeds,
            "realized": gain, "cancelled_sells": cancelled}
