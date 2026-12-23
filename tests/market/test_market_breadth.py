from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.db import SessionLocal, upsert
from app.models import IndexBar, MarketBreadthDaily, Topix

DAYS = [date(2099, 1, 1) + timedelta(days=i) for i in range(70)]
PRIME_UP = [100 + i for i in range(70)]
PRIME_DOWN = [150 - i for i in range(70)]
GROWTH_DAYS = DAYS[-20:]


@pytest.fixture(scope="module")
def body():
    from fastapi.testclient import TestClient

    from app.main import app

    s = SessionLocal()
    try:
        upsert(s, MarketBreadthDaily, [
            {"date": d, "market": "プライム", "up": PRIME_UP[i], "down": PRIME_DOWN[i], "flat": 5,
             "new_high": None if i < 65 else i, "new_low": None if i < 65 else 1,
             "volume": 2_345_678_901, "turnover": 4_567_890_123_456} for i, d in enumerate(DAYS)])
        upsert(s, MarketBreadthDaily, [
            {"date": d, "market": "グロース", "up": 30, "down": 20, "flat": 1, "new_high": 2, "new_low": 3,
             "volume": 1, "turnover": 1} for d in GROWTH_DAYS])
        upsert(s, Topix, [{"date": DAYS[-2], "close": 3785.84}, {"date": DAYS[-1], "close": 3748.34}])
        upsert(s, IndexBar, [{"code": "6000", "date": DAYS[-3], "close": 7060.004}, {"code": "6000", "date": DAYS[-2], "close": 7024.224},
                             {"code": "6095", "date": DAYS[-1], "close": 6500.0}])
    finally:
        s.close()
    return TestClient(app).get("/api/market/breadth").json()


def _ratio(i: int, n: int) -> float:
    return round(sum(PRIME_UP[i - n + 1:i + 1]) / sum(PRIME_DOWN[i - n + 1:i + 1]) * 100, 2)


def test_ratio_is_ups_over_downs_summed_over_the_window(body) -> None:
    assert body["days"] == [25, 15, 10, 6]
    latest = body["markets"]["プライム"][0]
    assert latest["ratios"] == [_ratio(69, 25), _ratio(69, 15), _ratio(69, 10), _ratio(69, 6)]
    assert latest["ratios"][3] == round((sum(range(164, 170)) / sum(range(81, 87))) * 100, 2)


def test_newest_sixty_rows_still_see_older_days_for_the_window(body) -> None:
    rows = body["markets"]["プライム"]
    assert len(rows) == 60
    assert rows[0]["date"] == "2099-03-11" and rows[-1]["date"] == "2099-01-11"
    assert rows[39]["date"] == "2099-01-31" and rows[39]["ratios"][0] == _ratio(30, 25)
    assert rows[-1]["ratios"] == [None, None, _ratio(10, 10), _ratio(10, 6)]


def test_rows_short_of_the_window_have_no_ratio(body) -> None:
    rows = body["markets"]["グロース"]
    assert len(rows) == 20
    assert rows[0]["ratios"] == [None, 150.0, 150.0, 150.0]
    assert rows[-6]["ratios"] == [None, None, None, 150.0]
    assert rows[-5]["ratios"] == [None, None, None, None]


def test_each_market_counts_only_its_own_rows(body) -> None:
    assert set(body["markets"]) == {"プライム", "スタンダード", "グロース"}
    assert body["markets"]["スタンダード"] == []
    assert body["markets"]["グロース"][0]["up"] == 30
    assert body["markets"]["プライム"][0]["up"] == 169


def test_row_carries_topix_change_and_display_units(body) -> None:
    latest, prev, old = body["markets"]["プライム"][0], body["markets"]["プライム"][1], body["markets"]["プライム"][-1]
    assert (latest["topix"], latest["topix_chg"]) == (3748.34, -37.5)
    assert (prev["topix"], prev["topix_chg"]) == (3785.84, None)
    assert (latest["volume"], latest["turnover"]) == (2346, 45679)
    assert (latest["new_high"], latest["new_low"]) == (69, 1)
    assert (old["new_high"], old["new_low"], old["topix"]) == (None, None, None)


def test_row_carries_the_total_return_topix_and_the_latest_day_can_lack_it(body) -> None:
    latest, prev, first, old = (body["markets"]["プライム"][i] for i in (0, 1, 2, -1))
    assert (latest["topix"], latest["topix_tr"], latest["topix_tr_chg"]) == (3748.34, None, None)
    assert (prev["topix_tr"], prev["topix_tr_chg"]) == (7024.22, -35.78)
    assert (first["topix"], first["topix_tr"], first["topix_tr_chg"]) == (None, 7060.0, None)
    assert (old["topix_tr"], old["topix_tr_chg"]) == (None, None)


def test_total_return_topix_of_the_latest_day_appears_once_it_arrives(body) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with SessionLocal() as s:
        upsert(s, IndexBar, [{"code": "6000", "date": DAYS[-1], "close": 7100.0}])
    latest = TestClient(app).get("/api/market/breadth").json()["markets"]["プライム"][0]
    assert (latest["topix_tr"], latest["topix_tr_chg"]) == (7100.0, 75.78)
