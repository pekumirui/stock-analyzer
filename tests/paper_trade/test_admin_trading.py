from __future__ import annotations

import io
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import insert, update

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

from app.paper_trade import orders
from app.paper_trade.db import MarginLot, Position
from tests.paper_trade.conftest import OPENED, SESSIONS, World, jst
from tools.paper_trade import admin

CODE = "72030"


@pytest.fixture
def w(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(admin, "_market", lambda _args: world.market)
    world.stock_row(CODE, name="トヨタ")
    world.prices(CODE, 1000.0)
    world.account("a1")
    world.account("a2")
    return world


def _run(w: World, *argv: str) -> str:
    out = io.StringIO()
    assert admin.main(["--db", str(w.paper_path), "--oauth-db", str(w.root / "oauth.db"), *argv], out) == 0
    return out.getvalue()


def test_settle_runs_the_nightly_settlement_for_a_date(w) -> None:
    w.bars(CODE, OPENED, [("09:00", 1000.0, 100_000)])
    orders.place(w.paper, w.market, "a1", orders.OrderRequest(CODE, "buy", 100, "market", None, "x"), jst(OPENED, "08:00"))
    text = _run(w, "settle", "--date", SESSIONS[3].isoformat())
    assert "account=a1 day=2026-03-23 fills=1" in text
    assert w.query("SELECT account_id, COUNT(*) FROM pt_daily_nav GROUP BY account_id") == [("a1", 2), ("a2", 2)]
    assert _run(w, "settle", "--date", SESSIONS[3].isoformat()) == ""


def test_settle_reports_orders_waiting_for_bars(w) -> None:
    orders.place(w.paper, w.market, "a1", orders.OrderRequest(CODE, "buy", 100, "market", None, "x"), jst(OPENED, "08:00"))
    text = _run(w, "settle", "--date", OPENED.isoformat())
    assert "WARNING paper_trade pending_data account=a1" in text
    assert "a1 2026-03-23: データ待ち（1 分足か規制の一覧）の注文 [1]" in text


def test_report_lists_accounts_and_positions(w) -> None:
    with w.paper.begin() as conn:
        conn.execute(insert(Position).values(account_id="a1", code=CODE, trade_type="cash", qty=100, avg_cost=900,
                                             opened_date=OPENED))
    _run(w, "settle", "--date", OPENED.isoformat())
    rows = [line.split("\t") for line in _run(w, "report").splitlines()]
    assert rows[0][:6] == ["account_id", "status", "cash", "reserved", "market_value", "nav"]
    assert [r[0] for r in rows[1:]] == ["a1", "a2"]
    assert rows[1][4:7] == ["100000", "10100000", "2026-03-23"]
    a1 = dict(zip(rows[0], rows[1], strict=True))
    assert [a1[k] for k in ("topix_tr", "alpha_ann_tr", "exposure", "selection", "selection_vol")] == [""] * 5
    w.topix_tr({OPENED: 4000.0})
    a1 = dict(zip(rows[0], _run(w, "report", "--id", "a1").splitlines()[1].split("\t")))
    assert (a1["return"], a1["topix_tr"], a1["alpha_ann_tr"]) == ("1.00%", "0.00%", "1.00%")
    assert (a1["exposure"], a1["selection"], a1["selection_vol"], a1["max_dd"]) == ("0.00%", "1.00%", "", "0.00%")
    detail = _run(w, "report", "--id", "a1")
    assert "72030 トヨタ qty=100 avg_cost=900 close=1000.0 value=100000 unrealized=10000" in detail
    assert "a2" not in detail


def test_force_liquidate(w) -> None:
    with w.paper.begin() as conn:
        conn.execute(insert(Position).values(account_id="a1", code=CODE, trade_type="cash", qty=100, avg_cost=900,
                                             opened_date=OPENED))
    text = _run(w, "force-liquidate", "--id", "a1", "--code", "7203", "--price", "1500", "--date", "2026-03-24",
                "--note", "TOB")
    assert "代金 150,000 円、実現損益 60,000 円" in text
    assert w.query("SELECT kind, amount FROM pt_cash_ledger WHERE account_id = 'a1' AND kind = 'liquidation'") == [
        ("liquidation", 150_000)]
    out = io.StringIO()
    assert admin.main(["--db", str(w.paper_path), "force-liquidate", "--id", "a1", "--code", CODE, "--price", "1500",
                       "--note", "TOB"], out) == 1


class EveningOfOpening(datetime):
    @classmethod
    def now(cls, tz=None):
        return jst(OPENED, "22:00")


def test_report_shows_margin_accounts(w, monkeypatch) -> None:
    monkeypatch.setattr(admin, "datetime", EveningOfOpening)
    w.lot("a1", CODE, "margin_short", 1000, 1_100_000, OPENED)
    w.lot("a2", CODE, "margin_long", 100_000, 110_000_000, OPENED)
    _run(w, "settle", "--date", OPENED.isoformat())
    head, *rows = [line.split("\t") for line in _run(w, "report").splitlines()]
    a1, a2 = (dict(zip(head, row)) for row in rows)
    assert (a1["gross"], a1["net"], a1["maintenance"], a1["margin_call"]) == ("9.90%", "-9.90%", "909.09%", "")
    assert a2["margin_call"] == "追証"
    detail = _run(w, "report", "--id", "a1")
    assert "72030 トヨタ margin_short qty=1000 entry_price=1100.0 close=1000.0 value=1000000" in detail
    assert "opened=2026-03-23 due=2026-09-18" in detail


@pytest.mark.parametrize("trade_type,difference", [("margin_long", 50_000), ("margin_short", -50_000)])
def test_force_liquidate_closes_the_lots_of_one_trade_type(w, trade_type, difference) -> None:
    other = {"margin_long": "margin_short", "margin_short": "margin_long"}[trade_type]
    w.lot("a1", CODE, trade_type, 100, 100_000, OPENED)
    w.lot("a1", CODE, other, 200, 200_000, OPENED)
    side = "sell" if trade_type == "margin_long" else "buy"
    orders.place(w.paper, w.market, "a1", orders.OrderRequest(CODE, side, 100, "market", None, "x", trade_type), jst(SESSIONS[3], "08:00"))
    text = _run(w, "force-liquidate", "--id", "a1", "--code", "7203", "--trade-type", trade_type, "--price", "1500", "--date", "2026-03-24",
                "--note", "TOB")
    assert f"の建玉（{trade_type}）100 株を 1500.0 円で清算: 差金 {difference:,} 円" in text and "取り消した返済注文 1 件" in text
    assert w.query("SELECT trade_type, qty FROM pt_margin_lots") == [(other, 200)]
    assert w.query("SELECT amount FROM pt_cash_ledger WHERE kind = 'margin_settlement'") == [(difference,)]
    assert w.query("SELECT status FROM pt_orders WHERE status != 'filled'") == [("cancelled",)]


def test_force_liquidate_clears_a_delisted_short_past_its_due_date(world, monkeypatch, capsys) -> None:
    w = world
    monkeypatch.setattr(admin, "_market", lambda _args: w.market)
    w.stock_row(CODE)
    w.stock_row("67580")
    w.prices(CODE, 1000.0, days=SESSIONS[:4])
    w.prices("67580", 1000.0)
    w.account("a1")
    w.lot("a1", CODE, "margin_short", 1000, 1_000_000, OPENED)
    with w.paper.begin() as conn:
        conn.execute(update(MarginLot).values(due_date=SESSIONS[4]))
    last = SESSIONS[-1]
    _run(w, "settle", "--date", SESSIONS[-2].isoformat())
    assert w.query("SELECT origin, session_date FROM pt_orders WHERE status = 'open'") == [("due", last.isoformat())]
    order = ("force-liquidate", "--id", "a1", "--code", "7203", "--price", "1100", "--date", SESSIONS[-2].isoformat(), "--note", "TOB")
    assert admin.main(["--db", str(w.paper_path), *order]) == 1
    assert "持っていない" in capsys.readouterr().err

    text = _run(w, *order, "--trade-type", "margin_short")

    assert "差金 -100,000 円" in text and "取り消した返済注文 1 件" in text
    assert w.query("SELECT COUNT(*) FROM pt_margin_lots") == [(0,)]
    [(status, reason)] = w.query("SELECT status, closed_reason FROM pt_orders WHERE session_date = ?", last.isoformat())
    assert status == "cancelled" and "TOB" in reason
    assert "WARNING paper_trade stale" not in _run(w, "settle", "--date", last.isoformat())
    assert w.query("SELECT margin_short_value, margin_pnl FROM pt_daily_nav WHERE date = ?", last.isoformat()) == [(0, 0)]
    assert w.query("SELECT COUNT(*) FROM pt_orders WHERE status = 'open'") == [(0,)]


@pytest.mark.parametrize("held", [("cash",), ("margin_long",), ("margin_short",), ("cash", "margin_short"), ("cash", "margin_long", "margin_short")])
def test_stale_names_every_trade_type_that_force_liquidate_needs(world, monkeypatch, held) -> None:
    w = world
    monkeypatch.setattr(admin, "_market", lambda _args: w.market)
    w.stock_row(CODE)
    w.prices(CODE, 1000.0, days=SESSIONS[:3])
    w.prices("67580", 1000.0)
    w.account("a1")
    for trade_type in held:
        if trade_type == "cash":
            w.hold("a1", CODE, 100)
        else:
            w.lot("a1", CODE, trade_type, 100, 100_000, OPENED)
    settle = ("settle", "--date", SESSIONS[3].isoformat())
    [stale] = [line for line in _run(w, *settle).splitlines() if "WARNING paper_trade stale" in line]
    named = re.search(r"trade_type=(\S+) (\S+)の銘柄の日足が無い", stale)
    assert named[1] == ",".join(held)
    assert named[2] == "・".join({"cash": "現物", "margin_long": "買建", "margin_short": "売建"}[t] for t in held)
    for trade_type in named[1].split(","):
        _run(w, "force-liquidate", "--id", "a1", "--code", CODE, "--trade-type", trade_type, "--price", "1000", "--note", "TOB",
             "--date", SESSIONS[3].isoformat())
    assert "stale" not in _run(w, "settle", "--date", SESSIONS[4].isoformat())
