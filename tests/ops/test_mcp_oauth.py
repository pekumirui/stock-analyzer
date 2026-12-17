from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import pytest
from starlette.testclient import TestClient

import log_mcp as m
import oauth

ADMIN_TOKEN = "test-token-for-ci-only"
BASE = "https://kabukpi.com"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def app_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MCP_APP_DIR", str(tmp_path))
    monkeypatch.delenv("MCP_OAUTH_DB", raising=False)
    return tmp_path


@pytest.fixture
def client(app_dir: Path) -> TestClient:
    return TestClient(m.create_app(ADMIN_TOKEN), base_url=BASE)


def _legacy(app_dir: Path, now: float) -> Path:
    path = app_dir / oauth.LEGACY_JSON
    path.write_text(json.dumps({
        "access": {
            "old-access": {"exp": now + 3600, "client_id": "dcr-1"},
            "dead-access": {"exp": now - 10, "client_id": "dcr-1"},
        },
        "refresh": {"old-refresh": {"exp": now + 7200, "client_id": "dcr-1"}},
        "clients": {"dcr-1": {"redirect_uris": [CALLBACK], "name": "Claude", "created": 1760000000}},
    }), encoding="utf-8")
    return path


def _ping(client: TestClient, token: str) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    return client.post("/mcp", json=body, headers={"Authorization": f"Bearer {token}"}).status_code


def _rows(path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(path) as conn:
        return conn.execute(sql).fetchall()


def test_default_db_lives_under_data_and_the_env_moves_it(app_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert oauth.db_path(app_dir) == app_dir / "data" / "mcp" / "oauth.db"
    monkeypatch.setenv("MCP_OAUTH_DB", str(app_dir / "elsewhere.db"))
    assert oauth.db_path(app_dir) == app_dir / "elsewhere.db"


def test_reading_never_creates_the_db(client: TestClient, app_dir: Path) -> None:
    assert _ping(client, "no-such-token") == 401
    assert not (app_dir / "data").exists()


def test_legacy_tokens_pass_after_the_import_and_dead_ones_do_not(client: TestClient, app_dir: Path) -> None:
    _legacy(app_dir, time.time())
    assert _ping(client, "old-access") == 401

    assert oauth.import_legacy(app_dir / oauth.LEGACY_JSON, client.app.state.oauth) == (2, 1)

    assert _ping(client, "old-access") == 200
    assert _ping(client, "dead-access") == 401
    r = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": "old-refresh"})
    assert r.status_code == 200
    assert _ping(client, r.json()["access_token"]) == 200
    db = oauth.db_path(app_dir)
    assert _rows(db, "SELECT client_id, name, redirect_uris FROM oauth_clients") == [("dcr-1", "Claude", json.dumps([CALLBACK]))]
    assert _rows(db, "SELECT DISTINCT audience, account_id FROM oauth_tokens") == [("admin", None)]
    assert oct(db.stat().st_mode & 0o777) == "0o600"


def test_the_import_runs_once_so_a_revoked_token_stays_revoked(client: TestClient, app_dir: Path) -> None:
    legacy = _legacy(app_dir, time.time())
    store = client.app.state.oauth
    assert oauth.import_legacy(legacy, store) == (2, 1)
    db = oauth.db_path(app_dir)
    before = _rows(db, "SELECT * FROM oauth_tokens ORDER BY token_hash")

    assert oauth.import_legacy(legacy, store) is None
    assert _rows(db, "SELECT * FROM oauth_tokens ORDER BY token_hash") == before

    client.post("/oauth/revoke", data={"token": "old-access"})
    assert oauth.import_legacy(legacy, store) is None
    assert _ping(client, "old-access") == 401
    assert legacy.is_file()


def test_no_legacy_file_or_a_broken_one_imports_nothing(app_dir: Path) -> None:
    store = oauth.OAuthStore(oauth.db_path(app_dir))
    assert oauth.import_legacy(app_dir / oauth.LEGACY_JSON, store) is None
    (app_dir / oauth.LEGACY_JSON).write_text("{not json", encoding="utf-8")
    assert oauth.import_legacy(app_dir / oauth.LEGACY_JSON, store) is None
    assert not oauth.db_path(app_dir).exists()


@pytest.mark.parametrize("audience", ["analyst", "paper"])
def test_account_tokens_are_401_on_the_admin_mcp(client: TestClient, app_dir: Path, audience: str) -> None:
    store = client.app.state.oauth
    pair = store.issue(oauth.Grant("dcr-1", audience, "acct-1"))
    assert _ping(client, pair["access_token"]) == 401
    assert oauth.verify(pair["access_token"], audience, oauth.db_path(app_dir)) == "acct-1"
    other = "paper" if audience == "analyst" else "analyst"
    assert oauth.verify(pair["access_token"], other, oauth.db_path(app_dir)) is None


def test_verify_never_answers_for_admin_tokens(client: TestClient, app_dir: Path) -> None:
    pair = client.app.state.oauth.issue(oauth.Grant("dcr-1", "admin", None))
    assert _ping(client, pair["access_token"]) == 200
    assert oauth.verify(pair["access_token"], "analyst", oauth.db_path(app_dir)) is None
    assert oauth.verify(pair["refresh_token"], "analyst", oauth.db_path(app_dir)) is None
    with pytest.raises(ValueError):
        oauth.verify(pair["access_token"], "admin", oauth.db_path(app_dir))


def test_a_grant_mixing_admin_and_an_account_cannot_be_stored(client: TestClient) -> None:
    store = client.app.state.oauth
    with pytest.raises(sqlite3.IntegrityError):
        store.issue(oauth.Grant("dcr-1", "admin", "acct-1"))
    with pytest.raises(sqlite3.IntegrityError):
        store.issue(oauth.Grant("dcr-1", "analyst", None))


@pytest.mark.parametrize(("resource", "audience"), [
    ("", "admin"),
    (f"{BASE}/mcp", "admin"),
    (f"{BASE}/mcp/", "admin"),
    (f"{BASE}/analyst/mcp", "analyst"),
    (f"{BASE}/paper/mcp", "paper"),
    ("https://evil.example/mcp", None),
    (f"{BASE}/other", None),
])
def test_resource_picks_the_audience(resource: str, audience: str | None) -> None:
    assert oauth.audience_for(resource, BASE) == audience


def _authorize(client: TestClient, resource: str | None, token: str):
    import base64
    import hashlib
    import secrets

    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"response_type": "code", "client_id": "dcr-1", "redirect_uri": CALLBACK, "state": "s",
         "code_challenge": challenge, "code_challenge_method": "S256"}
    if resource is not None:
        q["resource"] = resource
    return client.post("/oauth/authorize", data={**q, "token": token}, follow_redirects=False), verifier


def _code(r) -> str:
    return parse_qs(urlparse(r.headers["location"]).query)["code"][0]


@pytest.mark.parametrize("resource", [None, f"{BASE}/mcp"])
def test_admin_consent_takes_mcp_token_and_the_token_reaches_mcp(client: TestClient, resource: str | None) -> None:
    r, verifier = _authorize(client, resource, ADMIN_TOKEN)
    assert r.status_code == 302
    form = {"grant_type": "authorization_code", "code": _code(r), "redirect_uri": CALLBACK, "code_verifier": verifier}
    if resource:
        form["resource"] = resource
    tok = client.post("/oauth/token", data=form)
    assert tok.status_code == 200
    assert _ping(client, tok.json()["access_token"]) == 200


@pytest.mark.parametrize("audience", ["analyst", "paper"])
def test_account_consent_shows_the_account_page_and_refuses_mcp_token(client: TestClient, audience: str) -> None:
    resource = f"{BASE}/{audience}/mcp"
    page = client.get("/oauth/authorize", params={
        "response_type": "code", "client_id": "dcr-1", "redirect_uri": CALLBACK,
        "code_challenge": "x" * 43, "code_challenge_method": "S256", "resource": resource,
    })
    assert page.status_code == 200
    assert "口座トークン" in page.text
    assert "MCP_TOKEN" not in page.text
    r, _ = _authorize(client, resource, ADMIN_TOKEN)
    assert r.status_code == 401


def test_unknown_resource_is_refused_at_consent_and_at_the_token_endpoint(client: TestClient) -> None:
    r, _ = _authorize(client, "https://evil.example/mcp", ADMIN_TOKEN)
    assert r.status_code == 400
    r, verifier = _authorize(client, None, ADMIN_TOKEN)
    form = {"grant_type": "authorization_code", "code": _code(r), "redirect_uri": CALLBACK, "code_verifier": verifier}
    assert client.post("/oauth/token", data={**form, "resource": "https://evil.example/mcp"}).json() == {"error": "invalid_target"}
    assert client.post("/oauth/token", data={**form, "resource": f"{BASE}/analyst/mcp"}).json() == {"error": "invalid_target"}


def test_refresh_keeps_the_audience_and_refuses_another(client: TestClient) -> None:
    store = client.app.state.oauth
    pair = store.issue(oauth.Grant("dcr-1", "analyst", "acct-1"))
    r = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": pair["refresh_token"],
                                          "resource": f"{BASE}/mcp"})
    assert r.json() == {"error": "invalid_grant"}
    r = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": pair["refresh_token"]})
    assert r.status_code == 200
    assert store.grant(r.json()["access_token"]) == oauth.Grant("dcr-1", "analyst", "acct-1")


@pytest.mark.parametrize(("path", "resource"), [
    ("/.well-known/oauth-protected-resource", f"{BASE}/mcp"),
    ("/.well-known/oauth-protected-resource/mcp", f"{BASE}/mcp"),
    ("/.well-known/oauth-protected-resource/analyst/mcp", f"{BASE}/analyst/mcp"),
    ("/.well-known/oauth-protected-resource/paper/mcp", f"{BASE}/paper/mcp"),
])
def test_protected_resource_metadata_per_resource(client: TestClient, path: str, resource: str) -> None:
    body = client.get(path).json()
    assert body["resource"] == resource
    assert body["authorization_servers"] == [BASE]


def test_codes_and_tokens_are_stored_only_as_hashes(client: TestClient, app_dir: Path) -> None:
    r, verifier = _authorize(client, None, ADMIN_TOKEN)
    code = _code(r)
    db = oauth.db_path(app_dir)
    assert _rows(db, "SELECT code_hash FROM oauth_codes") == [(oauth.token_hash(code),)]
    tok = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                            "redirect_uri": CALLBACK, "code_verifier": verifier}).json()
    hashes = {h for (h,) in _rows(db, "SELECT token_hash FROM oauth_tokens")}
    assert hashes == {oauth.token_hash(tok["access_token"]), oauth.token_hash(tok["refresh_token"])}
    assert _rows(db, "SELECT count(*) FROM oauth_codes") == [(0,)]


def _seed_topix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stock_db = tmp_path / "stock.db"
    with sqlite3.connect(stock_db) as conn:
        conn.execute("CREATE TABLE topix (date TEXT PRIMARY KEY, close REAL)")
        conn.execute("INSERT INTO topix VALUES ('2026-12-16', 3748.34)")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{stock_db}")
    return stock_db


def test_device_flow_creates_account_and_issues_dual_audience_token(
    app_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_topix(app_dir, monkeypatch)
    client = TestClient(m.create_app(ADMIN_TOKEN), base_url=BASE)

    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["device_authorization_endpoint"] == f"{BASE}/oauth/device/code"
    assert oauth.DEVICE_GRANT_TYPE in meta["grant_types_supported"]

    started = client.post("/oauth/device/code", data={"client_id": "gemini-agent"})
    assert started.status_code == 200
    body = started.json()
    device_code = body["device_code"]
    user_code = body["user_code"]
    assert body["verification_uri"] == f"{BASE}/oauth/device"

    # 平文の device_code は DB に残らない
    db = oauth.db_path(app_dir)
    assert _rows(db, "SELECT device_code_hash FROM oauth_device_codes") == [(oauth.token_hash(device_code),)]

    # 承認前は authorization_pending
    pending = client.post("/oauth/token", data={"grant_type": oauth.DEVICE_GRANT_TYPE, "device_code": device_code})
    assert pending.status_code == 400
    assert pending.json() == {"error": "authorization_pending"}

    # 管理者トークン違いは 401
    bad = client.post("/oauth/device", data={
        "mode": "create", "user_code": user_code, "admin_token": "wrong",
        "account_id": "gemini-fund", "account_name": "Gemini Fund",
    })
    assert bad.status_code == 401

    # 正しい管理者トークンで新規口座開設 + 承認（ハイフン省略・小文字でも通る）
    ok = client.post("/oauth/device", data={
        "mode": "create", "user_code": user_code.replace("-", "").lower(), "admin_token": ADMIN_TOKEN,
        "account_id": "gemini-fund", "account_name": "Gemini Fund",
    })
    assert ok.status_code == 200
    assert "gemini-fund" in ok.text

    # ポーリングでトークン取得（1回限り）
    tok_res = client.post("/oauth/token", data={"grant_type": oauth.DEVICE_GRANT_TYPE, "device_code": device_code})
    assert tok_res.status_code == 200
    tok = tok_res.json()
    assert oauth.verify(tok["access_token"], "analyst", db) == "gemini-fund"
    assert oauth.verify(tok["access_token"], "paper", db) == "gemini-fund"
    assert _ping(client, tok["access_token"]) == 401

    # 再利用は不可
    again = client.post("/oauth/token", data={"grant_type": oauth.DEVICE_GRANT_TYPE, "device_code": device_code})
    assert again.status_code == 400
    assert again.json() == {"error": "expired_token"}

    # refresh_token も analyst/paper 両方の更新に使える
    refreshed = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
    assert refreshed.status_code == 200
    assert oauth.verify(refreshed.json()["access_token"], "paper", db) == "gemini-fund"

    # revoke_account で失効する
    assert client.app.state.oauth.revoke_account("gemini-fund") >= 2
    assert oauth.verify(refreshed.json()["access_token"], "paper", db) is None


def test_device_flow_refuses_admin_resource_and_supports_existing_account_token(
    app_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_topix(app_dir, monkeypatch)
    from datetime import date
    from app.paper_trade import accounts as paper_accounts, db as paper_db

    raw_token = paper_accounts.create(
        paper_db.open_engine(paper_db.db_path(app_dir)),
        paper_accounts.Opening("existing-fund", "Existing", date(2026, 12, 17), date(2026, 12, 16), 3748.34),
    )
    client = TestClient(m.create_app(ADMIN_TOKEN), base_url=BASE)

    assert client.post("/oauth/device/code", data={"resource": f"{BASE}/mcp"}).status_code == 400

    started = client.post("/oauth/device/code").json()
    ok = client.post("/oauth/device", data={"mode": "existing", "user_code": started["user_code"], "token": raw_token})
    assert ok.status_code == 200
    tok = client.post("/oauth/token", data={"grant_type": oauth.DEVICE_GRANT_TYPE, "device_code": started["device_code"]}).json()
    db = oauth.db_path(app_dir)
    assert oauth.verify(tok["access_token"], "analyst", db) == "existing-fund"
    assert oauth.verify(tok["access_token"], "paper", db) == "existing-fund"


def test_authorize_page_can_create_account_with_admin_token(
    app_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_topix(app_dir, monkeypatch)
    client = TestClient(m.create_app(ADMIN_TOKEN), base_url=BASE)
    import base64
    import hashlib
    import secrets

    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {
        "response_type": "code", "client_id": "dcr-1", "redirect_uri": CALLBACK, "state": "s",
        "code_challenge": challenge, "code_challenge_method": "S256", "resource": f"{BASE}/paper/mcp",
    }
    bad = client.post("/oauth/authorize", data={
        **q, "mode": "create", "admin_token": "wrong", "account_id": "web-fund", "account_name": "Web Fund",
    }, follow_redirects=False)
    assert bad.status_code == 401

    ok = client.post("/oauth/authorize", data={
        **q, "mode": "create", "admin_token": ADMIN_TOKEN, "account_id": "web-fund", "account_name": "Web Fund",
    }, follow_redirects=False)
    assert ok.status_code == 302
    tok = client.post("/oauth/token", data={
        "grant_type": "authorization_code", "code": _code(ok), "redirect_uri": CALLBACK,
        "code_verifier": verifier, "resource": f"{BASE}/paper/mcp",
    })
    assert tok.status_code == 200
    assert oauth.verify(tok.json()["access_token"], "paper", oauth.db_path(app_dir)) == "web-fund"


def test_legacy_oauth_db_migrates_audience_check(tmp_path: Path) -> None:
    db = tmp_path / "oauth.db"
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            CREATE TABLE oauth_codes (
                code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, redirect_uri TEXT NOT NULL,
                challenge TEXT NOT NULL, audience TEXT NOT NULL CHECK (audience IN ('admin', 'analyst', 'paper')),
                account_id TEXT, exp REAL NOT NULL, CHECK ((audience = 'admin') = (account_id IS NULL))
            );
            CREATE TABLE oauth_tokens (
                token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
                client_id TEXT NOT NULL, audience TEXT NOT NULL CHECK (audience IN ('admin', 'analyst', 'paper')),
                account_id TEXT, exp REAL NOT NULL, CHECK ((audience = 'admin') = (account_id IS NULL))
            );
        """)
    store = oauth.OAuthStore(db)
    pair = store.issue(oauth.Grant("cli", oauth.ACCOUNT, "migrated-fund"))
    assert oauth.verify(pair["access_token"], "analyst", db) == "migrated-fund"
    assert oauth.verify(pair["access_token"], "paper", db) == "migrated-fund"
