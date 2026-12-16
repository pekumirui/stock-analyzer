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
from app.models import DailyPrice, Statement, Stock, Topix
from app.paper_trade import accounts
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
    for model in (Stock, DailyPrice, Topix, Statement):
        model.__table__.create(stock)
    with stock.begin() as conn:
        conn.execute(insert(Topix), [{"date": d, "close": BENCHMARK + i} for i, d in enumerate(SESSIONS)])
    stock.dispose()
    pt_db.open_engine(root / "paper_trade.db").dispose()
    return root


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

    def stock_row(self, code: str, category: str = "011", name: str | None = None) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(Stock).values(code=code, name=name or f"銘柄{code}", product_category=category))

    def price(self, code: str, day: date, close: float | None, volume: float | None = 10_000, adj: float = 1.0,
              ex_rt: str | None = None) -> None:
        with self.stock.begin() as conn:
            conn.execute(insert(DailyPrice).values(code=code, date=day, open=close, high=close, low=close, close=close,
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
        with sqlite3.connect(self.paper_path) as conn:
            names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'pt_%' ORDER BY name")]
            return {n: conn.execute(f"SELECT * FROM {n} ORDER BY rowid").fetchall() for n in names}

    def query(self, sql: str, *params) -> list[tuple]:
        with sqlite3.connect(self.paper_path) as conn:
            return conn.execute(sql, params).fetchall()


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)
