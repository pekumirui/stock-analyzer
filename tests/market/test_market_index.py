from __future__ import annotations

from datetime import date

import pytest

from app.db import SessionLocal, upsert
from app.market.market_index import rebuild
from app.market.stock_classes import record
from app.models import DailyPrice, IndexBar, Indicator, MarketBreadthDaily, MarketIndexDaily, StockClassInterval, Topix

D0, D1, D2 = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)

STOCKS = [
    ("11110", "電気機器", "プライム", "TOPIX Core30", "011"),
    ("22220", "電気機器", "プライム", "TOPIX Small 1", "011"),
    ("22221", "電気機器", "プライム", "-", "011"),
    ("33330", "銀行業", "スタンダード", "-", "011"),
    ("44440", "電気機器", "TOKYO PRO MARKET", "-", "011"),
    ("55550", "電気機器", "プライム", "-", "014"),
    ("66660", "電気機器", "グロース", "TOPIX Small 2", "011"),
]

PRICES = {
    "11110": [(D0, 100, 1000), (D1, 110, 1100), (D2, 99, 990)],
    "22220": [(D0, 50, 3000), (D1, 45, None), (D2, 45, 2700)],
    "22221": [(D0, 10, 9e6), (D1, 30, 9e6), (D2, 30, 9e6)],
    "33330": [(D0, 200, 500), (D1, 200, 500), (D2, 210, 525)],
    "44440": [(D0, 10, 9e6), (D1, 30, 9e6), (D2, 30, 9e6)],
    "55550": [(D0, 10, 9e6), (D1, 30, 9e6), (D2, 30, 9e6)],
    "66660": [(D1, 80, 400), (D2, 100, 500)],
}


def _listing(stocks) -> list[dict]:
    return [{"code": c, "sector33": sec, "market": m, "scale_category": sc, "product_category": pc,
             "margin_type": "貸借"}
            for c, sec, m, sc, pc in stocks]


@pytest.fixture
def db():
    s = SessionLocal()
    s.query(MarketIndexDaily).delete()
    s.query(MarketBreadthDaily).delete()
    s.query(StockClassInterval).delete()
    s.commit()
    record(s, D2, _listing(STOCKS))
    upsert(s, DailyPrice, [{"code": c, "date": d, "close": px, "adj_close": px, "volume": 1000,
                            "turnover": px * 1000, "market_cap": cap}
                           for c, rows in PRICES.items() for d, px, cap in rows])
    try:
        yield s
    finally:
        s.close()


def _ret(db, d, kind, key):
    row = db.get(MarketIndexDaily, (kind, key, d))
    return None if row is None else (pytest.approx(row.ret), row.n)


def test_weights_by_previous_market_cap(db) -> None:
    rebuild(db)
    assert _ret(db, D1, "sector33", "電気機器") == ((1000 * 0.10 + 3000 * -0.10) / 4000, 2)
    assert _ret(db, D1, "market", "プライム") == ((1000 * 0.10 + 3000 * -0.10) / 4000, 2)
    assert _ret(db, D1, "scale", "Core30") == (0.10, 1)
    assert _ret(db, D1, "scale", "Small") == (-0.10, 1)
    assert _ret(db, D2, "sector33", "銀行業") == (0.05, 1)
    assert _ret(db, D2, "market", "スタンダード") == (0.05, 1)


def test_preferred_etf_and_pro_market_are_not_counted(db) -> None:
    rebuild(db)
    keys = {(r.kind, r.key) for r in db.query(MarketIndexDaily).all()}
    assert ("market", "TOKYO PRO MARKET") not in keys
    assert {m for (m,) in db.query(MarketBreadthDaily.market).distinct()} == {"プライム", "スタンダード", "グロース"}
    assert db.get(MarketBreadthDaily, (D1, "プライム")).up == 1


def test_stock_without_previous_value_is_left_out_that_day(db) -> None:
    rebuild(db)
    assert _ret(db, D2, "market", "プライム") == (99 / 110 - 1, 1)
    assert _ret(db, D1, "market", "グロース") is None
    assert _ret(db, D2, "market", "グロース") == (0.25, 1)
    assert _ret(db, D0, "market", "プライム") is None
    assert db.get(MarketBreadthDaily, (D0, "プライム")) is None


def test_breadth_counts_and_sums(db) -> None:
    upsert(db, DailyPrice, [{"code": c, "date": d, "close": px, "adj_close": px, "adj_high": hi, "adj_low": lo,
                             "volume": 1000, "turnover": px * 1000}
                            for c, d, px, hi, lo in [
                                ("11110", D0, 100, 105, 95), ("11110", D1, 110, 111, 100), ("11110", D2, 99, 105, 98),
                                ("22220", D0, 50, 52, 48), ("22220", D1, 45, 52, 44), ("22220", D2, 45, 46, 44),
                                ("22221", D0, 10, 10, 10), ("22221", D1, 30, 30, 30), ("22221", D2, 30, 40, 30)]])
    upsert(db, Indicator, [{"code": "11110", "date": D1, "close": 110}])
    rebuild(db)
    b = db.get(MarketBreadthDaily, (D1, "プライム"))
    assert (b.up, b.down, b.flat, b.new_high, b.new_low) == (1, 1, 0, 1, 1)
    assert (b.volume, b.turnover) == (2000, 110_000 + 45_000)
    b = db.get(MarketBreadthDaily, (D2, "プライム"))
    assert (b.up, b.down, b.flat, b.new_high, b.new_low) == (0, 1, 1, 0, 0)


def test_new_extremes_are_null_before_the_first_indicator_day(db) -> None:
    db.query(Indicator).delete()
    upsert(db, Indicator, [{"code": "11110", "date": D2, "close": 99}])
    rebuild(db)
    b = db.get(MarketBreadthDaily, (D1, "プライム"))
    assert (b.new_high, b.new_low) == (None, None)


def test_rebuild_twice_gives_the_same_rows(db) -> None:
    def rows():
        return sorted((r.date, r.kind, r.key, r.ret, r.n) for r in db.query(MarketIndexDaily).all())

    rebuild(db)
    first = rows()
    rebuild(db)
    assert rows() == first and first


def test_indices_api_lines_up_series_and_topix(db, c) -> None:
    upsert(db, Topix, [{"date": D1, "close": 2000.123}, {"date": D2, "close": 2010.0}])
    upsert(db, IndexBar, [{"code": "0000", "date": D1, "close": 2000.123}, {"code": "6000", "date": D1, "close": 3500.456}])
    rebuild(db)
    body = c.get("/api/market/indices").json()
    assert body["dates"] == ["2026-12-15", "2026-12-16"]
    assert body["topix"] == [2000.12, 2010.0]
    assert body["topix_tr"] == [3500.46, None]
    assert body["series"]["market"]["グロース"] == [None, 250_000]
    assert body["series"]["scale"]["Core30"] == [100_000, -100_000]
    assert set(body["series"]) == {"sector33", "scale", "market"}


def test_each_day_counts_in_that_days_class(db) -> None:
    moved = [("11110", "銀行業", "スタンダード", "TOPIX Small 1", "011") if r[0] == "11110" else r for r in STOCKS]
    record(db, D2, _listing(moved))
    rebuild(db)
    assert _ret(db, D1, "scale", "Core30") == (0.10, 1)
    assert _ret(db, D1, "sector33", "銀行業") == (0.0, 1)
    assert _ret(db, D2, "scale", "Core30") is None
    assert _ret(db, D2, "sector33", "銀行業") == ((500 * 0.05 + 1100 * (99 / 110 - 1)) / 1600, 2)
    assert _ret(db, D2, "market", "プライム") is None
    assert _ret(db, D2, "scale", "Small") == ((1100 * (99 / 110 - 1) + 400 * 0.25) / 1500, 2)


def test_delisted_stock_is_counted_until_it_leaves_the_listing(db) -> None:
    record(db, D2, _listing([r for r in STOCKS if r[0] != "33330"]))
    rebuild(db)
    assert _ret(db, D1, "market", "スタンダード") == (0.0, 1)
    assert _ret(db, D2, "market", "スタンダード") is None


@pytest.mark.parametrize("old, new", [
    ("東証一部", "プライム"), ("東証二部", "スタンダード"), ("JASDAQ スタンダード", "スタンダード"),
    ("マザーズ", "グロース"), ("JASDAQ グロース", "グロース"),
])
def test_markets_before_the_2022_reorganisation_count_as_their_successor(db, old, new) -> None:
    db.query(StockClassInterval).delete()
    record(db, D0, _listing([("33330", "銀行業", old, "-", "011")]))
    record(db, D2, _listing([("33330", "銀行業", new, "-", "011")]))
    rebuild(db)
    assert _ret(db, D1, "market", new) == (0.0, 1)
    assert _ret(db, D2, "market", new) == (0.05, 1)
    assert {k for (k,) in db.query(MarketIndexDaily.key).filter_by(kind="market")} == {new}
