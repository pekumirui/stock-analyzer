from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.db import SessionLocal, upsert
from app.market.analytics import compute_indicators
from app.market.market_index import rebuild
from app.market.stock_classes import record
from app.models import DailyPrice, Indicator, MarketBreadthDaily, MarketIndexDaily, Stock, StockClassInterval

LAST = date(2026, 12, 22)
OLD, NEW, OTHER = "87290", "87300", "87310"


def _prices(code: str, last: date, n: int, first: float) -> list[dict]:
    days = [last - timedelta(days=i) for i in range(n)][::-1]
    return [{"code": code, "date": d, "close": first + i, "adj_close": first + i, "adj_high": first + i + 1,
             "adj_low": first + i - 1, "volume": 1000.0, "adj_volume": 1000.0, "turnover": 1e6, "market_cap": 100.0}
            for i, d in enumerate(days)]


def _listed(codes: tuple[str, ...]) -> list[dict]:
    return [{"code": c, "sector33": "保険業", "market": "プライム", "scale_category": "-",
             "product_category": "011", "margin_type": "貸借"} for c in codes]


def _build(gap: int, *, delisted: bool) -> tuple[list, list, tuple]:
    start = LAST - timedelta(days=299)
    left = start - timedelta(days=gap - 1)
    with SessionLocal() as db:
        for model in (DailyPrice, Indicator, MarketIndexDaily, MarketBreadthDaily, StockClassInterval):
            db.query(model).delete()
        db.commit()
        upsert(db, Stock, [{"code": c, "name": c, "product_category": "011"} for c in (OLD, NEW, OTHER)])
        record(db, left - timedelta(days=1), _listed((OLD, OTHER)))
        if delisted:
            record(db, left, _listed((OTHER,)))
        record(db, start, _listed((OLD, NEW, OTHER)))
        rows = _prices(NEW, LAST, 300, 100.0)
        upsert(db, DailyPrice, rows + [{**r, "code": OLD} for r in rows] + _prices(OTHER, LAST, 700, 100.0)
               + _prices(OLD, start - timedelta(days=gap), 300, 5000.0))
        compute_indicators(db)
        rebuild(db)
        cols = ("ma50", "ma200", "ma200_slope_1m", "rs_raw", "rs_rank", "stage", "avg_volume_50")
        got = {c: [tuple(getattr(i, k) for k in cols) for i in db.query(Indicator)
                   .filter(Indicator.code == c, Indicator.date >= start).order_by(Indicator.date)] for c in (OLD, NEW)}
        idx = db.get(MarketIndexDaily, ("sector33", "保険業", start))
        up = db.get(MarketBreadthDaily, (start, "プライム"))
        return got[OLD], got[NEW], (idx.n, idx.ret, up.up, up.down)


@pytest.mark.parametrize("gap", [402, 1855])
def test_relisted_code_starts_over_like_a_new_listing(gap) -> None:
    old, new, (n, ret, up, down) = _build(gap, delisted=True)
    assert len(old) == 300
    assert old == new
    assert (n, up, down) == (1, 1, 0) and 0 < ret < 0.01


@pytest.mark.parametrize("gap", [2, 402])
def test_code_that_stays_listed_keeps_its_history_however_long_it_had_no_price(gap) -> None:
    old, new, (n, ret, up, down) = _build(gap, delisted=False)
    assert old != new
    assert old[0][0] is not None and new[0][0] is None
    assert (n, up, down) == (2, 1, 1) and ret < -0.4
