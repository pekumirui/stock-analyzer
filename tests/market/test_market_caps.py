from __future__ import annotations

import csv
import gzip
import io
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))

from alert_patterns import should_page
from app.db import SessionLocal, upsert
from app.models import DailyPrice, ScreenMetric
from tests.market.test_evening_feeds import CODES, DAY, FEEDS, PRIOR, _api, _evening, _reset, _run, _tables
from tools.market import market_cap_backfill

GROSS, NET = 50.0, 40.0
IPO, *REST = CODES
OUT = {DAY: dict.fromkeys(REST, NET)}
VALUATION = "/equities/valuation"
MISSING = {
    "empty": {"net": {}},
    "all-null": {"net": {DAY: {}}},
    "a-few": {"net": {DAY: dict.fromkeys(CODES[:19], NET)}},
    "down": {"broken": VALUATION},
}
missing = pytest.mark.parametrize("answer", MISSING.values(), ids=MISSING)
either_run = pytest.mark.parametrize("args", [["--prices-only"], []], ids=["evening", "night"])


def _three_days_before() -> None:
    _reset()
    with SessionLocal() as db:
        for back in range(3):
            day = date.fromisoformat(PRIOR) - timedelta(days=back)
            upsert(db, DailyPrice, [{"code": c, "date": day, "adj_close": 100.0, "market_cap": NET} for c in CODES])


@pytest.fixture(autouse=True)
def _before_the_day():
    _three_days_before()


def _caps(day: str = DAY) -> dict[str, float | None]:
    with SessionLocal() as db:
        return dict(db.execute(select(DailyPrice.code, DailyPrice.market_cap)
                               .where(DailyPrice.date == date.fromisoformat(day))).all())


def _pages(capsys) -> list[str]:
    return [line for line in capsys.readouterr().out.splitlines() if should_page("batch", line)]


@either_run
def test_market_cap_excludes_treasury_stock_and_falls_back_only_where_there_is_no_value(capsys, args) -> None:
    _run(_api(FEEDS, net=OUT, gross=GROSS), *args)
    assert _caps() == {**dict.fromkeys(REST, NET), IPO: GROSS}
    assert "時価総額40（自己株込み1）" in capsys.readouterr().out


def test_prices_still_come_in_after_the_price_api_drops_the_column() -> None:
    _run(_api(FEEDS, net=OUT))
    assert _caps() == {**dict.fromkeys(REST, NET), IPO: None}


@missing
def test_evening_without_market_caps_leaves_them_to_the_night_run_without_paging(capsys, answer) -> None:
    night = _api(FEEDS, net=OUT, gross=GROSS)
    _run(night)
    alone = _tables()
    _three_days_before()
    capsys.readouterr()
    _evening(_api(FEEDS, gross=GROSS, **answer))
    assert _caps() == dict.fromkeys(CODES)
    with SessionLocal() as db:
        assert set(db.scalars(select(ScreenMetric.price_date))) == {date.fromisoformat(DAY)}
    assert _pages(capsys) == []
    _run(night)
    assert _tables() == alone


@missing
def test_night_without_market_caps_keeps_the_prices_and_pages(capsys, answer) -> None:
    with pytest.raises(SystemExit):
        _run(_api(FEEDS, gross=GROSS, **answer))
    assert _caps() == dict.fromkeys(CODES)
    assert _pages(capsys) == [f"gap daily_prices market_cap date={DAY} count=0 prior_median=40 prior_days=3"]


@missing
def test_night_failure_keeps_what_the_evening_run_took(capsys, answer) -> None:
    _evening(_api(FEEDS, net=OUT, gross=GROSS))
    taken = _caps()
    _run(_api(FEEDS, gross=GROSS, **answer))
    assert _caps() == taken
    assert _pages(capsys) == []


@either_run
def test_next_run_fills_the_day_before_because_it_is_the_weight_of_the_index(args) -> None:
    with SessionLocal() as db:
        db.execute(update(DailyPrice).where(DailyPrice.date == date.fromisoformat(PRIOR)).values(market_cap=None))
        db.commit()
    _run(_api(FEEDS, net={**OUT, PRIOR: dict.fromkeys(REST, NET)}, gross=GROSS), *args)
    assert _caps(PRIOR) == {**dict.fromkeys(REST, NET), IPO: None}


def _file(days: dict[str, dict[str, float | None]]) -> bytes:
    out = io.StringIO()
    w = csv.DictWriter(out, ["Date", "Code", "PER", "MktCap"])
    w.writeheader()
    w.writerows({"Date": d, "Code": c, "PER": 1, "MktCap": "" if v is None else v}
                for d, caps in days.items() for c, v in caps.items())
    return gzip.compress(out.getvalue().encode())


class Bulk:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.taken: list[str] = []

    def bulk_files(self, endpoint: str) -> list[dict]:
        return [{"Key": f"equities/valuation/{k}", "Size": len(v)} for k, v in self.files.items()]

    def bulk_url(self, key: str) -> str:
        return key

    def get(self, url: str) -> bytes:
        name = url.rsplit("/", 1)[-1]
        self.taken.append(name)
        return self.files[name]


def _rows_without_caps(db) -> list:
    return db.execute(select(*(c for c in DailyPrice.__table__.columns if c.name != "market_cap"))
                      .order_by(DailyPrice.code, DailyPrice.date)).all()


def test_backfill_changes_only_market_caps_and_goes_on_from_where_it_stopped(tmp_path) -> None:
    older, oldest = (str(date.fromisoformat(PRIOR) - timedelta(days=n)) for n in (1, 2))
    bulk = Bulk({
        "equities_valuation_202611.csv.gz": _file({older: {**dict.fromkeys(REST, 7.0), IPO: None, "99990": 1.0}}),
        "equities_valuation_20261221.csv.gz": _file({PRIOR: dict.fromkeys(CODES, 8.0)}),
    })
    paths = market_cap_backfill.fetch(bulk, tmp_path, bulk.get)
    paths[1].write_bytes(b"half")
    assert market_cap_backfill.fetch(bulk, tmp_path, bulk.get) == paths
    assert bulk.taken == [paths[0].name, paths[1].name, paths[1].name]
    with SessionLocal() as db:
        before = _rows_without_caps(db)
        assert market_cap_backfill.apply(db, paths, write=False)[0] == 79
        assert _caps(older) == dict.fromkeys(CODES, NET)
        assert market_cap_backfill.apply(db, paths[:1], write=True)[0] == 39
        n, done = market_cap_backfill.apply(db, paths, write=True)
        assert (n, {str(d) for d in done}) == (40, {older, PRIOR})
        assert _rows_without_caps(db) == before
    assert _caps(older) == {**dict.fromkeys(REST, 7.0), IPO: NET}
    assert _caps(PRIOR) == dict.fromkeys(CODES, 8.0)
    assert _caps(oldest) == dict.fromkeys(CODES, NET)


def test_backfill_leaves_a_day_whose_file_has_almost_no_values(tmp_path) -> None:
    bulk = Bulk({"equities_valuation_20261221.csv.gz": _file({PRIOR: dict.fromkeys(CODES[:19], 8.0)})})
    paths = market_cap_backfill.fetch(bulk, tmp_path, bulk.get)
    with SessionLocal() as db:
        assert market_cap_backfill.apply(db, paths, write=True) == (0, set())
    assert _caps(PRIOR) == dict.fromkeys(CODES, NET)
