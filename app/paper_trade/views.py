from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Engine

from app.paper_trade import book, margin
from app.paper_trade.calendar import next_session, previous_session
from app.paper_trade.db import (
    ORDER_STATES,
    Account,
    CashEntry,
    DailyNav,
    Order,
    Position,
    TaxYear,
)
from app.paper_trade.db import Fill as FillRow
from app.paper_trade.market import Market
from app.paper_trade.orders import Rejected


def _iso(value: date | datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _account(conn, account_id: str):
    row = conn.execute(select(Account).where(Account.account_id == account_id)).first()
    if row is None:
        raise Rejected(f"口座が無い: {account_id}")
    return row


def positions(paper: Engine, market: Market, account_id: str) -> list[dict[str, Any]]:
    with paper.connect() as conn:
        rows = conn.execute(select(Position).where(Position.account_id == account_id).order_by(Position.code)).all()
        selling = book.open_qty(conn, account_id, "sell")
    names = market.names(r.code for r in rows)
    out = []
    for r in rows:
        last = market.last_close(r.code)
        close = last[1] if last else None
        value = round(r.qty * close) if close is not None else None
        cost = r.qty * r.avg_cost
        out.append({
            "code": r.code, "name": names.get(r.code, r.code), "qty": r.qty, "sellable": r.qty - selling.get(r.code, 0),
            "avg_cost": r.avg_cost, "opened_date": _iso(r.opened_date), "close_date": _iso(last[0]) if last else None,
            "close": close, "market_value": value, "unrealized": None if value is None else value - cost,
            "unrealized_pct": None if value is None or not cost else round((value - cost) / cost * 100, 2),
        })
    return out


def summary(paper: Engine, market: Market, account_id: str, today: date) -> dict[str, Any]:
    held = positions(paper, market, account_id)
    with paper.connect() as conn:
        account = _account(conn, account_id)
        money = book.cash(conn, account_id)
        locked, _, _ = book.reservations(conn, account_id)
        year = conn.execute(select(TaxYear).where(TaxYear.account_id == account_id, TaxYear.year == today.year)).first()
        nav_row = conn.execute(select(DailyNav).where(DailyNav.account_id == account_id)
                               .order_by(DailyNav.date.desc()).limit(1)).first()
        backing = book.collateral(conn, market, account_id, next_session(today))
    value = sum(p["market_value"] or 0 for p in held)
    return {
        "account_id": account_id, "name": account.name, "status": account.status, "opened_date": _iso(account.opened_date),
        "initial_cash": account.initial_cash, "cash": money, "reserved_cash": locked, "buying_power": backing.buying_power,
        "market_value": value, "nav": money + value + backing.margin_pnl,
        "year": {"year": today.year, "realized": year.realized if year else 0, "dividends": year.dividends if year else 0,
                 "withheld": year.withheld if year else 0},
        "benchmark": {"date": _iso(account.benchmark_date), "topix_close": account.benchmark_close},
        "last_settled": None if nav_row is None else {
            "date": _iso(nav_row.date), "nav": nav_row.nav, "cum_return": nav_row.cum_return,
            "topix_return": nav_row.topix_return, "excess_return": nav_row.cum_return - nav_row.topix_return,
            "alpha_annualized": nav_row.alpha_annualized, "max_drawdown": nav_row.max_drawdown,
        },
    }


def margin_summary(paper: Engine, market: Market, account_id: str, today: date) -> dict[str, Any]:
    session = next_session(today)
    with paper.connect() as conn:
        _account(conn, account_id)
        c = book.collateral(conn, market, account_id, session)
        lots = book.lots(conn, account_id)
        closes = book.marks(conn, market, account_id, {lot.code for lot in lots}, session)
        settled = conn.execute(select(DailyNav.date, DailyNav.maintenance_ratio, DailyNav.margin_call)
                               .where(DailyNav.account_id == account_id).order_by(DailyNav.date.desc()).limit(1)).first()
        closing = {t: book.open_qty(conn, account_id, "sell" if t == "margin_long" else "buy", trade_type=t) for t in margin.CARRY}
    names = market.names(closes)
    open_qty: dict[tuple[str, str], int] = {}
    rows = []
    for lot in lots:
        now = margin.close([lot], margin.exact(closes[lot.code]) * lot.qty, previous_session(session))
        open_qty[lot.code, lot.trade_type] = open_qty.get((lot.code, lot.trade_type), 0) + lot.qty
        rows.append({
            "lot_id": lot.lot_id, "code": lot.code, "name": names.get(lot.code, lot.code), "trade_type": lot.trade_type, "qty": lot.qty,
            "entry_price": round(lot.entry_value / lot.qty, 2), "entry_value": lot.entry_value, "close": closes[lot.code],
            "opened_date": _iso(lot.opened_date), "due_date": _iso(lot.due_date), "difference": now.difference, "carry": now.carry,
            "premium": now.premium, "unrealized": now.realized, "required_margin": lot.required_margin, "required_cash": lot.required_cash,
        })
    return {
        "account_id": account_id, "deposit": c.deposit, "cash": c.cash, "reserved_cash": c.reserved_cash, "substitute": c.substitute,
        "difference": c.unrealized, "costs": c.costs, "margin_pnl": c.margin_pnl, "long_value": c.long_value, "short_value": c.short_value,
        "contract_value": c.notional, "required_margin": c.required, "required_cash": c.required_cash,
        "reserved_margin": c.reserved_margin, "reserved_margin_cash": c.reserved_margin_cash, "margin_power": c.power,
        "cash_power": c.cash_power, "buying_power": c.buying_power,
        "last_settled": None if settled is None else {
            "date": _iso(settled.date), "maintenance_ratio": settled.maintenance_ratio, "margin_call": settled.margin_call},
        "closable": [{"code": code, "trade_type": t, "qty": qty - closing[t].get(code, 0)} for (code, t), qty in open_qty.items()],
        "lots": rows,
    }


def orders(paper: Engine, account_id: str, status: str | None = None, since: date | None = None,
           limit: int = 50) -> list[dict[str, Any]]:
    if status is not None and status not in ORDER_STATES:
        raise Rejected(f"status は {' / '.join(ORDER_STATES)}: {status!r}")
    query = select(Order).where(Order.account_id == account_id)
    if status is not None:
        query = query.where(Order.status == status)
    if since is not None:
        query = query.where(Order.session_date >= since)
    with paper.connect() as conn:
        rows = conn.execute(query.order_by(Order.order_id.desc()).limit(limit)).all()
        fills = conn.execute(select(FillRow).where(FillRow.order_id.in_([r.order_id for r in rows]))
                             .order_by(FillRow.bar_time)).all()
    by_order: dict[int, list[dict[str, Any]]] = {}
    for f in fills:
        by_order.setdefault(f.order_id, []).append({"time": _iso(f.bar_time), "qty": f.qty, "price": f.price})
    return [{
        "order_id": r.order_id, "code": r.code, "side": r.side, "order_type": r.order_type, "qty": r.qty,
        "limit_price": r.limit_price, "reason": r.reason, "received_at": _iso(r.received_at),
        "session_date": _iso(r.session_date), "start_at": _iso(r.start_at), "cancel_until": _iso(r.cancel_until),
        "reserved_cash": r.reserved_cash, "status": r.status, "filled_qty": r.filled_qty,
        "avg_fill_price": r.avg_fill_price, "closed_at": _iso(r.closed_at), "fills": by_order.get(r.order_id, []),
    } for r in rows]


def ledger(paper: Engine, account_id: str, since: date | None = None, limit: int = 100) -> list[dict[str, Any]]:
    query = select(CashEntry).where(CashEntry.account_id == account_id)
    if since is not None:
        query = query.where(CashEntry.booked_at >= datetime.combine(since, datetime.min.time()))
    with paper.connect() as conn:
        rows = conn.execute(query.order_by(CashEntry.entry_id.desc()).limit(limit)).all()
    return [{"entry_id": r.entry_id, "booked_at": _iso(r.booked_at), "kind": r.kind, "amount": r.amount, "code": r.code,
             "order_id": r.order_id, "note": r.note} for r in rows]


def nav_history(paper: Engine, account_id: str, since: date | None = None, limit: int = 250) -> list[dict[str, Any]]:
    query = select(DailyNav).where(DailyNav.account_id == account_id)
    if since is not None:
        query = query.where(DailyNav.date >= since)
    with paper.connect() as conn:
        rows = conn.execute(query.order_by(DailyNav.date.desc()).limit(limit)).all()
    return [{"date": _iso(r.date), "cash": r.cash, "market_value": r.market_value, "nav": r.nav,
             "topix_close": r.topix_close, "cum_return": r.cum_return, "topix_return": r.topix_return,
             "alpha_annualized": r.alpha_annualized, "max_drawdown": r.max_drawdown} for r in reversed(rows)]
