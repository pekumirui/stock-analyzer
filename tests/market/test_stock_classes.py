from __future__ import annotations

import gzip
import json
import random
from datetime import date, timedelta

import pytest

from app.db import SessionLocal
from app.market.ingest import ingest_master
from app.market.stock_classes import BEFORE, OPEN, record
from app.models import StockClassInterval
from tools.market import stock_class_backfill

D1, D2, D3, D4 = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)
PRIME = ("電気機器", "プライム", "TOPIX Core30", "011", "貸借")
STANDARD = ("電気機器", "スタンダード", "TOPIX Small 2", "011", "信用")


def _rows(listed: dict[str, tuple]) -> list[dict]:
    return [{"code": c, "sector33": s, "market": m, "scale_category": sc, "product_category": p, "margin_type": g}
            for c, (s, m, sc, p, g) in listed.items()]


def _raw(day: date, listed: dict[str, tuple]) -> list[dict]:
    return [{"Date": day.isoformat(), "Code": c, "CoName": c, "S33Nm": s, "MktNm": m, "ScaleCat": sc, "ProdCat": p,
             "MrgnNm": g}
            for c, (s, m, sc, p, g) in listed.items()]


def _table(db) -> list[tuple]:
    return sorted((r.code, r.valid_from, r.valid_to, r.market, r.scale_category)
                  for r in db.query(StockClassInterval).all())


@pytest.fixture
def db():
    s = SessionLocal()
    s.query(StockClassInterval).delete()
    s.commit()
    try:
        yield s
    finally:
        s.close()


def test_first_listing_stands_for_every_earlier_day(db) -> None:
    record(db, D2, _rows({"11110": PRIME}))
    assert _table(db) == [("11110", BEFORE, OPEN, "プライム", "TOPIX Core30")]


def test_same_listing_twice_changes_nothing(db) -> None:
    for day in (D1, D2, D2, D3, D3):
        record(db, day, _rows({"11110": PRIME, "22220": STANDARD}))
    assert _table(db) == [("11110", BEFORE, OPEN, "プライム", "TOPIX Core30"),
                          ("22220", BEFORE, OPEN, "スタンダード", "TOPIX Small 2")]


def test_changed_class_closes_the_old_interval_and_opens_one_that_day(db) -> None:
    record(db, D1, _rows({"11110": PRIME}))
    record(db, D3, _rows({"11110": STANDARD}))
    assert _table(db) == [("11110", BEFORE, D3, "プライム", "TOPIX Core30"),
                          ("11110", D3, OPEN, "スタンダード", "TOPIX Small 2")]


def test_changed_margin_type_alone_opens_a_new_interval(db) -> None:
    record(db, D1, _rows({"11110": PRIME}))
    record(db, D3, _rows({"11110": (*PRIME[:-1], "信用")}))
    got = [(r.valid_from, r.valid_to, r.margin_type) for r in
           db.query(StockClassInterval).order_by(StockClassInterval.valid_from)]
    assert got == [(BEFORE, D3, "貸借"), (D3, OPEN, "信用")]


def test_listing_that_drops_a_code_closes_it_and_a_new_code_opens_that_day(db) -> None:
    record(db, D1, _rows({"11110": PRIME}))
    record(db, D2, _rows({"22220": STANDARD}))
    record(db, D4, _rows({"11110": PRIME, "22220": STANDARD}))
    assert _table(db) == [("11110", BEFORE, D2, "プライム", "TOPIX Core30"),
                          ("11110", D4, OPEN, "プライム", "TOPIX Core30"),
                          ("22220", D2, OPEN, "スタンダード", "TOPIX Small 2")]


def test_listing_older_than_the_table_is_ignored(db) -> None:
    record(db, D1, _rows({"11110": PRIME}))
    record(db, D3, _rows({"11110": STANDARD}))
    record(db, D2, _rows({"22220": PRIME}))
    assert _table(db) == [("11110", BEFORE, D3, "プライム", "TOPIX Core30"),
                          ("11110", D3, OPEN, "スタンダード", "TOPIX Small 2")]


def test_corrected_listing_of_the_same_day_leaves_no_empty_interval(db) -> None:
    record(db, D1, _rows({"11110": PRIME}))
    record(db, D2, _rows({"11110": STANDARD, "22220": PRIME}))
    record(db, D2, _rows({"11110": PRIME}))
    assert _table(db) == [("11110", BEFORE, D2, "プライム", "TOPIX Core30"),
                          ("11110", D2, OPEN, "プライム", "TOPIX Core30")]


def test_ingest_master_records_the_listing_and_an_empty_response_changes_nothing(db) -> None:
    responses = [_raw(D3, {"11110": PRIME}), [], _raw(D4, {"11110": STANDARD})]

    class JQ:
        def equities_master(self, date=None):
            return responses.pop(0)

    ingest_master(db, JQ())
    ingest_master(db, JQ())
    assert _table(db) == [("11110", BEFORE, OPEN, "プライム", "TOPIX Core30")]
    ingest_master(db, JQ())
    assert _table(db) == [("11110", BEFORE, D4, "プライム", "TOPIX Core30"),
                          ("11110", D4, OPEN, "スタンダード", "TOPIX Small 2")]


def _history(seed: int) -> list[tuple[date, dict[str, tuple]]]:
    rng = random.Random(seed)  # nosec B311
    classes = [PRIME, STANDARD, ("銀行業", "東証一部", "TOPIX Mid400", "011", "貸借"),
               ("銀行業", "東証一部", "TOPIX Mid400", "011", "信用")]
    out = []
    for i in range(40):
        day = D1 + timedelta(days=i)
        out.append((day, {c: rng.choice(classes) for c in ("11110", "22220", "33330", "44440") if rng.random() < 0.8}))
    return out


@pytest.mark.parametrize("seed", range(5))
def test_intervals_never_overlap_and_give_each_days_listing(db, seed) -> None:
    history = _history(seed)
    for day, listed in history:
        record(db, day, _rows(listed))
        record(db, day, _rows(listed))
    by_code: dict[str, list] = {}
    for r in db.query(StockClassInterval).order_by(StockClassInterval.code, StockClassInterval.valid_from):
        by_code.setdefault(r.code, []).append(r)
    for ivs in by_code.values():
        assert all(r.valid_from < r.valid_to for r in ivs)
        assert all(a.valid_to <= b.valid_from for a, b in zip(ivs, ivs[1:]))
    for day, listed in history:
        held = {c: (r.sector33, r.market, r.scale_category, r.product_category, r.margin_type)
                for c, ivs in by_code.items() for r in ivs if r.valid_from <= day < r.valid_to}
        assert held == listed


def test_backfill_fetches_missing_days_and_builds_what_daily_records_build(db, tmp_path) -> None:
    history = _history(7)
    days = [d.isoformat() for d, _ in history]
    raws = {d.isoformat(): _raw(d, listed) for d, listed in history}
    asked: list[str] = []

    class JQ:
        def equities_master(self, date=None):
            asked.append(date)
            return raws[date]

    with gzip.open(tmp_path / f"{days[0]}.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(raws[days[0]], fh)
    (tmp_path / f"{days[1]}.json.gz").write_bytes(b"broken")
    stock_class_backfill.fetch(JQ(), tmp_path, days)
    assert asked == days[1:]
    stock_class_backfill.fetch(JQ(), tmp_path, days)
    assert asked == days[1:]

    for day, listed in history:
        record(db, day, _rows(listed))
    daily = _table(db)
    record(db, D1 + timedelta(days=100), _rows({"99990": PRIME}))
    assert stock_class_backfill.build(db, tmp_path, days) == len(daily)
    assert _table(db) == daily
