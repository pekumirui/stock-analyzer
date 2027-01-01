from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import pytest
from starlette.testclient import TestClient

import analyst_mcp
import bulk_tools
import log_mcp
import oauth

from app.paper_trade import accounts
from app.paper_trade import db as pt_db

ADMIN_TOKEN = "test-token-for-ci-only"
BASE = "https://kabukpi.com"
PATH = "/analyst/mcp"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
MODERN = "2026-07-28"
ADMIN_ONLY = sorted(set(log_mcp.TOOLS) - log_mcp.ANALYST_TOOLS)
SHOWN = log_mcp.ANALYST_TOOLS | bulk_tools.TOOLS.keys()


@pytest.fixture
def app_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MCP_APP_DIR", str(tmp_path))
    for name in ("MCP_OAUTH_DB", "PAPER_TRADE_DB"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


@pytest.fixture
def ledger(app_dir: Path) -> Path:
    return pt_db.db_path(app_dir)


@pytest.fixture
def tokens(ledger: Path) -> dict[str, str]:
    engine = pt_db.open_engine(ledger)
    return {
        acct: accounts.create(engine, accounts.Opening(acct, acct, date(2026, 12, 16), date(2026, 12, 15), 2900.0))
        for acct in ("claude-1", "gpt-1")
    }


@pytest.fixture
def client(app_dir: Path) -> TestClient:
    return TestClient(analyst_mcp.create_app(app_dir), base_url=BASE)


def _rpc(client: TestClient, token: str, method: str, params: dict | None = None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post(PATH, json=body, headers={"Authorization": f"Bearer {token}"})


def _modern(client: TestClient, token: str, method: str, params: dict | None = None):
    meta = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}
    body = {"jsonrpc": "2.0", "id": 7, "method": method, "params": {**(params or {}), "_meta": meta}}
    headers = {"Authorization": f"Bearer {token}", "MCP-Protocol-Version": MODERN, "Mcp-Method": method}
    if method == "tools/call":
        headers["Mcp-Name"] = (params or {}).get("name", "")
    return client.post(PATH, json=body, headers=headers)


def _reads(ledger: Path) -> list[tuple]:
    with sqlite3.connect(ledger) as conn:
        return conn.execute("SELECT account_id, tool, args, is_error FROM pt_reads ORDER BY read_id").fetchall()


def test_tools_list_is_exactly_the_analyst_tools(client: TestClient, tokens: dict[str, str]) -> None:
    for reply in (_rpc(client, tokens["claude-1"], "tools/list"), _modern(client, tokens["claude-1"], "tools/list")):
        assert reply.status_code == 200
        help_tool, read = reply.json()["result"]["tools"]
        assert (help_tool["name"], read["name"]) == ("tool_help", "read")
        assert set(read["inputSchema"]["properties"]["tool"]["enum"]) == SHOWN
        assert all(t["annotations"]["readOnlyHint"] for t in reply.json()["result"]["tools"])


def test_model_compute_is_offered_for_a_doc_only(client: TestClient, tokens: dict[str, str]) -> None:
    params = {"name": "tool_help", "arguments": {"tool": "model_compute"}}
    result = _modern(client, tokens["claude-1"], "tools/call", params).json()["result"]
    compute = json.loads(result["content"][0]["text"])
    assert compute["inputSchema"]["required"] == ["doc"]
    assert not set(analyst_mcp.SAVED_MODEL_ARGS) & set(compute["inputSchema"]["properties"])
    assert "code" not in compute["description"]
    assert compute["description"] != log_mcp.TOOLS["model_compute"][0]


def test_instructions_name_only_analyst_tools(client: TestClient, tokens: dict[str, str]) -> None:
    text = _rpc(client, tokens["claude-1"], "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]["instructions"]
    assert text.startswith(log_mcp.instructions(log_mcp.ANALYST_TOOLS))
    assert all(name in text for name in bulk_tools.TOOLS)
    assert not [name for name in ADMIN_ONLY if name in text]


@pytest.mark.parametrize("name", ADMIN_ONLY)
def test_admin_tools_do_not_exist_even_by_name(client: TestClient, tokens: dict[str, str], ledger: Path,
                                               monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    ran: list[str] = []
    monkeypatch.setattr(log_mcp, "call_tool_content", lambda n, a: ran.append(n) or ([], False))
    legacy = _rpc(client, tokens["claude-1"], "tools/call", {"name": name, "arguments": {"sql": "SELECT 1"}}).json()
    modern = _modern(client, tokens["claude-1"], "tools/call", {"name": name, "arguments": {}})
    assert legacy["result"] == {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
    assert modern.status_code == 400 and modern.json()["error"]["code"] == -32602
    assert ran == []
    assert _reads(ledger) == [("claude-1", name, json.dumps({"sql": "SELECT 1"}), 1)]


def test_calls_are_recorded_under_the_calling_account(client: TestClient, tokens: dict[str, str], ledger: Path) -> None:
    for acct in ("gpt-1", "claude-1"):
        reply = _rpc(client, tokens[acct], "tools/call", {"name": "model_guide", "arguments": {}}).json()["result"]
        assert reply["isError"] is False and reply["content"][0]["text"]
    assert _reads(ledger) == [("gpt-1", "model_guide", "{}", 0), ("claude-1", "model_guide", "{}", 0)]


@pytest.mark.parametrize("arguments", [{"code": "72030"}, {"code": "72030", "revision": 1}, {}, {"code": "72030", "doc": {}}])
def test_model_compute_refuses_a_saved_model(client: TestClient, tokens: dict[str, str], ledger: Path,
                                             monkeypatch: pytest.MonkeyPatch, arguments: dict) -> None:
    monkeypatch.setattr(log_mcp, "call_model_api", lambda *a, **k: pytest.fail("saved model was read"))
    reply = _rpc(client, tokens["claude-1"], "tools/call", {"name": "model_compute", "arguments": arguments}).json()["result"]
    assert reply["isError"] is True
    assert _reads(ledger)[-1][1:] == ("model_compute", json.dumps(arguments, sort_keys=True), 1)


def _issue(app_dir: Path, audience: str, account_id: str | None) -> str:
    return oauth.OAuthStore(oauth.db_path(app_dir)).issue(oauth.Grant("dcr-1", audience, account_id))["access_token"]


def test_account_token_and_analyst_oauth_token_get_in(client: TestClient, app_dir: Path, tokens: dict[str, str]) -> None:
    assert _rpc(client, tokens["claude-1"], "ping").status_code == 200
    assert _rpc(client, _issue(app_dir, "analyst", "claude-1"), "ping").status_code == 200


def test_who_is_turned_away(client: TestClient, app_dir: Path, ledger: Path, tokens: dict[str, str]) -> None:
    engine = pt_db.open_engine(ledger)
    analyst_gpt = _issue(app_dir, "analyst", "gpt-1")
    refused = {
        "no token": "",
        "unknown token": "pt_not-a-token",
        "MCP_TOKEN": ADMIN_TOKEN,
        "admin oauth token": _issue(app_dir, "admin", None),
        "paper oauth token": _issue(app_dir, "paper", "claude-1"),
        "oauth token of an unknown account": _issue(app_dir, "analyst", "ghost"),
        "token hash": accounts.token_hash(tokens["claude-1"]),
    }
    old = tokens["claude-1"]
    accounts.rotate(engine, "claude-1")
    refused["rotated token"] = old
    accounts.set_status(engine, "gpt-1", "suspended")
    refused["suspended account token"] = tokens["gpt-1"]
    refused["suspended account oauth token"] = analyst_gpt
    for why, token in refused.items():
        reply = _rpc(client, token, "tools/list")
        assert reply.status_code == 401, why
        assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource{PATH}"' in reply.headers["www-authenticate"]
    assert not _reads(ledger)


def test_missing_ledger_turns_everyone_away_without_creating_it(client: TestClient, ledger: Path) -> None:
    assert _rpc(client, "pt_anything", "ping").status_code == 401
    assert not ledger.exists()


def _consent(admin: TestClient, audience: str, token: str):
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    form = {"response_type": "code", "client_id": "dcr-1", "redirect_uri": CALLBACK, "state": "s",
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": f"{BASE}/{audience}/mcp", "token": token}
    return admin.post("/oauth/authorize", data=form, follow_redirects=False), verifier


@pytest.mark.parametrize("audience", ["analyst", "paper"])
def test_consent_takes_an_account_token(app_dir: Path, ledger: Path, tokens: dict[str, str], audience: str) -> None:
    admin = TestClient(log_mcp.create_app(ADMIN_TOKEN), base_url=BASE)
    r, verifier = _consent(admin, audience, tokens["claude-1"])
    assert r.status_code == 302
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    issued = admin.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                                             "code_verifier": verifier, "resource": f"{BASE}/{audience}/mcp"}).json()
    assert oauth.OAuthStore(oauth.db_path(app_dir)).grant(issued["access_token"]) == oauth.Grant("dcr-1", audience, "claude-1")
    analyst = TestClient(analyst_mcp.create_app(app_dir), base_url=BASE)
    assert _rpc(analyst, issued["access_token"], "ping").status_code == (200 if audience == "analyst" else 401)


@pytest.mark.parametrize("why", ["MCP_TOKEN", "suspended", "unknown"])
def test_consent_refuses_anything_but_a_live_account_token(app_dir: Path, ledger: Path, tokens: dict[str, str], why: str) -> None:
    accounts.set_status(pt_db.open_engine(ledger), "gpt-1", "suspended")
    token = {"MCP_TOKEN": ADMIN_TOKEN, "suspended": tokens["gpt-1"], "unknown": "pt_nope"}[why]
    admin = TestClient(log_mcp.create_app(ADMIN_TOKEN), base_url=BASE)
    r, _ = _consent(admin, "analyst", token)
    assert r.status_code == 401


def test_compact_help_and_calls_stay_in_account_scope(client, tokens, ledger, monkeypatch) -> None:
    def run(name, **args):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        headers = {"Authorization": "Bearer " + tokens["gpt-1"]}
        return client.post(PATH, json=body, headers=headers).json()["result"]

    for tool in log_mcp.WRITE_TOOLS:
        assert run("tool_help", tool=tool)["isError"]
        assert run("read", tool=tool)["isError"]
    assert run("tool_help", tool="db_query")["isError"]
    assert run("read", tool="db_query")["isError"]
    compute = json.loads(run("tool_help", tool="model_compute")["content"][0]["text"])
    assert compute["inputSchema"]["required"] == ["doc"]
    assert run("read", tool="model_compute", args={"code": "7203"})["isError"]
    monkeypatch.setattr(log_mcp, "call_tool_content", lambda name, args: ([{"type": "text", "text": "ok"}], False))
    assert not run("read", tool="stock_overview", args={"code": "7203"})["isError"]
    reads = _reads(ledger)
    assert len(reads) == 5 + 2 * len(log_mcp.WRITE_TOOLS)
    assert reads[-1] == ("gpt-1", "stock_overview", json.dumps({"code": "7203"}), 0)
