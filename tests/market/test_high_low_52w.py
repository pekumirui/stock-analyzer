from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools
import log_mcp
from app.db import SessionLocal, upsert
from app.market.analytics import compute_indicators
from app.market.market_index import rebuild
from app.market.stock_classes import record
from app.models import DailyPrice, Indicator, MarketBreadthDaily, Stock, Topix

TODAY = date(2026, 12, 22)
YESTERDAY = TODAY - timedelta(days=1)
FIRST_DAY_IN = TODAY - timedelta(days=364)
LAST_DAY_OUT = TODAY - timedelta(days=365)

INSIDE, OUTSIDE, TIE, LISTED_TODAY, LISTED_YESTERDAY = "11110", "22220", "33330", "44440", "55550"
BARS = {
    INSIDE: [(FIRST_DAY_IN, 500, 10), (YESTERDAY, 110, 90), (TODAY, 120, 80)],
    OUTSIDE: [(LAST_DAY_OUT, 500, 10), (YESTERDAY, 110, 90), (TODAY, 120, 80)],
    TIE: [(YESTERDAY, 120, 80), (TODAY, 120, 80)],
    LISTED_TODAY: [(TODAY, 120, 80)],
    LISTED_YESTERDAY: [(YESTERDAY, 110, 90), (TODAY, 120, 80)],
}
HIGH_LOW = {INSIDE: (500, 10), OUTSIDE: (120, 80), TIE: (120, 80), LISTED_TODAY: (120, 80), LISTED_YESTERDAY: (120, 80)}
NEW_EXTREMES = {OUTSIDE, LISTED_YESTERDAY}


@pytest.fixture(scope="module", autouse=True)
def _filled(_fresh_db_per_file):
    db = SessionLocal()
    try:
        upsert(db, Stock, [{"code": code, "name": code, "market": "プライム", "sector33": "機械",
                            "product_category": "011"} for code in BARS])
        record(db, TODAY, [{"code": code, "sector33": "機械", "market": "プライム", "scale_category": "-",
                            "product_category": "011", "margin_type": "貸借"} for code in BARS])
        upsert(db, DailyPrice, [{"code": code, "date": d, "close": 100, "adj_close": 100, "high": hi, "adj_high": hi,
                                 "low": lo, "adj_low": lo, "volume": 1000, "market_cap": 1000}
                                for code, bars in BARS.items() for d, hi, lo in bars])
        upsert(db, Topix, [{"date": d, "open": 100, "close": 100, "high": hi, "low": 90}
                           for d, hi in ((LAST_DAY_OUT, 900), (FIRST_DAY_IN, 500), (TODAY, 120))])
        compute_indicators(db)
        rebuild(db)
    finally:
        db.close()


def test_indicators_and_screener_count_364_days_back(c):
    db = SessionLocal()
    try:
        rows = db.query(Indicator).filter(Indicator.date == TODAY).all()
        assert {r.code: (r.high_52w, r.low_52w) for r in rows} == HIGH_LOW
    finally:
        db.close()
    got = {r["code"]: (r["pct_from_high52"], r["pct_from_low52"]) for r in c.get("/api/screener").json()["results"]}
    assert got == {code: (round((100 / hi - 1) * 100, 1), round((100 / lo - 1) * 100, 1))
                   for code, (hi, lo) in HIGH_LOW.items()}


def test_ranking_and_breadth_agree_on_new_extremes(c):
    db = SessionLocal()
    try:
        day = db.get(MarketBreadthDaily, (TODAY, "プライム"))
        assert (day.new_high, day.new_low) == (len(NEW_EXTREMES), len(NEW_EXTREMES))
    finally:
        db.close()
    for kind in ("high_52w", "low_52w"):
        rows = c.get("/api/ranking/price", params={"kind": kind}).json()["rows"]
        assert {r["code"] for r in rows} == NEW_EXTREMES, kind


@pytest.mark.parametrize("code", HIGH_LOW)
def test_stock_overview_counts_364_days_back(c, code):
    text = earnings_tools.tool_stock_overview(
        {"today": TODAY.isoformat()}, lambda path, params, _timeout: c.get(path, params=params).json(), code)
    hi, lo = HIGH_LOW[code]
    assert f"52週高値 {hi}（" in text and f"52週安値 {lo}（" in text


@pytest.mark.parametrize("day, high", [(TODAY, 500.0), (FIRST_DAY_IN, 900.0)])
def test_market_context_topix_counts_364_days_back(day, high):
    text, err = log_mcp.call_tool("market_context", {"date": day.isoformat()})
    assert not err, text
    assert f"52週高値 {high}（" in text.splitlines()[0]
