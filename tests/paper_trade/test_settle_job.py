from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy.dialects.sqlite import insert

from app.db import engine as stock_engine
from app.market.intraday import COLUMNS, write_day
from app.models import DailyPrice, Stock, Topix
from app.paper_trade import accounts, orders
from app.paper_trade import db as pt_db
from app.paper_trade.market import Market
from jobs.paper_trade import settle
from tests.paper_trade.conftest import jst

DAY = date(2026, 12, 15)
CODE = "72030"


def test_the_job_settles_through_the_given_date(tmp_path: Path, capsys) -> None:
    with stock_engine.begin() as conn:
        conn.execute(insert(Topix).on_conflict_do_nothing(), [{"date": date(2026, 12, 14), "close": 2900.0},
                                                               {"date": DAY, "close": 2910.0}])
        conn.execute(insert(Stock).on_conflict_do_nothing(), [{"code": CODE, "name": "トヨタ", "product_category": "011"}])
        conn.execute(insert(DailyPrice).on_conflict_do_nothing(), [
            {"code": CODE, "date": d, "close": 3000.0, "volume": 1e6, "adj_factor": 1.0} for d in (date(2026, 12, 14), DAY)])
    root = tmp_path / "1m"
    write_day(root, DAY, pd.DataFrame([{"code": CODE, "ts": pd.Timestamp(jst(DAY, "09:00")), "open": 3000.0, "high": 3000.0,
                                        "low": 3000.0, "close": 3000.0, "volume": 100_000}], columns=COLUMNS))
    db = tmp_path / "paper_trade.db"
    paper = pt_db.open_engine(db)
    accounts.create(paper, accounts.Opening("a1", "a1", DAY, date(2026, 12, 14), 2900.0))
    orders.place(paper, Market(stock_engine, root), "a1", orders.OrderRequest(CODE, "buy", 100, "market", None, "x"),
                 jst(DAY, "08:00"))
    assert settle.main(["--date", DAY.isoformat(), "--db", str(db), "--intraday", str(root)]) == 0
    assert "paper_trade done until=2026-12-15 days=1 fills=1 pending=0" in capsys.readouterr().out
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT status FROM pt_orders").fetchall() == [("filled",)]
        assert conn.execute("SELECT date, market_value FROM pt_daily_nav").fetchall() == [("2026-12-15", 300_000)]
