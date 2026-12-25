from __future__ import annotations

import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import pytest
from starlette.testclient import TestClient

import oauth
import paper_mcp

from app.paper_trade import accounts, book
from app.paper_trade.settlement import settle_through
from tests.paper_trade.conftest import SESSIONS, World, jst

ADMIN_TOKEN = "test-token-for-ci-only"
BASE = "https://kabukpi.com"
PATH = "/paper/mcp"
CODE = "72030"
NOW = jst(SESSIONS[2], "08:00")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    w = World(tmp_path / "w")
    monkeypatch.setenv("MCP_APP_DIR", str(w.root))
    monkeypatch.setenv("PAPER_TRADE_DB", str(w.paper_path))
    monkeypatch.delenv("MCP_OAUTH_DB", raising=False)
    w.stock_row(CODE)
    w.prices(CODE, 1000.0)
    return w


@pytest.fixture
def tokens(world: World) -> dict[str, str]:
    return {acct: accounts.create(world.paper, accounts.Opening(acct, acct, SESSIONS[2], SESSIONS[2], 2000.0))
            for acct in ("claude-1", "gpt-1")}


class Clock:
    now = NOW


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(world: World, clock: Clock) -> TestClient:
    return TestClient(paper_mcp.create_app(world.root, world.market, lambda: clock.now), base_url=BASE)


def _rpc(client: TestClient, token: str, method: str, params: dict | None = None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post(PATH, json=body, headers={"Authorization": f"Bearer {token}"})


def _call(client: TestClient, token: str, name: str, **arguments) -> tuple[object, bool]:
    result = _rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
    text = result["content"][0]["text"]
    return (text if result["isError"] else json.loads(text)), result["isError"]


def test_tools_are_the_eight_account_tools(client, tokens) -> None:
    tools = _rpc(client, tokens["claude-1"], "tools/list").json()["result"]["tools"]
    assert [t["name"] for t in tools] == ["get_account_summary", "get_positions", "place_order", "deliver_lot", "cancel_order",
                                          "list_orders", "list_cash_ledger", "get_nav_history"]
    writes = {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]}
    assert writes == {"place_order", "deliver_lot", "cancel_order"}


def test_orders_belong_to_the_calling_account(client, tokens) -> None:
    placed, err = _call(client, tokens["claude-1"], "place_order", code="7203", side="buy", qty=100,
                        order_type="market", reason="決算が良い")
    assert not err and placed["code"] == CODE and placed["session_date"] == SESSIONS[2].isoformat()
    mine, _ = _call(client, tokens["claude-1"], "list_orders")
    theirs, _ = _call(client, tokens["gpt-1"], "list_orders")
    assert [o["order_id"] for o in mine] == [placed["order_id"]] and mine[0]["reason"] == "決算が良い"
    assert theirs == []
    text, err = _call(client, tokens["gpt-1"], "cancel_order", order_id=placed["order_id"])
    assert err and "注文が無い" in text
    done, err = _call(client, tokens["claude-1"], "cancel_order", order_id=placed["order_id"])
    assert not err and done["status"] == "cancelled"


def test_summary_reflects_reservations(client, tokens) -> None:
    placed, _ = _call(client, tokens["claude-1"], "place_order", code=CODE, side="buy", qty=100, order_type="limit",
                      limit_price=990, reason="押し目")
    summary, err = _call(client, tokens["claude-1"], "get_account_summary")
    assert not err
    assert summary["cash"] == 10_000_000
    assert summary["reserved_cash"] == placed["reserved_cash"] == 99_050
    assert summary["buying_power"] == 10_000_000 - 99_050
    assert summary["last_settled"] is None


@pytest.mark.parametrize("arguments,match", [
    ({"code": CODE, "side": "buy", "qty": 50, "order_type": "market", "reason": "x"}, "100 株単位"),
    ({"code": CODE, "side": "sell", "qty": 100, "order_type": "market", "reason": "x"}, "売却可能株数"),
    ({"code": CODE, "side": "buy", "qty": 100, "order_type": "market", "reason": ""}, "reason"),
    ({"code": CODE, "side": "buy", "qty": "100", "order_type": "market", "reason": "x"}, "qty"),
])
def test_rejections_come_back_as_tool_errors(client, tokens, arguments, match) -> None:
    text, err = _call(client, tokens["claude-1"], "place_order", **arguments)
    assert err and match in text


@pytest.mark.parametrize("name,arguments", [
    ("list_orders", {"limit": 0}), ("list_orders", {"since": "yesterday"}), ("list_orders", {"status": "done"}),
    ("list_cash_ledger", {"limit": 1001}), ("get_nav_history", {"since": "2026/03/01"}), ("cancel_order", {"order_id": "1"}),
])
def test_bad_arguments_are_tool_errors(client, tokens, name, arguments) -> None:
    _, err = _call(client, tokens["claude-1"], name, **arguments)
    assert err


def test_ledger_and_nav_history_read_the_account(client, tokens) -> None:
    ledger, _ = _call(client, tokens["claude-1"], "list_cash_ledger")
    assert [(e["kind"], e["amount"]) for e in ledger] == [("deposit", 10_000_000)]
    history, _ = _call(client, tokens["claude-1"], "get_nav_history", since="2026-01-01")
    assert history == []
    positions, _ = _call(client, tokens["claude-1"], "get_positions")
    assert positions == []


def _issue(app_dir: Path, audience: str, account_id: str | None) -> str:
    return oauth.OAuthStore(oauth.db_path(app_dir)).issue(oauth.Grant("dcr-1", audience, account_id))["access_token"]


def test_who_gets_in(client, world, tokens) -> None:
    assert _rpc(client, tokens["claude-1"], "ping").status_code == 200
    assert _rpc(client, _issue(world.root, "paper", "claude-1"), "ping").status_code == 200
    refused = {
        "no token": "",
        "MCP_TOKEN": ADMIN_TOKEN,
        "admin oauth token": _issue(world.root, "admin", None),
        "analyst oauth token": _issue(world.root, "analyst", "claude-1"),
        "unknown account": _issue(world.root, "paper", "ghost"),
    }
    accounts.set_status(world.paper, "gpt-1", "suspended")
    refused["suspended"] = tokens["gpt-1"]
    for why, token in refused.items():
        reply = _rpc(client, token, "tools/list")
        assert reply.status_code == 401, why
        assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource{PATH}"' in reply.headers["www-authenticate"]


def test_place_order_after_settlement_sees_positions(client, world, tokens) -> None:
    world.bars(CODE, SESSIONS[2], [("09:00", 1000.0, 100_000)])
    _call(client, tokens["claude-1"], "place_order", code=CODE, side="buy", qty=200, order_type="market", reason="x")
    settle_through(world.paper, world.market, SESSIONS[2], world.log)
    positions, _ = _call(client, tokens["claude-1"], "get_positions")
    assert [(p["code"], p["qty"], p["sellable"]) for p in positions] == [(CODE, 200, 200)]
    history, _ = _call(client, tokens["claude-1"], "get_nav_history")
    assert [h["date"] for h in history] == [SESSIONS[2].isoformat()]
    summary, _ = _call(client, tokens["claude-1"], "get_account_summary")
    assert summary["last_settled"]["date"] == SESSIONS[2].isoformat()
    assert summary["last_settled"]["topix_tr_return"] is history[0]["topix_tr_return"] is summary["attribution"] is None
    world.topix_tr({SESSIONS[2]: 4000.0})
    settle_through(world.paper, world.market, SESSIONS[3], world.log)
    world.topix_tr({SESSIONS[3]: 4100.0})
    history, _ = _call(client, tokens["claude-1"], "get_nav_history")
    summary, _ = _call(client, tokens["claude-1"], "get_account_summary")
    assert [h["topix_tr_return"] for h in history] == pytest.approx([0.0, 0.025])
    assert summary["benchmark"]["topix_tr_close"] == 4000.0
    assert summary["last_settled"]["topix_tr_return"] == history[-1]["topix_tr_return"]
    split = summary["attribution"]
    assert set(split) == {"days", "exposure", "selection", "average_net_ratio", "selection_volatility"}
    assert (split["days"], split["exposure"]) == (2, pytest.approx((200_000 / summary["initial_cash"] - 1) * 0.025))
    assert split["exposure"] + split["selection"] == pytest.approx(summary["last_settled"]["excess_return_tr"])
    assert summary["market_value"] == 200_000 and date.fromisoformat(summary["opened_date"]) == SESSIONS[2]


def _settle(world, clock, index: int) -> None:
    settle_through(world.paper, world.market, SESSIONS[index], world.log)
    clock.now = jst(SESSIONS[index + 1], "08:00")


def test_short_sale_from_order_to_ledger(client, world, tokens, clock) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    for day in SESSIONS:
        world.fees(day, {CODE: 0.5})
        world.alert("99990", day, "002")
    world.bars(CODE, SESSIONS[2], [("09:00", 1000.0, 100_000)])
    world.bars(CODE, SESSIONS[3], [("09:00", 900.0, 100_000)])

    placed, err = _call(client, me, "place_order", code=CODE, trade_type="margin_short", side="sell", qty=1000, order_type="market",
                        reason="割高")
    assert not err
    assert (placed["trade_type"], placed["margin_rate"], placed["reserved_cash"]) == ("margin_short", 0.3, 0)
    waiting, _ = _call(client, me, "get_account_summary")
    assert waiting["cash"] == waiting["nav"] == 10_000_000
    assert waiting["margin"]["reserved_margin"] == placed["reserved_margin"] == 390_195
    assert waiting["margin"]["margin_power"] == waiting["buying_power"] == 10_000_000 - 390_195
    [order] = _call(client, me, "list_orders")[0]
    assert (order["trade_type"], order["reserved_margin"], order["margin_rate"], order["origin"], order["closed_reason"]) == (
        "margin_short", 390_195, 0.3, "agent", None)

    _settle(world, clock, 2)
    [lot] = _call(client, me, "get_positions")[0]
    assert (lot["trade_type"], lot["qty"], lot["closable"], lot["opened_date"], lot["due_date"]) == (
        "margin_short", 1000, 1000, "2026-03-23", "2026-09-18")
    assert (lot["entry_value"], lot["market_value"], lot["difference"], lot["carry"], lot["unrealized"]) == (999_500, 1_000_000, -500, 31, -531)
    held, _ = _call(client, me, "get_account_summary")
    margin = held["margin"]
    assert held["cash"] == 10_000_000 and held["nav"] == held["last_settled"]["nav"] == 9_999_469
    assert (margin["long_value"], margin["short_value"], margin["gross"], margin["net"]) == (0, 1_000_000, 1_000_000, -1_000_000)
    assert margin["gross_ratio"] == -margin["net_ratio"] == 1_000_000 / 9_999_469
    assert margin["maintenance_ratio"] == held["last_settled"]["maintenance_ratio"] == 9_999_469 / 999_500
    assert margin["margin_call"] is False

    _call(client, me, "place_order", code=CODE, trade_type="margin_short", side="buy", qty=1000, order_type="market", reason="利確")
    assert _call(client, me, "get_positions")[0][0]["closable"] == 0
    _settle(world, clock, 3)
    assert _call(client, me, "get_positions")[0] == []
    after, _ = _call(client, me, "get_account_summary")
    assert after["margin"]["maintenance_ratio"] is None and after["margin"]["gross"] == 0
    ledger, _ = _call(client, me, "list_cash_ledger")
    assert [(e["kind"], e["trade_type"], e["amount"]) for e in reversed(ledger)][1:] == [
        ("margin_settlement", "margin_short", 999_500 - 900_450), ("stock_loan", "margin_short", -62),
        ("lending_premium", "margin_short", -500), ("tax_withheld", "margin_short", -20_007)]
    history, _ = _call(client, me, "get_nav_history")
    assert [(h["margin_short_value"], h["margin_pnl"], h["margin_call"]) for h in history] == [(1_000_000, -531, False), (0, 0, False)]


def test_deliver_lot_from_lot_to_stock_and_back(client, world, tokens, clock) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    for day in SESSIONS:
        world.fees(day)
        world.stops(day)
    bought = world.lot("claude-1", CODE, "margin_long", 300, 240_000, opened=SESSIONS[2])
    sold = world.lot("claude-1", CODE, "margin_short", 200, 220_000, opened=SESSIONS[2])
    clock.now = jst(SESSIONS[2], "16:00")
    text, err = _call(client, me, "deliver_lot", lot_id=str(bought), qty=300, reason="x")
    assert err and "lot_id は整数" in text
    text, err = _call(client, me, "deliver_lot", lot_id=sold, qty=200, reason="x")
    assert err and "現物が足りない" in text
    placed, err = _call(client, me, "deliver_lot", lot_id=bought, qty=300, reason="長く持つ")
    assert not err and placed == {
        "order_id": placed["order_id"], "action": "現引き", "lot_id": bought, "code": CODE, "trade_type": "margin_long", "qty": 300,
        "cash_change": -240_036, "reserved_cash": 240_036, "session_date": "2026-03-24", "cancel_until": "2026-03-24T06:29:59+09:00",
        "settles_on": "2026-03-26"}
    rows, _ = _call(client, me, "get_positions")
    assert [(r["lot_id"], r["closable"], r["deliverable"]) for r in rows] == [(bought, 0, 0), (sold, 200, 0)]
    assert _call(client, me, "get_account_summary")[0]["reserved_cash"] == 240_036
    _settle(world, clock, 3)
    stock, lot = _call(client, me, "get_positions")[0]
    assert (stock["qty"], stock["avg_cost"], stock["sellable"], lot["deliverable"]) == (300, 801, 300, 200)
    assert _call(client, me, "get_account_summary")[0]["margin"]["undelivered_margin"] == 72_000
    placed, _ = _call(client, me, "deliver_lot", lot_id=sold, qty=200, reason="手じまい")
    assert (placed["action"], placed["cash_change"], placed["cancel_until"]) == ("現渡し", 219_980, None)
    assert _call(client, me, "get_positions")[0][0]["sellable"] == 100
    _settle(world, clock, 4)
    assert [(p["trade_type"], p["qty"]) for p in _call(client, me, "get_positions")[0]] == [("cash", 100)]
    ledger, _ = _call(client, me, "list_cash_ledger")
    assert [(e["kind"], e["amount"]) for e in reversed(ledger)][1:] == [
        ("take_delivery", -240_000), ("margin_interest", -36), ("make_delivery", 220_000), ("stock_loan", -20), ("tax_withheld", -12_144)]
    done, _ = _call(client, me, "list_orders", status="filled")
    assert [(o["order_type"], o["lot_id"], o["avg_fill_price"], o["fills"]) for o in done[:2]] == [
        ("deliver", sold, 1100.0, []), ("deliver", bought, 800.0, [])]


def test_an_order_without_trade_type_is_cash(client, tokens) -> None:
    placed, _ = _call(client, tokens["claude-1"], "place_order", code=CODE, side="buy", qty=100, order_type="market", reason="x")
    [order] = _call(client, tokens["claude-1"], "list_orders")[0]
    assert (placed["trade_type"], order["trade_type"], order["margin_rate"]) == ("cash", "cash", None)


@pytest.mark.parametrize("margin_type,alert,arguments,match", [
    ("信用", None, {}, "貸借区分が信用"),
    ("貸借", ("001", 0, 1), {}, "売り禁"),
    ("貸借", ("006", 1, 0), {}, "4 次"),
    ("貸借", None, {"qty": 5_100}, "51 単元"),
    ("貸借", None, {"qty": 40_000, "order_type": "limit", "limit_price": 1000}, "委託保証金余力が足りない"),
    ("貸借", None, {"side": "buy"}, "返済できる建玉が足りない"),
    ("貸借", None, {"trade_type": "margin"}, "trade_type は"),
])
def test_margin_rejections_say_why(client, world, tokens, margin_type, alert, arguments, match) -> None:
    world.margin_type(CODE, margin_type)
    if alert:
        world.alert(CODE, SESSIONS[1], alert[0], restricted=alert[1], jsf=alert[2])
    order = {"code": CODE, "trade_type": "margin_short", "side": "sell", "qty": 100, "order_type": "market", "reason": "x", **arguments}
    text, err = _call(client, tokens["claude-1"], "place_order", **order)
    assert err and match in text


@pytest.mark.parametrize("at", ["08:00", "10:00", "16:00"])
def test_summary_power_is_the_power_place_order_checks(client, world, tokens, clock, at) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    world.lot("claude-1", CODE, "margin_long", 10_000, 10_000_000, opened=SESSIONS[2])
    settle_through(world.paper, world.market, SESSIONS[2], world.log)
    clock.now = jst(SESSIONS[3], at)
    margin = _call(client, me, "get_account_summary")[0]["margin"]
    order = {"code": CODE, "trade_type": "margin_long", "side": "buy", "order_type": "limit", "limit_price": 1000, "reason": "x"}
    text, err = _call(client, me, "place_order", qty=1_000_000, **order)
    assert err and int(re.search(r"余力 ([\d,]+) 円", text)[1].replace(",", "")) == margin["margin_power"]
    most = int(margin["opening_capacity"] / 1000.5) // 100 * 100
    assert _call(client, me, "place_order", qty=most + 100, **order)[1]
    assert not _call(client, me, "place_order", qty=most, **order)[1]


def test_closable_shares_come_off_the_oldest_lot_first(client, world, tokens, clock) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    world.lot("claude-1", CODE, "margin_long", 300, 300_000, opened=SESSIONS[2])
    world.lot("claude-1", CODE, "margin_long", 200, 200_000, opened=SESSIONS[3])
    world.lot("claude-1", CODE, "margin_short", 100, 100_000, opened=SESSIONS[2])
    clock.now = jst(SESSIONS[4], "08:00")
    _call(client, me, "place_order", code=CODE, trade_type="margin_long", side="sell", qty=400, order_type="market", reason="x")
    rows, _ = _call(client, me, "get_positions")
    assert [(r["trade_type"], r["qty"], r["closable"]) for r in rows] == [
        ("margin_long", 300, 0), ("margin_short", 100, 100), ("margin_long", 200, 100)]


def test_margin_call_shows_in_every_view_and_leaves_no_room_to_open(client, world, tokens, clock) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    world.lot("claude-1", CODE, "margin_long", 20_000, 20_000_000, opened=SESSIONS[2])
    with world.stock.begin() as conn:
        conn.exec_driver_sql("UPDATE daily_prices SET close = 600 WHERE date = ?", (SESSIONS[2].isoformat(),))
    _settle(world, clock, 2)
    summary, _ = _call(client, me, "get_account_summary")
    assert summary["margin"]["margin_call"] is True and summary["margin"]["opening_capacity"] == 0
    assert summary["last_settled"]["maintenance_ratio"] < 0.2
    assert _call(client, me, "get_nav_history")[0][-1]["margin_call"] is True
    [forced] = _call(client, me, "list_orders", status="open")[0]
    assert (forced["origin"], forced["trade_type"], forced["side"], forced["qty"]) == ("margin_call", "margin_long", "sell", 20_000)
    text, err = _call(client, me, "cancel_order", order_id=forced["order_id"])
    assert err and "追証" in text
    text, err = _call(client, me, "place_order", code=CODE, side="buy", qty=100, order_type="market", reason="x")
    assert err and "追証" in text


def test_a_regulation_after_the_order_leaves_its_reason(client, world, tokens, clock) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    world.bars(CODE, SESSIONS[2], [("09:00", 1000.0, 100_000)])
    _call(client, me, "place_order", code=CODE, trade_type="margin_short", side="sell", qty=100, order_type="market", reason="x")
    world.alert(CODE, SESSIONS[2], "001", jsf=1)
    _settle(world, clock, 2)
    [order] = _call(client, me, "list_orders")[0]
    assert (order["status"], order["filled_qty"]) == ("expired", 0) and "売り禁" in order["closed_reason"]


@pytest.mark.parametrize("close,adj_factor,ex_rt,qty_after", [(500.0, 0.5, "1", 2000), (10_000.0, 10.0, "2", 100)])
def test_nav_holds_between_the_ex_date_close_and_the_settlement(client, world, tokens, clock, close, adj_factor, ex_rt, qty_after) -> None:
    me = tokens["claude-1"]
    with world.stock.begin() as conn:
        conn.exec_driver_sql("DELETE FROM daily_prices WHERE date > ?", (SESSIONS[2].isoformat(),))
    world.hold("claude-1", CODE, 1000, 900, opened=SESSIONS[2])
    _settle(world, clock, 2)
    cum = _call(client, me, "get_account_summary")[0]
    world.price(CODE, SESSIONS[3], close, adj=adj_factor, ex_rt=ex_rt)
    clock.now = jst(SESSIONS[3], "19:00")
    evening = _call(client, me, "get_account_summary")[0]
    [waiting] = _call(client, me, "get_positions")[0]
    _settle(world, clock, 3)
    settled = _call(client, me, "get_account_summary")[0]
    [split] = _call(client, me, "get_positions")[0]
    for shown in (cum, evening, settled):
        assert (shown["market_value"], shown["nav"]) == (1_000_000, 11_000_000)
        assert (shown["margin"]["gross"], shown["margin"]["net"]) == (1_000_000, 1_000_000)
    assert (waiting["qty"], waiting["close"], waiting["close_date"], waiting["unrealized"]) == (1000, 1000.0, SESSIONS[3].isoformat(), 100_000)
    assert (split["qty"], split["close"], split["market_value"], split["unrealized"]) == (qty_after, close, 1_000_000, 100_000)


def test_negative_cash_leaves_no_room_to_open(client, world, tokens) -> None:
    me = tokens["claude-1"]
    world.margin_type(CODE, "貸借")
    world.hold("claude-1", CODE, 10_000, 900, opened=SESSIONS[2])
    with world.paper.begin() as conn:
        book.post(conn, "claude-1", NOW.replace(tzinfo=None), "margin_settlement", -10_050_000, CODE, trade_type="margin_long")
    margin = _call(client, me, "get_account_summary")[0]["margin"]
    assert (margin["cash_power"], margin["margin_power"], margin["opening_capacity"]) == (-50_000, 7_950_000, 0)
    text, err = _call(client, me, "place_order", code=CODE, trade_type="margin_long", side="buy", qty=100, order_type="limit",
                      limit_price=1000, reason="x")
    assert err and "余力 -50,000 円" in text
