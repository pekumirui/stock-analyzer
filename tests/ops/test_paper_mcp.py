from __future__ import annotations

import json
import os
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

from app.paper_trade import accounts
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


@pytest.fixture
def client(world: World) -> TestClient:
    return TestClient(paper_mcp.create_app(world.root, world.market, lambda: NOW), base_url=BASE)


def _rpc(client: TestClient, token: str, method: str, params: dict | None = None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post(PATH, json=body, headers={"Authorization": f"Bearer {token}"})


def _call(client: TestClient, token: str, name: str, **arguments) -> tuple[object, bool]:
    result = _rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
    text = result["content"][0]["text"]
    return (text if result["isError"] else json.loads(text)), result["isError"]


def test_tools_are_the_seven_account_tools(client, tokens) -> None:
    tools = _rpc(client, tokens["claude-1"], "tools/list").json()["result"]["tools"]
    assert [t["name"] for t in tools] == ["get_account_summary", "get_positions", "place_order", "cancel_order",
                                          "list_orders", "list_cash_ledger", "get_nav_history"]
    writes = {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]}
    assert writes == {"place_order", "cancel_order"}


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
    from app.paper_trade.settlement import settle_through

    world.bars(CODE, SESSIONS[2], [("09:00", 1000.0, 100_000)])
    _call(client, tokens["claude-1"], "place_order", code=CODE, side="buy", qty=200, order_type="market", reason="x")
    settle_through(world.paper, world.market, SESSIONS[2], world.log)
    positions, _ = _call(client, tokens["claude-1"], "get_positions")
    assert [(p["code"], p["qty"], p["sellable"]) for p in positions] == [(CODE, 200, 200)]
    history, _ = _call(client, tokens["claude-1"], "get_nav_history")
    assert [h["date"] for h in history] == [SESSIONS[2].isoformat()]
    summary, _ = _call(client, tokens["claude-1"], "get_account_summary")
    assert summary["last_settled"]["date"] == SESSIONS[2].isoformat()
    assert summary["market_value"] == 200_000 and date.fromisoformat(summary["opened_date"]) == SESSIONS[2]
