from __future__ import annotations

import itertools
import os
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.models import MarginAlert, ScreenMetric, Stock, StockClassInterval
from app.paper_trade import margin, orders

from tests.paper_trade.conftest import OPENED, SESSIONS, World, jst

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import screen_tools

TODAY = SESSIONS[3]
UNRECORDED = "区間なし"
REGS = ("001", "002", "003", "004", "005", "006", "101", "102")
ALERTS = (None, *itertools.product(REGS, (0, 1)))
CASES = {f"{1000 + i}0": case for i, case in enumerate(
    itertools.product(("貸借", "信用", "その他", None, UNRECORDED), ("貸借", None), ALERTS))}


def _fill(world: World) -> None:
    ScreenMetric.__table__.create(world.stock)
    with world.stock.begin() as conn:
        conn.execute(insert(Stock), [{"code": code, "name": code, "product_category": "011", "margin_type": stock}
                                     for code, (_, stock, _) in CASES.items()])
        conn.execute(insert(ScreenMetric), [{"code": code, "price_date": SESSIONS[2], "computed_at": datetime(2026, 3, 23, 19)}
                                            for code in CASES])
        conn.execute(insert(StockClassInterval), [
            {"code": code, "valid_from": date.min, "valid_to": date.max, "margin_type": kind}
            for code, (kind, _, _) in CASES.items() if kind != UNRECORDED])
        conn.execute(insert(MarginAlert), [
            {"code": code, "app_date": SESSIONS[1], "pub_date": SESSIONS[2], "reg_class": alert[0],
             "restricted": int(alert[0] in margin.REGULATED or alert[0] == margin.SUSPENDED), "restricted_by_jsf": alert[1], "daily_publication": 0, "monitoring": 0, "precaution_by_jsf": 0,
             "unclear_or_sec_on_alert": 0} for code, (_, _, alert) in CASES.items() if alert])
    for code in CASES:
        world.price(code, SESSIONS[2], 100.0)


def _placed(world: World, code: str) -> bool:
    request = orders.OrderRequest(code=code, side="sell", qty=100, order_type="market", limit_price=None,
                                  trade_type="margin_short", reason="候補")
    try:
        orders.place(world.paper, world.market, "a1", request, jst(TODAY, "10:00"))
    except orders.Rejected:
        return False
    return True


def _allowed(world: World, code: str) -> bool:
    try:
        margin.opening_terms(margin.LEGS["margin_short", "sell"], world.market.margin_type(code, TODAY), world.market.alert(code, TODAY))
    except margin.Barred:
        return False
    return True


def test_shortable_is_exactly_what_the_order_engine_accepts(world, monkeypatch) -> None:
    _fill(world)
    world.account(cash=10_000_000_000, opened=OPENED)
    monkeypatch.setattr(screen_tools, "MAX_LIMIT", len(CASES))
    text = screen_tools.tool_stock_find({"shortable": True, "limit": len(CASES)}, lambda: sqlite3.connect(world.root / "stock.db"),
                                        lambda: Session(world.stock), TODAY)
    found = {line.split("\t")[0] + "0" for line in text.split("\n")[3:]}
    assert found == {code for code in CASES if _allowed(world, code)} == {code for code in CASES if _placed(world, code)}
    assert 0 < len(found) < len(CASES)
