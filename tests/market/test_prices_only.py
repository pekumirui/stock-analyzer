from __future__ import annotations

import os
import sys
from datetime import date
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("JQUANTS_API_KEY", "test-key")

from app.market.ingest import run_daily
from app.models import Base, DailyPrice, Statement, Stock, Topix
from jobs.market import run_batch
from tests.market.no_feeds import NoFeeds

DAY = date(2026, 11, 24)
PRIOR = date(2026, 11, 20)
N = 40


def _client(n: int, calls: list[str], *, topix: bool = True):
    class JQ(NoFeeds):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def bars_daily(self, date=None):
            calls.append(f"bars:{date}")
            return [{"Code": f"{i:04d}0", "Date": date, "C": "100", "AdjC": "100", "AdjFactor": "1"}
                    for i in range(n)]

        def valuation(self, date):
            calls.append(f"valuation:{date}")
            return []

        def topix(self, from_=None, to=None):
            calls.append(f"topix:{from_}:{to}")
            return [{"Date": from_, "O": "1", "H": "1", "L": "1", "C": "1"}] if topix else []

    return JQ


@pytest.fixture
def db():
    eng = create_engine("sqlite://", future=True)
    Base.metadata.create_all(eng)
    with sessionmaker(bind=eng, autoflush=False, future=True)() as session:
        session.add_all(DailyPrice(code=f"{i:04d}0", date=PRIOR, close=1.0, adj_close=1.0, adj_factor=1.0)
                        for i in range(N))
        session.commit()
        yield session
    eng.dispose()


def _rows(db, model, day: date = DAY) -> int:
    return db.query(func.count()).select_from(model).filter(model.date == day).scalar()


def test_does_not_take_master_or_statements(db) -> None:
    calls: list[str] = []
    with patch("app.market.ingest.JQuantsClient", _client(N, calls)):
        assert run_daily(db, DAY.isoformat(), prices_only=True) == N + 1
    assert calls == ["bars:2026-11-24", "topix:2026-11-24:2026-11-24", "valuation:2026-11-24"]
    assert (_rows(db, DailyPrice), _rows(db, Topix)) == (N, 1)
    assert db.query(Stock).count() == db.query(Statement).count() == 0


@pytest.mark.parametrize("n,topix,saved", [
    (0, True, 0), (N // 2 - 1, True, 0), (N // 2, True, N // 2), (N, False, 0),
])
def test_writes_prices_only_when_complete(db, capsys, n, topix, saved) -> None:
    with patch("app.market.ingest.JQuantsClient", _client(n, [], topix=topix)):
        got = run_daily(db, DAY.isoformat(), prices_only=True)
    assert got == (saved + 1 if saved else 0)
    assert _rows(db, DailyPrice) == saved
    assert "gap daily_prices" not in capsys.readouterr().out


@pytest.mark.parametrize("n_new,current,extra_args,want", [
    (N + 1, True, [], ["ind", "evt", "mkt", "screen 2026-11-24"]),
    (0, True, [], []),
    (0, False, [], ["ind", "evt", "mkt"]),
    (N + 1, True, ["--no-recompute"], []),
])
def test_batch_recomputes_without_schedule_or_gap(n_new, current, extra_args, want) -> None:
    order: list[str] = []

    def run(db, day=None, *, prices_only=False):
        assert prices_only
        return n_new

    def forbidden(*args, **kwargs):
        raise AssertionError("夜の回だけの処理")

    with patch.object(run_batch.ingest, "run_daily", run), \
            patch.object(run_batch.analytics, "indicators_current", lambda db: current), \
            patch.object(run_batch.market_index, "current", lambda db: True), \
            patch.object(run_batch.analytics, "compute_indicators", lambda db: order.append("ind")), \
            patch.object(run_batch.analytics, "compute_earnings_events", lambda db: order.append("evt")), \
            patch.object(run_batch.market_index, "rebuild", lambda db: order.append("mkt")), \
            patch.object(run_batch, "sync", forbidden), \
            patch.object(run_batch.screen_metrics, "rebuild", lambda db, day: order.append(f"screen {day}") or 1), \
            patch.object(run_batch, "report_price_gap", forbidden), \
            patch.object(sys, "argv", ["run_batch.py", "--prices-only", "--date", "2026-11-24", *extra_args]):
        run_batch.main()
    assert order == want


@pytest.mark.parametrize("n_new", [0, 5])
def test_night_run_rebuilds_screen_metrics_even_without_new_rows(n_new) -> None:
    seen: list[date] = []
    with patch.object(run_batch.ingest, "run_daily", lambda db, **_kw: n_new), \
            patch.object(run_batch.analytics, "indicators_current", lambda db: True), \
            patch.object(run_batch.market_index, "current", lambda db: True), \
            patch.object(run_batch.analytics, "compute_indicators", lambda db: None), \
            patch.object(run_batch.analytics, "compute_earnings_events", lambda db: None), \
            patch.object(run_batch.market_index, "rebuild", lambda db: {}), \
            patch.object(run_batch, "sync", lambda db, day: 0), \
            patch.object(run_batch.screen_metrics, "rebuild", lambda db, day: seen.append(day) or 1), \
            patch.object(run_batch, "report_price_gap", lambda *_a, **_kw: None), \
            patch.object(sys, "argv", ["run_batch.py", "--date", "2026-11-24"]):
        run_batch.main()
    assert seen == [DAY]
