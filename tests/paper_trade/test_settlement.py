from __future__ import annotations

import itertools
import math
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))

from alert_patterns import should_page

from app.paper_trade import orders, settlement, tax, views
from app.paper_trade.db import DividendRight, Position
from tests.paper_trade.conftest import OPENED, SESSIONS, World, jst

CODE = "72030"
OTHER = "67580"
CLOSE = 1000.0
CUM = date(2026, 3, 27)
RECORD = date(2026, 3, 31)
PAY = date(2026, 4, 2)


@pytest.fixture
def w(world: World) -> World:
    for code in (CODE, OTHER):
        world.stock_row(code)
    world.prices(OTHER, 500.0)
    for d in SESSIONS:
        world.bars(OTHER, d, [("09:00", 500.0, 10_000)])
    return world


def _hold(w: World, acct: str, qty: int, avg: int = 900, code: str = CODE) -> None:
    with w.paper.begin() as conn:
        conn.execute(insert(Position).values(account_id=acct, code=code, trade_type="cash", qty=qty, avg_cost=avg,
                                             opened_date=OPENED))


def _place(w: World, acct: str, side: str, qty: int, when, order_type="market", limit=None, code=CODE) -> int:
    return orders.place(w.paper, w.market, acct, orders.OrderRequest(code, side, qty, order_type, limit, "検証"), when)["order_id"]


def _settle(w: World, acct: str, day: date) -> settlement.Outcome:
    return settlement.settle_day(w.paper, w.market, acct, day, w.days(), w.log)


def _cash(w: World, acct: str = "a1") -> int:
    return w.query("SELECT SUM(amount) FROM pt_cash_ledger WHERE account_id = ?", acct)[0][0]


def _plain(w: World) -> None:
    w.prices(CODE, CLOSE)


def test_market_buy_fills_books_cash_position_and_nav(w) -> None:
    _plain(w)
    w.bars(CODE, OPENED, [("09:00", 1000.0, 50), ("09:01", 1010.0, 60), ("09:02", 1020.0, 1_000)])
    acct = w.account(slippage_bps=5.0)
    oid = _place(w, acct, "buy", 100, jst(OPENED, "08:00"))
    out = _settle(w, acct, OPENED)
    price = 1010.0 * 1.0005
    assert out.complete and out.fills == 1
    assert w.query("SELECT qty, base_price, price, bar_time FROM pt_fills") == [(100, 1010.0, price, "2026-03-23 09:01:00.000000")]
    assert w.query("SELECT status, filled_qty, avg_fill_price FROM pt_orders") == [("filled", 100, price)]
    assert w.query("SELECT amount FROM pt_cash_ledger WHERE kind = 'buy'") == [(-math.ceil(Decimal(str(price)) * 100),)]
    assert w.query("SELECT qty, avg_cost, opened_date FROM pt_positions") == [(100, math.ceil(price), "2026-03-23")]
    nav = w.query("SELECT cash, market_value, nav, topix_close FROM pt_daily_nav")
    assert nav == [(_cash(w), 100_000, _cash(w) + 100_000, 2002.0)]
    assert w.query("SELECT order_id FROM pt_cash_ledger WHERE kind = 'buy'") == [(oid,)]


def test_thin_volume_fills_part_and_expires_the_rest(w) -> None:
    _plain(w)
    w.bars(CODE, OPENED, [("09:00", 1000.0, 1_000), ("10:00", 1000.0, 1_500)])
    acct = w.account(participation_rate=0.1)
    _place(w, acct, "buy", 500, jst(OPENED, "08:00"))
    _settle(w, acct, OPENED)
    assert w.query("SELECT status, filled_qty, closed_at FROM pt_orders") == [("expired", 200, "2026-03-23 15:30:00.000000")]
    assert w.query("SELECT qty FROM pt_positions") == [(200,)]


def test_unfilled_limit_orders_expire_and_release_the_reservation(w) -> None:
    _plain(w)
    w.bars(CODE, OPENED, [("09:00", 1000.0, 10_000)])
    acct = w.account(cash=200_000)
    _place(w, acct, "buy", 100, jst(OPENED, "08:00"), "limit", 900.0)
    _settle(w, acct, OPENED)
    assert w.query("SELECT status, filled_qty FROM pt_orders") == [("expired", 0)]
    orders.place(w.paper, w.market, acct, orders.OrderRequest(CODE, "buy", 100, "limit", 1_900.0, "x"), jst(OPENED, "16:00"))


def test_buy_fills_never_exceed_the_reserved_cash(w) -> None:
    _plain(w)
    w.bars(CODE, OPENED, [("09:00", 1_400.0, 10_000)])
    acct = w.account()
    _place(w, acct, "buy", 100, jst(OPENED, "08:00"))
    _settle(w, acct, OPENED)
    assert w.query("SELECT status, filled_qty FROM pt_orders") == [("expired", 0)]
    assert _cash(w) == 10_000_000


def test_sells_book_proceeds_and_settle_tax_both_ways(w) -> None:
    _plain(w)
    acct = w.account()
    _hold(w, acct, 300, avg=900)
    w.bars(CODE, SESSIONS[2], [("09:00", 1000.0, 100_000)])
    w.bars(CODE, SESSIONS[3], [("09:00", 800.0, 100_000)])
    _place(w, acct, "sell", 100, jst(SESSIONS[2], "08:00"))
    _settle(w, acct, SESSIONS[2])
    withheld = tax.annual_tax(10_000)
    assert w.query("SELECT kind, amount FROM pt_cash_ledger WHERE kind != 'deposit' ORDER BY entry_id") == [
        ("sell", 100_000), ("tax_withheld", -withheld)]
    _place(w, acct, "sell", 100, jst(SESSIONS[3], "08:00"))
    _settle(w, acct, SESSIONS[3])
    assert w.query("SELECT kind, amount FROM pt_cash_ledger WHERE entry_id > 3 ORDER BY entry_id") == [
        ("sell", 80_000), ("tax_refund", withheld)]
    assert w.query("SELECT realized, dividends, withheld FROM pt_tax_years") == [(0, 0, 0)]
    assert w.query("SELECT qty, avg_cost FROM pt_positions") == [(100, 900)]


def test_selling_everything_removes_the_position(w) -> None:
    _plain(w)
    acct = w.account()
    _hold(w, acct, 100)
    w.bars(CODE, SESSIONS[2], [("09:00", 1000.0, 100_000)])
    _place(w, acct, "sell", 100, jst(SESSIONS[2], "08:00"))
    _settle(w, acct, SESSIONS[2])
    assert w.query("SELECT * FROM pt_positions") == []


def test_missing_minute_bars_hold_orders_and_alert_until_they_arrive(w) -> None:
    _plain(w)
    acct = w.account()
    oid = _place(w, acct, "buy", 100, jst(OPENED, "08:00"))
    out = _settle(w, acct, OPENED)
    assert out.pending == [oid] and out.nav is None
    assert w.query("SELECT status FROM pt_orders") == [("pending_data",)]
    assert w.query("SELECT * FROM pt_daily_nav") == []
    alert = [line for line in w.logs if "pending_data" in line]
    assert alert and all(should_page("batch", line) for line in alert)
    w.bars(CODE, OPENED, [("09:00", 1000.0, 10_000)])
    assert _settle(w, acct, OPENED).complete
    assert w.query("SELECT status, filled_qty FROM pt_orders") == [("filled", 100)]
    assert len(w.query("SELECT * FROM pt_daily_nav")) == 1


def test_a_limit_order_that_does_not_fill_on_the_late_bars_ends_instead_of_blocking_the_account(w) -> None:
    _plain(w)
    acct = w.account()
    _place(w, acct, "buy", 100, jst(OPENED, "08:00"), "limit", 900.0)
    assert not _settle(w, acct, OPENED).complete
    w.bars(CODE, OPENED, [("09:00", 1000.0, 10_000)])
    assert _settle(w, acct, OPENED).complete
    assert w.query("SELECT status, filled_qty, closed_at FROM pt_orders") == [("expired", 0, "2026-03-23 15:30:00.000000")]
    assert len(w.query("SELECT * FROM pt_daily_nav")) == 1


def test_recovered_day_matches_a_day_that_never_lacked_bars(tmp_path) -> None:
    dumps = []
    for late in (False, True):
        w = World(tmp_path / str(late))
        w.stock_row(CODE)
        _plain(w)
        acct = w.account()
        _place(w, acct, "buy", 200, jst(OPENED, "08:00"))
        if not late:
            w.bars(CODE, OPENED, [("09:00", 1000.0, 300), ("09:05", 1003.0, 5_000)])
        _settle(w, acct, OPENED)
        if late:
            w.bars(CODE, OPENED, [("09:00", 1000.0, 300), ("09:05", 1003.0, 5_000)])
            _settle(w, acct, OPENED)
        dumps.append({k: v for k, v in w.dump().items() if k != "pt_accounts"})
    for d in dumps:
        d["pt_cash_ledger"] = [row[2:] for row in d["pt_cash_ledger"] if row[3] != "deposit"]
    assert dumps[0] == dumps[1]


@pytest.mark.parametrize("volume", [0, None])
def test_no_trades_that_day_expires_instead_of_waiting(w, volume) -> None:
    w.prices(CODE, CLOSE, volume=volume)
    acct = w.account()
    _place(w, acct, "buy", 100, jst(OPENED, "08:00"))
    out = _settle(w, acct, OPENED)
    assert out.complete
    assert w.query("SELECT status FROM pt_orders") == [("expired",)]
    assert not [line for line in w.logs if "pending_data" in line]


def test_settling_a_day_twice_changes_nothing(w) -> None:
    _plain(w)
    w.bars(CODE, OPENED, [("09:00", 1000.0, 10_000)])
    acct = w.account(slippage_bps=5.0)
    _hold(w, acct, 200)
    _place(w, acct, "buy", 100, jst(OPENED, "08:00"))
    _place(w, acct, "sell", 100, jst(OPENED, "08:01"))
    _settle(w, acct, OPENED)
    once = w.dump()
    _settle(w, acct, OPENED)
    assert w.dump() == once


def _split_world(w: World, adj: float, ex_rt: str | None, ex_day: date) -> None:
    for d in SESSIONS:
        if d < ex_day:
            w.price(CODE, d, CLOSE)
        elif d == ex_day:
            w.price(CODE, d, CLOSE * adj, adj=adj, ex_rt=ex_rt)
        else:
            w.price(CODE, d, CLOSE * adj)


@pytest.mark.parametrize("adj,ex_rt,held,qty,avg,fraction", [
    (0.5, "1", 100, 200, 450, Decimal(0)),
    (1 / 3, "1", 100, 300, 300, Decimal(0)),
    (0.2, "1", 150, 750, 180, Decimal(0)),
    (2.0, "2", 300, 150, 1800, Decimal(0)),
    (2.0, "2", 155, 77, 1800, Decimal("0.5")),
    (10.0, "2", 5, 0, None, Decimal("0.5")),
])
def test_splits_and_consolidations_adjust_holdings_on_the_ex_date(w, adj, ex_rt, held, qty, avg, fraction) -> None:
    ex_day = SESSIONS[3]
    _split_world(w, adj, ex_rt, ex_day)
    acct = w.account()
    _hold(w, acct, held, avg=900)
    _settle(w, acct, ex_day)
    _settle(w, acct, ex_day)
    assert w.query("SELECT qty, avg_cost FROM pt_positions") == ([(qty, avg)] if qty else [])
    action = w.query("SELECT kind, qty_before, qty_after, adj_factor FROM pt_corporate_actions")
    assert action == [("split" if adj < 1 else "consolidation", held, qty, adj)]
    lieu = w.query("SELECT amount FROM pt_cash_ledger WHERE kind = 'cash_in_lieu'")
    assert lieu == ([(math.floor(fraction * Decimal(str(CLOSE * adj))),)] if fraction else [])


@pytest.mark.parametrize("ex_rt", [None, "3"])
def test_adjustments_that_are_not_splits_alert_and_leave_holdings(w, ex_rt) -> None:
    ex_day = SESSIONS[3]
    _split_world(w, 0.9, ex_rt, ex_day)
    acct = w.account()
    _hold(w, acct, 100)
    _settle(w, acct, ex_day)
    assert w.query("SELECT qty, avg_cost FROM pt_positions") == [(100, 900)]
    assert any("adj_factor" in line and should_page("batch", line) for line in w.logs)


def test_split_day_expires_orders_placed_before_it_and_uses_the_adjusted_close_for_limits(w) -> None:
    ex_day = SESSIONS[3]
    _split_world(w, 0.5, "1", ex_day)
    w.bars(CODE, ex_day, [("09:00", 600.0, 600.0, 600.0, 600.0, 10_000), ("10:30", 520.0, 10_000)])
    acct = w.account()
    stale = _place(w, acct, "buy", 100, jst(SESSIONS[2], "16:00"))
    fresh = _place(w, acct, "buy", 100, jst(ex_day, "09:30"))
    _settle(w, acct, ex_day)
    rows = {r[0]: r[1:] for r in w.query("SELECT order_id, status, filled_qty, avg_fill_price FROM pt_orders")}
    assert rows[stale] == ("expired", 0, None)
    assert rows[fresh] == ("filled", 100, 520.0)


def test_shares_bought_on_the_ex_date_are_not_split_when_the_day_is_settled_again(w) -> None:
    ex_day = SESSIONS[3]
    _split_world(w, 0.5, "1", ex_day)
    w.bars(CODE, ex_day, [("09:00", 500.0, 10_000)])
    acct = w.account()
    _place(w, acct, "buy", 100, jst(ex_day, "08:00"))
    for _ in range(2):
        _settle(w, acct, ex_day)
        assert w.query("SELECT qty, avg_cost FROM pt_positions") == [(100, 500)]
    assert w.query("SELECT * FROM pt_corporate_actions") == []


def _dividend_world(w: World, raw: dict, document: str = "FYFinancialStatements_Consolidated_JP") -> None:
    _plain(w)
    for d in SESSIONS:
        w.bars(CODE, d, [("09:00", 1000.0, 100_000)])
    w.statement(CODE, date(2025, 5, 10), "FY", date(2025, 3, 31), {"DivFY": "10"})
    w.statement(CODE, PAY, "FY", RECORD, raw, document)


@pytest.mark.parametrize("trade,qty", [(None, 200), ("buy", 300), ("sell", 100)])
def test_dividend_rights_count_the_close_of_the_last_cum_date(w, trade, qty) -> None:
    _dividend_world(w, {"DivFY": "30.5"})
    acct = w.account()
    _hold(w, acct, 200)
    if trade:
        _place(w, acct, trade, 100, jst(CUM, "08:00"))
    for d in SESSIONS[2:]:
        _settle(w, acct, d)
        _settle(w, acct, d)
    assert w.query("SELECT period_end, last_cum_date, qty, per_share, amount, paid_on FROM pt_dividend_rights") == [
        ("2026-03-31", "2026-03-27", qty, 30.5, math.floor(Decimal("30.5") * qty), "2026-04-02")]
    amount = math.floor(Decimal("30.5") * qty)
    realized = 100 * (1000 - 900) if trade == "sell" else 0
    assert w.query("SELECT kind, amount FROM pt_cash_ledger WHERE kind IN ('dividend', 'tax_withheld') AND code = ?",
                   CODE)[-2:] == [("dividend", amount),
                                  ("tax_withheld", tax.annual_tax(realized) - tax.annual_tax(realized + amount))]


def test_buying_after_the_last_cum_date_has_no_right(w) -> None:
    _dividend_world(w, {"DivFY": "30"})
    acct = w.account()
    _place(w, acct, "buy", 100, jst(SESSIONS[7], "08:00"))
    for d in SESSIONS[2:]:
        _settle(w, acct, d)
    assert w.query("SELECT * FROM pt_dividend_rights") == []


@pytest.mark.parametrize("raw,document,paid", [
    ({"DivFY": "25"}, "FYFinancialStatements_Consolidated_JP", (25.0, 2500)),
    ({"DivFY": "0.0"}, "FYFinancialStatements_Consolidated_JP", (0.0, 0)),
    ({"DivFY": ""}, "FYFinancialStatements_Consolidated_JP", None),
    ({"Div2Q": "25"}, "FYFinancialStatements_Consolidated_JP", None),
    ({"DivFY": "25"}, "EarnForecastRevision", None),
])
def test_dividends_are_paid_once_from_the_actual_in_the_statement(w, raw, document, paid) -> None:
    _dividend_world(w, raw, document)
    acct = w.account()
    _hold(w, acct, 100)
    for d in SESSIONS[2:]:
        _settle(w, acct, d)
        _settle(w, acct, d)
    rows = w.query("SELECT per_share, amount FROM pt_dividend_rights")
    assert rows == [paid if paid else (None, None)]
    booked = w.query("SELECT SUM(amount) FROM pt_cash_ledger WHERE kind = 'dividend'")[0][0]
    assert booked == (paid[1] or None if paid else None)


def test_rights_use_the_record_dates_of_the_company(w) -> None:
    _plain(w)
    w.statement(CODE, date(2025, 11, 10), "2Q", date(2025, 9, 30), {"Div2Q": "5"})
    acct = w.account()
    _hold(w, acct, 100)
    for d in SESSIONS[2:]:
        _settle(w, acct, d)
    assert w.query("SELECT * FROM pt_dividend_rights") == []


FLAGS = list(itertools.product((False, True), repeat=5))


@pytest.mark.parametrize("split,buy,sell,disclosed,missing", FLAGS)
def test_one_day_runs_split_fills_rights_payment_expiry_nav_in_order(tmp_path, split, buy, sell, disclosed, missing) -> None:
    w = World(tmp_path)
    w.stock_row(CODE)
    adj = 0.5 if split else 1.0
    for d in SESSIONS:
        close = CLOSE * adj if d >= CUM else CLOSE
        w.price(CODE, d, close, adj=adj if d == CUM else 1.0, ex_rt="1" if split and d == CUM else None)
    price = CLOSE * adj
    if not missing:
        w.bars(CODE, CUM, [("09:30", price, 100_000)])
    w.statement(CODE, date(2025, 5, 10), "FY", date(2025, 3, 31), {"DivFY": "10"})
    if disclosed:
        w.statement(CODE, CUM, "3Q", date(2025, 12, 31), {"Div3Q": "7"}, "3QFinancialStatements_Consolidated_JP")
    acct = w.account()
    _hold(w, acct, 200, avg=900)
    with w.paper.begin() as conn:
        conn.execute(insert(DividendRight).values(account_id=acct, code=CODE, trade_type="cash", period_end=date(2025, 12, 31),
                                                  last_cum_date=date(2025, 12, 26), qty=200))
    if buy:
        _place(w, acct, "buy", 100, jst(CUM, "09:10"))
    if sell:
        _place(w, acct, "sell", 100, jst(CUM, "09:10"))
    out = _settle(w, acct, CUM)
    once = w.dump()
    assert _settle(w, acct, CUM).pending == out.pending
    assert w.dump() == once
    stuck = missing and (buy or sell)
    held = 200 if stuck else int(200 / adj) + 100 * buy - 100 * sell
    assert w.query("SELECT COALESCE(SUM(qty), 0) FROM pt_positions") == [(held,)]
    assert out.complete is (not stuck)
    rights = w.query("SELECT period_end, qty, amount FROM pt_dividend_rights ORDER BY period_end")
    paid = 1400 if disclosed and not stuck else None
    assert rights[0] == ("2025-12-31", 200, paid)
    assert rights[1:] == ([] if stuck else [("2026-03-31", held, None)])
    nav = w.query("SELECT cash, market_value, nav FROM pt_daily_nav")
    assert nav == ([] if stuck else [(_cash(w), round(held * price), _cash(w) + round(held * price))])
    assert w.query("SELECT COUNT(*) FROM pt_orders WHERE status = 'open'") == [(0,)]


def test_a_failure_midway_leaves_the_day_untouched(w, monkeypatch) -> None:
    _plain(w)
    w.bars(CODE, OPENED, [("09:00", 1000.0, 10_000)])
    acct = w.account()
    _place(w, acct, "buy", 100, jst(OPENED, "08:00"))
    before = w.dump()

    def boom(*_args, **_kw):
        raise RuntimeError("crash before NAV")

    monkeypatch.setattr(settlement, "_nav", boom)
    with pytest.raises(RuntimeError):
        _settle(w, acct, OPENED)
    assert w.dump() == before
    monkeypatch.undo()
    _settle(w, acct, OPENED)
    assert w.query("SELECT status FROM pt_orders") == [("filled",)]


def test_settle_through_walks_each_account_in_order_and_stops_at_missing_bars(w) -> None:
    _plain(w)
    stuck = w.account("a1")
    w.account("a2")
    _place(w, stuck, "buy", 100, jst(SESSIONS[3], "08:00"))
    out = settlement.settle_through(w.paper, w.market, SESSIONS[6], w.log)
    assert [(o.account_id, o.day) for o in out] == [("a1", d) for d in SESSIONS[2:4]] + [("a2", d) for d in SESSIONS[2:7]]
    assert w.query("SELECT MAX(date) FROM pt_daily_nav WHERE account_id = 'a1'") == [("2026-03-23",)]
    assert settlement.settle_through(w.paper, w.market, SESSIONS[6], w.log)[0].day == SESSIONS[3]
    w.bars(CODE, SESSIONS[3], [("09:00", 1000.0, 10_000)])
    again = settlement.settle_through(w.paper, w.market, SESSIONS[6], w.log)
    assert [(o.account_id, o.day) for o in again] == [("a1", d) for d in SESSIONS[3:7]]
    assert settlement.settle_through(w.paper, w.market, SESSIONS[6], w.log) == []
    assert w.query("SELECT COUNT(*) FROM pt_daily_nav WHERE account_id = 'a1'") == [(5,)]


def test_settle_through_waits_for_the_daily_prices(world) -> None:
    w = world
    w.stock_row(CODE)
    w.prices(CODE, CLOSE, days=SESSIONS[:4])
    w.account()
    out = settlement.settle_through(w.paper, w.market, SESSIONS[5], w.log)
    assert [o.day for o in out] == list(SESSIONS[2:4])
    assert any("no_prices" in line and should_page("batch", line) for line in w.logs)


def test_holdings_without_a_daily_price_alert_and_keep_the_last_close(w) -> None:
    w.prices(CODE, 1234.0, days=SESSIONS[:3])
    acct = w.account()
    _hold(w, acct, 100)
    _settle(w, acct, SESSIONS[3])
    assert w.query("SELECT market_value FROM pt_daily_nav") == [(123_400,)]
    assert any("stale" in line and CODE in line and should_page("batch", line) for line in w.logs)


@pytest.mark.parametrize("adj,ex_rt,qty", [(0.5, "1", 2000), (2.0, "2", 500), (10.0, "2", 100)])
def test_a_split_day_without_trades_moves_neither_nav_nor_drawdown(w, adj, ex_rt, qty) -> None:
    before, ex_day, untraded, traded = SESSIONS[2:6]
    w.price(CODE, before, 1000.0)
    w.price(CODE, ex_day, None, volume=0, adj=adj, ex_rt=ex_rt)
    w.price(CODE, untraded, None, volume=0)
    w.price(CODE, traded, 1000.0 * adj)
    acct = w.account()
    _hold(w, acct, 1000, avg=1000)
    for d in (before, ex_day, untraded, traded):
        _settle(w, acct, d)
        shown = views.summary(w.paper, w.market, acct, jst(d, "16:00"))
        assert (shown["nav"], shown["last_settled"]["nav"]) == (11_000_000, 11_000_000)
    assert w.query("SELECT qty FROM pt_positions") == [(qty,)]
    assert w.query("SELECT market_value, nav, max_drawdown FROM pt_daily_nav") == [(1_000_000, 11_000_000, 0.0)] * 4
    assert not any("stale" in line for line in w.logs)


def test_nav_tracks_drawdown_and_benchmark(w) -> None:
    for d, close in zip(SESSIONS[2:6], (1000.0, 1200.0, 900.0, 1000.0)):
        w.price(CODE, d, close)
    acct = w.account(cash=1_000_000)
    _hold(w, acct, 1000, avg=1000)
    with w.paper.begin() as conn:
        conn.exec_driver_sql("INSERT INTO pt_cash_ledger (account_id, booked_at, kind, amount, note) "
                             "VALUES ('a1', '2026-03-22 00:00:00', 'withdrawal', -1000000, 'x')")
    for d in SESSIONS[2:6]:
        _settle(w, acct, d)
    rows = w.query("SELECT nav, max_drawdown, topix_return FROM pt_daily_nav ORDER BY date")
    assert [r[0] for r in rows] == [1_000_000, 1_200_000, 900_000, 1_000_000]
    assert [round(r[1], 6) for r in rows] == [0, 0, 0.25, 0.25]
    assert rows[-1][2] == pytest.approx(2005.0 / 2000.0 - 1)


@pytest.mark.parametrize("cum,bench,days,expected", [
    (0.10, 0.02, 30, 0.08),
    (0.10, 0.02, 364, 0.08),
    (0.21, 0.0, 730, 0.1),
    (-0.19, 0.0, 730, -0.1),
    (0.0, 0.21, 730, -0.1),
])
def test_alpha_is_annualized_only_after_a_year(cum, bench, days, expected) -> None:
    assert settlement.annualized_alpha(cum, bench, days) == pytest.approx(expected)


def test_force_liquidation_books_proceeds_tax_and_cancels_sells(w) -> None:
    _plain(w)
    acct = w.account()
    _hold(w, acct, 300, avg=900)
    _place(w, acct, "sell", 100, jst(SESSIONS[3], "08:00"))
    done = settlement.liquidate(w.paper, acct, CODE, 1_100.0, SESSIONS[3], "TOB", jst(SESSIONS[3], "08:30"))
    assert done["proceeds"] == 330_000 and done["realized"] == 60_000 and done["cancelled_sells"] == 1
    assert w.query("SELECT * FROM pt_positions") == []
    assert w.query("SELECT kind, amount FROM pt_cash_ledger WHERE kind != 'deposit' ORDER BY entry_id") == [
        ("liquidation", 330_000), ("tax_withheld", -tax.annual_tax(60_000))]
    assert w.query("SELECT kind, price, qty_before, qty_after FROM pt_corporate_actions") == [("liquidation", 1100.0, 300, 0)]
    with pytest.raises(orders.Rejected):
        settlement.liquidate(w.paper, acct, CODE, 1_100.0, SESSIONS[3], "TOB", jst(SESSIONS[3], "08:31"))
