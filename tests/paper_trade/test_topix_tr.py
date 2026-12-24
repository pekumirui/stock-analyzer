from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import insert

from app.paper_trade import accounts, views
from app.paper_trade.db import DailyNav
from app.paper_trade.settlement import settle_through
from tests.paper_trade.conftest import BENCHMARK, OPENED, SESSIONS, World, jst

BEFORE = SESSIONS[1]
D0, D1, D2 = SESSIONS[2:5]
CODE = "72030"


@pytest.fixture
def w(world: World) -> World:
    world.stock_row(CODE)
    for day, close in zip((BEFORE, D0, D1, D2), (1000.0, 1000.0, 1100.0, 1050.0)):
        world.price(CODE, day, close)
    accounts.create(world.paper, accounts.Opening("a1", "a1", OPENED, BEFORE, BENCHMARK, 1_000_000, 0.0, 1.0))
    world.hold("a1", CODE, 1000, avg_cost=1000)
    return world


def _summary(w: World, day: date) -> dict:
    return views.summary(w.paper, w.market, "a1", jst(day, "22:00"))


def test_history_compares_nav_with_the_total_return_index_from_the_benchmark_date(w) -> None:
    w.topix_tr({SESSIONS[0]: 1.0, BEFORE: 4000.0, D0: 4040.0, D1: 4200.0, D2: 3900.0})
    settle_through(w.paper, w.market, D2, w.log)
    rows = views.nav_history(w.paper, w.market, "a1")
    assert [r["date"] for r in rows] == [d.isoformat() for d in (D0, D1, D2)]
    assert [r["nav"] for r in rows] == [2_000_000, 2_100_000, 2_050_000]
    assert [r["topix_tr_close"] for r in rows] == [4040.0, 4200.0, 3900.0]
    assert [r["topix_tr_return"] for r in rows] == pytest.approx([0.01, 0.05, -0.025])
    assert [r["alpha_annualized_tr"] for r in rows] == pytest.approx([0.99, 1.05, 1.075])
    assert [r["topix_return"] for r in rows] == pytest.approx([0.001, 0.0015, 0.002])
    assert [r["alpha_annualized"] for r in rows] == pytest.approx([0.999, 1.0985, 1.048])
    [last] = views.nav_history(w.paper, w.market, "a1", limit=1)
    assert last == rows[-1]


def test_summary_agrees_with_the_last_settled_day(w) -> None:
    w.topix_tr({BEFORE: 4000.0, D0: 4040.0, D1: 4200.0})
    assert _summary(w, BEFORE)["last_settled"] is _summary(w, BEFORE)["attribution"] is None
    assert _summary(w, BEFORE)["benchmark"] == {"date": BEFORE.isoformat(), "topix_close": 2000.0, "topix_tr_close": 4000.0}
    settle_through(w.paper, w.market, D1, w.log)
    last = _summary(w, D1)["last_settled"]
    assert (last["date"], last["cum_return"]) == (D1.isoformat(), pytest.approx(1.1))
    assert (last["topix_tr_return"], last["excess_return_tr"], last["alpha_annualized_tr"]) == pytest.approx((0.05, 1.05, 1.05))
    assert (last["topix_return"], last["excess_return"]) == pytest.approx((0.0015, 1.0985))


@pytest.mark.parametrize("latest", [{}, {D1: None}])
def test_a_day_without_the_total_return_close_is_null_until_it_arrives(w, latest) -> None:
    w.topix_tr({BEFORE: 4000.0, D0: 4040.0, **latest})
    settle_through(w.paper, w.market, D1, w.log)
    first, last = views.nav_history(w.paper, w.market, "a1")
    assert first["topix_tr_return"] == pytest.approx(0.01)
    assert (last["topix_tr_close"], last["topix_tr_return"], last["alpha_annualized_tr"]) == (None, None, None)
    assert last["topix_return"] == pytest.approx(0.0015)
    shown = _summary(w, D1)
    assert shown["benchmark"]["topix_tr_close"] == 4000.0
    assert [shown["last_settled"][k] for k in ("topix_tr_return", "excess_return_tr", "alpha_annualized_tr")] == [None] * 3
    assert shown["attribution"] is None


def test_without_the_benchmark_day_close_there_is_no_return(w) -> None:
    w.topix_tr({SESSIONS[0]: 3990.0, D0: 4040.0})
    settle_through(w.paper, w.market, D0, w.log)
    [row] = views.nav_history(w.paper, w.market, "a1")
    assert (row["topix_tr_close"], row["topix_tr_return"], row["alpha_annualized_tr"]) == (4040.0, None, None)
    shown = _summary(w, D0)
    assert shown["benchmark"]["topix_tr_close"] is None and shown["last_settled"]["excess_return_tr"] is shown["attribution"] is None


def test_alpha_is_annualized_from_the_opening_day_after_a_year(w) -> None:
    later = OPENED + timedelta(days=730)
    w.topix_tr({BEFORE: 4000.0, later: 4840.0})
    with w.paper.begin() as conn:
        conn.execute(insert(DailyNav).values(account_id="a1", date=later, cash=1_440_000, market_value=0, nav=1_440_000, topix_close=2000.0,
                                             cum_return=0.44, topix_return=0.0, alpha_annualized=0.2, max_drawdown=0.0))
    [row] = views.nav_history(w.paper, w.market, "a1")
    assert (row["topix_tr_return"], row["alpha_annualized_tr"]) == pytest.approx((0.21, 0.1))
