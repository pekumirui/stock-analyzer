from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, event, insert

from app.market.intraday import COLUMNS, write_day
from app.models import DailyPrice, IndexBar, LendingFee, LendingStop, MarginAlert, Statement, Stock, StockClassInterval, Topix
from app.paper_trade import accounts, margin
from app.paper_trade.calendar import previous_session
from app.paper_trade import db as pt_db
from app.paper_trade.market import Market
from app.paper_trade.schedule import JST

SESSIONS = (date(2026, 3, 18), date(2026, 3, 19), date(2026, 3, 23), date(2026, 3, 24), date(2026, 3, 25), date(2026, 3, 26), date(2026, 3, 27),
            date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1), date(2026, 4, 2), date(2026, 4, 3))
OPENED = date(2026, 3, 23)
BENCHMARK = 2000.0


def jst(day: date, clock: str) -> datetime:
    return datetime.combine(day, time.fromisoformat(clock), JST)


def _fast(dbapi_connection, _record=None) -> None:
    dbapi_connection.execute("PRAGMA synchronous=OFF")
    dbapi_connection.execute("PRAGMA journal_mode=MEMORY")


def _template(root: Path) -> Path:
    root.mkdir(parents=True)
    stock = create_engine(f"sqlite:///{root / 'stock.db'}", future=True)
    for model in (Stock, DailyPrice, Topix, IndexBar, Statement, StockClassInterval, MarginAlert, LendingFee, LendingStop):
        model.__table__.create(stock)
    with stock.begin() as conn:
        conn.execute(insert(Topix), [{"date": d, "close": BENCHMARK + i} for i, d in enumerate(SESSIONS)])
    stock.dispose()
    pt_db.open_engine(root / "paper_trade.db").dispose()
    return root


def dump(path: Path) -> dict[str, list[tuple]]:
    with sqlite3.connect(path) as conn:
        names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'pt_%' ORDER BY name")]
        return {n: conn.execute(f"SELECT * FROM {n} ORDER BY rowid").fetchall() for n in names}


def results(path: Path) -> dict[str, list[tuple]]:
    rows = {name: rows for name, rows in dump(path).items() if name != "pt_accounts"}
    return rows | {"pt_cash_ledger": [row for row in rows["pt_cash_ledger"] if row[3] != "deposit"]}


class World:
    template: Path | None = None

    def __init__(self, root: Path) -> None:
        if World.template is None or not World.template.is_dir():
            World.template = _template(root.parent / f"{root.name}-template")
        root.mkdir(parents=True, exist_ok=True)
        for name in ("stock.db", "paper_trade.db"):
            shutil.copy(World.template / name, root / name)
        self.root = root
        self.stock = create_engine(f"sqlite:///{root / 'stock.db'}", future=True)
        event.listen(self.stock, "connect", _fast)
        self.intraday = root / "1m"
        self.market = Market(self.stock, self.intraday)
        self.paper_path = root / "paper_trade.db"
        self.paper = pt_db.open_engine(self.paper_path)
        self.logs: list[str] = []

    def log(self, line: str) -> None:
        self.logs.append(line)

    def stock_row(self, code: str, category: str = "011", name: str | None = None, margin_type: str | None = None) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(Stock).values(code=code, name=name or f"銘柄{code}", product_category=category, margin_type=margin_type))

    def margin_type(self, code: str, kind: str | None, start: date = date.min, end: date = date(9999, 12, 31)) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(StockClassInterval).values(code=code, valid_from=start, valid_to=end, margin_type=kind))

    def alert(self, code: str, published: date, reg_class: str, restricted: int = 0, jsf: int = 0) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(MarginAlert).values(
                code=code, app_date=previous_session(published), pub_date=published, reg_class=reg_class, restricted=restricted,
                daily_publication=1, monitoring=0, restricted_by_jsf=jsf, precaution_by_jsf=0, unclear_or_sec_on_alert=0))

    def fees(self, app_date: date, fees: dict[str, float | None] | None = None, days: int = 1) -> None:
        rows = [{"code": code, "app_date": app_date, "settle_date": margin.delivery(app_date), "over_lent": 1, "max_fee": 9.0,
                 "fee": fee, "days": None if fee is None else days} for code, fee in {"99990": 0.0, **(fees or {})}.items()]
        with self.stock.begin() as conn:
            conn.execute(insert(LendingFee), rows)

    def stops(self, taken_on: date, stopped: dict[str, tuple[date, bool, bool]] | None = None) -> None:
        rows = {"99990": (OPENED, False, False), **(stopped or {})}
        with self.stock.begin() as conn:
            conn.execute(insert(LendingStop), [
                {"taken_on": taken_on, "code": code, "effective_on": effective_on, "blocks_genbiki": genbiki, "afternoon": afternoon}
                for code, (effective_on, genbiki, afternoon) in rows.items()])

    def topix_tr(self, closes: dict[date, float | None]) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(IndexBar), [{"code": "6000", "date": d, "close": close} for d, close in closes.items()])

    def hold(self, account_id: str, code: str, qty: int, avg_cost: int = 400, opened: date = OPENED) -> None:
        with self.paper.begin() as conn:
            conn.execute(insert(pt_db.Position).values(account_id=account_id, code=code, qty=qty, avg_cost=avg_cost, opened_date=opened))

    def lot(self, account_id: str, code: str, trade_type: str, qty: int, entry_value: int, opened: date = OPENED,
            required_margin: int | None = None, required_cash: int = 0) -> int:
        at = datetime.combine(opened, time(9))
        side = "buy" if trade_type == "margin_long" else "sell"
        need = required_margin if required_margin is not None else margin.required(entry_value, margin.STANDARD.rate)
        with self.paper.begin() as conn:
            order_id = conn.execute(insert(pt_db.Order).values(
                account_id=account_id, code=code, trade_type=trade_type, side=side, order_type="market", qty=qty, reason="建玉",
                received_at=at, session_date=opened, start_at=at, status="filled", filled_qty=qty, avg_fill_price=entry_value / qty,
                closed_at=at, reserved_margin=need, reserved_margin_cash=required_cash, margin_rate=0.3)).inserted_primary_key[0]
            return conn.execute(insert(pt_db.MarginLot).values(
                account_id=account_id, code=code, trade_type=trade_type, order_id=order_id, opened_date=opened,
                due_date=margin.due_date(opened), qty=qty, entry_value=entry_value, required_margin=need,
                required_cash=required_cash)).inserted_primary_key[0]

    def price(self, code: str, day: date, close: float | None, volume: float | None = 10_000, adj: float = 1.0,
              ex_rt: str | None = None, low: float | None = None) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(DailyPrice).values(code=code, date=day, open=close, high=close, low=close if low is None else low, close=close,
                                                   volume=volume, adj_factor=adj, ex_rt=ex_rt))

    def prices(self, code: str, close: float, days=SESSIONS, **kw) -> None:
        for d in days:
            self.price(code, d, close, **kw)

    def bars(self, code: str, day: date, rows: list[tuple[str, float, int]] | list[tuple[str, float, float, float, float, int]]) -> None:
        frame = []
        for row in rows:
            clock, *values = row
            o, h, lo, c = (values[0],) * 4 if len(values) == 2 else values[:4]
            frame.append({"code": code, "ts": pd.Timestamp(jst(day, clock)), "open": o, "high": h, "low": lo, "close": c,
                          "volume": int(values[-1])})
        write_day(self.intraday, day, pd.DataFrame(frame, columns=COLUMNS))

    def statement(self, code: str, disclosed: date, period: str, period_end: date, raw: dict,
                  document: str = "FYFinancialStatements_Consolidated_JP") -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(Statement).values(
                disclosure_no=f"{code}-{disclosed}-{period}-{document}", code=code, disclosed_date=disclosed,
                disclosed_time="15:00", type_of_period=period, type_of_document=document, period_end=period_end,
                raw_json=json.dumps(raw)))

    def account(self, account_id: str = "a1", cash: int = 10_000_000, slippage_bps: float = 0.0,
                participation_rate: float = 1.0, opened: date = OPENED) -> str:
        accounts.create(self.paper, accounts.Opening(account_id, account_id, opened, opened, BENCHMARK, cash,
                                                     slippage_bps, participation_rate))
        return account_id

    def days(self):
        return self.market.trading_days(SESSIONS[-1] + timedelta(days=60))

    def dump(self) -> dict[str, list[tuple]]:
        return dump(self.paper_path)

    def results(self) -> dict[str, list[tuple]]:
        return results(self.paper_path)

    def query(self, sql: str, *params) -> list[tuple]:
        with sqlite3.connect(self.paper_path) as conn:
            return conn.execute(sql, params).fetchall()


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)
