from __future__ import annotations

from datetime import date

import pytest

from app.db import SessionLocal, upsert
from app.market.market_index import rebuild
from app.market.stock_classes import record
from app.models import DailyPrice, Stock

D0, D1, D2 = date(2099, 1, 5), date(2099, 1, 6), date(2099, 1, 7)

STOCKS = [
    ("91110", "電機A", "電気機器", "プライム", "011"),
    ("91120", "電機B", "電気機器", "グロース", "011"),
    ("91121", "電機B優先", "電気機器", "グロース", "011"),
    ("91130", "電機C", "電気機器", "TOKYO PRO MARKET", "011"),
    ("91140", "電機ETF", "電気機器", "プライム", "014"),
    ("91150", "銀行D", "銀行業", "スタンダード", "011"),
    ("91160", "銀行E", "銀行業", "スタンダード", "011"),
]

PRICES = [
    ("91110", D0, 100, 1e9, 1000), ("91110", D1, 100, 1e9, 1000), ("91110", D2, 110, 2_345_678_901, 1100.4),
    ("91120", D0, 50, 1e8, 300), ("91120", D2, 45, 1e8, 270),
    ("91121", D1, 10, 1e6, 9e6), ("91121", D2, 30, 1e6, 9e6),
    ("91130", D1, 10, 1e6, 9e6), ("91130", D2, 30, 1e6, 9e6),
    ("91140", D1, 10, 1e6, 9e6), ("91140", D2, 30, 1e6, 9e6),
    ("91150", D1, 200, 5e8, 500), ("91150", D2, 210, 5e8, 525),
    ("91160", D2, 80, 0, 40),
]


@pytest.fixture
def body(c):
    s = SessionLocal()
    try:
        rows = [{"code": code, "name": name, "sector33": sec, "market": m, "scale_category": "-",
                 "product_category": pc, "margin_type": "貸借"} for code, name, sec, m, pc in STOCKS]
        upsert(s, Stock, rows)
        record(s, D2, rows)
        upsert(s, DailyPrice, [{"code": code, "date": d, "close": px, "adj_close": px, "volume": 1,
                                "turnover": to, "market_cap": cap} for code, d, px, to, cap in PRICES])
        rebuild(s)
    finally:
        s.close()
    return c.get("/api/market/heatmap").json()


def _rows(body) -> dict[str, list]:
    return {r[0]: r for r in body["stocks"]}


def test_latest_day_rows_carry_return_turnover_and_cap(body) -> None:
    assert body["date"] == "2099-01-07"
    assert _rows(body)["91110"] == ["91110", "電機A", "電気機器", "プライム", 100_000, 2346, 1100]


def test_preferred_etf_and_pro_market_are_left_out(body) -> None:
    assert set(_rows(body)) == {"91110", "91120", "91150", "91160"}


def test_return_uses_the_last_earlier_row_and_is_null_without_one(body) -> None:
    rows = _rows(body)
    assert rows["91120"][4] == -100_000
    assert rows["91160"][4] is None


def test_sector_return_is_the_index_of_the_same_day(body) -> None:
    assert body["sectors"]["電気機器"] == round((1000 * 0.10 + 300 * -0.10) / 1300 * 1e6)
    assert body["sectors"]["銀行業"] == 50_000
