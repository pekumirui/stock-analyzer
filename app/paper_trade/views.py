from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Engine

from app.paper_trade import book, margin
from app.paper_trade.attribution import SettledDay, attribute
from app.paper_trade.calendar import previous_session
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
from app.paper_trade.orders import Rejected, window_at
from app.paper_trade.schedule import JST
from app.paper_trade.settlement import annualized_alpha


def _iso(value: date | datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _account(conn, account_id: str):
    row = conn.execute(select(Account).where(Account.account_id == account_id)).first()
    if row is None:
        raise Rejected(f"口座が無い: {account_id}")
    return row


def positions(paper: Engine, market: Market, account_id: str, now: datetime) -> list[dict[str, Any]]:
    session = window_at(market, now).session_date
    with paper.connect() as conn:
        rows = conn.execute(select(Position).where(Position.account_id == account_id).order_by(Position.code)).all()
        closes = book.marks(conn, market, account_id, {r.code for r in rows}, session) if rows else {}
        selling = book.open_qty(conn, account_id, "sell")
    names = market.names(r.code for r in rows)
    out = []
    for r in rows:
        last = market.last_close(r.code, session)
        close = closes[r.code] if last else None
        value = round(r.qty * close) if close is not None else None
        cost = r.qty * r.avg_cost
        out.append({
            "trade_type": r.trade_type, "code": r.code, "name": names.get(r.code, r.code), "qty": r.qty, "sellable": r.qty - selling.get(r.code, 0),
            "avg_cost": r.avg_cost, "opened_date": _iso(r.opened_date), "close_date": _iso(last[0]) if last else None,
            "close": close, "market_value": value, "unrealized": None if value is None else value - cost,
            "unrealized_pct": None if value is None or not cost else round((value - cost) / cost * 100, 2),
        })
    return out


def lots(paper: Engine, market: Market, account_id: str, now: datetime) -> list[dict[str, Any]]:
    session = window_at(market, now).session_date
    with paper.connect() as conn:
        held = book.lots(conn, account_id)
        closes = book.marks(conn, market, account_id, {lot.code for lot in held}, session)
        closing = {t: book.open_qty(conn, account_id, "sell" if t == "margin_long" else "buy", trade_type=t) for t in margin.CARRY}
    names = market.names(closes)
    closable: dict[int, int] = {}
    for code, trade_type in {(lot.code, lot.trade_type) for lot in held}:
        same = [lot for lot in held if (lot.code, lot.trade_type) == (code, trade_type)]
        _, free = margin.take(same, min(closing[trade_type].get(code, 0), sum(lot.qty for lot in same)))
        closable |= {lot.lot_id: lot.qty for lot in free}
    out = []
    for lot in held:
        value = margin.exact(closes[lot.code]) * lot.qty
        mark = margin.close([lot], value, previous_session(session))
        out.append({
            "lot_id": lot.lot_id, "trade_type": lot.trade_type, "code": lot.code, "name": names.get(lot.code, lot.code), "qty": lot.qty,
            "closable": closable.get(lot.lot_id, 0), "opened_date": _iso(lot.opened_date), "due_date": _iso(lot.due_date),
            "entry_price": round(lot.entry_value / lot.qty, 2), "entry_value": lot.entry_value, "close": closes[lot.code],
            "market_value": round(value), "difference": mark.difference, "carry": mark.carry, "premium": mark.premium,
            "unrealized": mark.realized, "required_margin": lot.required_margin, "required_cash": lot.required_cash,
        })
    return out


def _margin(c: margin.Collateral, stock_value: int, nav: int, called: bool) -> dict[str, Any]:
    opens = not called and c.deposit >= margin.MINIMUM_DEPOSIT and c.cash_power >= 0
    long_value = stock_value + c.long_value
    gross, net = long_value + c.short_value, long_value - c.short_value
    return {
        "margin_call": called, "maintenance_ratio": c.ratio, "deposit": c.deposit, "substitute": c.substitute,
        "required_margin": c.required, "required_cash": c.required_cash, "reserved_margin": c.reserved_margin,
        "reserved_margin_cash": c.reserved_margin_cash, "margin_power": c.power, "cash_power": c.cash_power,
        "opening_capacity": margin.opening_budget(margin.STANDARD, c.power, c.cash_power) if opens else 0,
        "contract_value": c.notional, "difference": c.unrealized, "costs": c.costs, "margin_pnl": c.margin_pnl,
        "long_value": long_value, "short_value": c.short_value, "gross": gross, "net": net,
        "gross_ratio": gross / nav if nav > 0 else None, "net_ratio": net / nav if nav > 0 else None,
    }


def _topix_tr(market: Market, account, navs: Sequence[Any]) -> tuple[float | None, list[dict[str, float | None]]]:
    days = [account.benchmark_date, *(r.date for r in navs)]
    closes = market.topix_tr_closes(min(days), max(days))
    base = closes.get(account.benchmark_date)
    out = []
    for r in navs:
        close = closes.get(r.date)
        bench = None if base is None or close is None else close / base - 1
        alpha = None if bench is None else annualized_alpha(r.cum_return, bench, (r.date - account.opened_date).days)
        out.append({"topix_tr_close": close, "topix_tr_return": bench, "alpha_annualized_tr": alpha})
    return base, out


def summary(paper: Engine, market: Market, account_id: str, now: datetime) -> dict[str, Any]:
    held = positions(paper, market, account_id, now)
    this_year = now.astimezone(JST).year
    with paper.connect() as conn:
        account = _account(conn, account_id)
        money = book.cash(conn, account_id)
        locked, _, _ = book.reservations(conn, account_id)
        year = conn.execute(select(TaxYear).where(TaxYear.account_id == account_id, TaxYear.year == this_year)).first()
        settled = conn.execute(select(DailyNav).where(DailyNav.account_id == account_id).order_by(DailyNav.date)).all()
        backing = book.collateral(conn, market, account_id, window_at(market, now).session_date)
    value = sum(p["market_value"] or 0 for p in held)
    nav = money + value + backing.margin_pnl
    nav_row = settled[-1] if settled else None
    tr_base, trs = _topix_tr(market, account, settled)
    tr = trs[-1] if trs else {}
    tr_return = tr.get("topix_tr_return")
    attribution = attribute(account.initial_cash, tr_base, [
        SettledDay(r.nav, r.market_value + r.margin_long_value - r.margin_short_value, t["topix_tr_close"]) for r, t in zip(settled, trs)])
    return {
        "account_id": account_id, "name": account.name, "status": account.status, "opened_date": _iso(account.opened_date),
        "initial_cash": account.initial_cash, "cash": money, "reserved_cash": locked, "buying_power": backing.buying_power,
        "market_value": value, "nav": nav,
        "margin": _margin(backing, value, nav, bool(nav_row and nav_row.margin_call)),
        "year": {"year": this_year, "realized": year.realized if year else 0, "dividends": year.dividends if year else 0,
                 "withheld": year.withheld if year else 0},
        "benchmark": {"date": _iso(account.benchmark_date), "topix_close": account.benchmark_close, "topix_tr_close": tr_base},
        "last_settled": None if nav_row is None else {
            "date": _iso(nav_row.date), "nav": nav_row.nav, "cum_return": nav_row.cum_return,
            "topix_return": nav_row.topix_return, "excess_return": nav_row.cum_return - nav_row.topix_return,
            "alpha_annualized": nav_row.alpha_annualized, "topix_tr_return": tr_return,
            "excess_return_tr": None if tr_return is None else nav_row.cum_return - tr_return,
            "alpha_annualized_tr": tr.get("alpha_annualized_tr"), "max_drawdown": nav_row.max_drawdown,
            "maintenance_ratio": nav_row.maintenance_ratio,
        },
        "attribution": attribution and asdict(attribution),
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
        "order_id": r.order_id, "code": r.code, "trade_type": r.trade_type, "side": r.side, "order_type": r.order_type, "qty": r.qty,
        "limit_price": r.limit_price, "reason": r.reason, "received_at": _iso(r.received_at),
        "session_date": _iso(r.session_date), "start_at": _iso(r.start_at), "cancel_until": _iso(r.cancel_until),
        "reserved_cash": r.reserved_cash, "status": r.status, "filled_qty": r.filled_qty,
        "reserved_margin": r.reserved_margin, "reserved_margin_cash": r.reserved_margin_cash, "margin_rate": r.margin_rate,
        "origin": r.origin, "avg_fill_price": r.avg_fill_price, "closed_at": _iso(r.closed_at), "closed_reason": r.closed_reason,
        "fills": by_order.get(r.order_id, []),
    } for r in rows]


def ledger(paper: Engine, account_id: str, since: date | None = None, limit: int = 100) -> list[dict[str, Any]]:
    query = select(CashEntry).where(CashEntry.account_id == account_id)
    if since is not None:
        query = query.where(CashEntry.booked_at >= datetime.combine(since, datetime.min.time()))
    with paper.connect() as conn:
        rows = conn.execute(query.order_by(CashEntry.entry_id.desc()).limit(limit)).all()
    return [{"entry_id": r.entry_id, "booked_at": _iso(r.booked_at), "kind": r.kind, "amount": r.amount, "code": r.code,
             "trade_type": r.trade_type, "order_id": r.order_id, "note": r.note} for r in rows]


def nav_history(paper: Engine, market: Market, account_id: str, since: date | None = None, limit: int = 250) -> list[dict[str, Any]]:
    query = select(DailyNav).where(DailyNav.account_id == account_id)
    if since is not None:
        query = query.where(DailyNav.date >= since)
    with paper.connect() as conn:
        account = _account(conn, account_id)
        rows = conn.execute(query.order_by(DailyNav.date.desc()).limit(limit)).all()[::-1]
    _, trs = _topix_tr(market, account, rows)
    return [{"date": _iso(r.date), "cash": r.cash, "market_value": r.market_value, "nav": r.nav,
             "topix_close": r.topix_close, "cum_return": r.cum_return, "topix_return": r.topix_return,
             "alpha_annualized": r.alpha_annualized, "max_drawdown": r.max_drawdown, "margin_pnl": r.margin_pnl,
             "margin_long_value": r.margin_long_value, "margin_short_value": r.margin_short_value,
             "maintenance_ratio": r.maintenance_ratio, "margin_call": r.margin_call, **tr} for r, tr in zip(rows, trs)]
