from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

CLIENT_ID = "stock-analyzer"
SCOPE = "mcp"
ACCESS_TTL = 30 * 24 * 3600
REFRESH_TTL = 90 * 24 * 3600
CODE_TTL = 300
DEFAULT_DB = Path("data") / "mcp" / "oauth.db"
LEGACY_JSON = ".mcp-oauth.json"
ADMIN = "admin"
RESOURCE_PATHS: dict[str, str] = {ADMIN: "/mcp", "analyst": "/analyst/mcp", "paper": "/paper/mcp"}
PR_METADATA = "/.well-known/oauth-protected-resource"
CONSENT_COPY: dict[str, tuple[str, str, str]] = {
    ADMIN: (
        "ログ MCP の接続許可",
        "クライアントが stock-analyzer のログ MCP に接続しようとしています。GitHub secret と同じ <code>MCP_TOKEN</code> を入れて許可してください。",
        "MCP_TOKEN",
    ),
    "analyst": (
        "分析用 MCP の接続許可",
        "クライアントが stock-analyzer の分析用 MCP に接続しようとしています。口座トークンを入れて許可してください。",
        "口座トークン",
    ),
    "paper": (
        "注文用 MCP の接続許可",
        "クライアントが stock-analyzer の注文用 MCP に接続しようとしています。口座トークンを入れて許可してください。",
        "口座トークン",
    ),
}

_AUDIENCE_SQL = "audience TEXT NOT NULL CHECK (audience IN (" + ", ".join(f"'{a}'" for a in RESOURCE_PATHS) + "))"
_ACCOUNT_CHECK = f"CHECK ((audience = '{ADMIN}') = (account_id IS NULL))"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    redirect_uris TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    challenge TEXT NOT NULL,
    {_AUDIENCE_SQL},
    account_id TEXT,
    exp REAL NOT NULL,
    {_ACCOUNT_CHECK}
);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
    client_id TEXT NOT NULL,
    {_AUDIENCE_SQL},
    account_id TEXT,
    exp REAL NOT NULL,
    {_ACCOUNT_CHECK}
);
CREATE TABLE IF NOT EXISTS oauth_imports (
    source TEXT PRIMARY KEY,
    imported_at INTEGER NOT NULL,
    tokens INTEGER NOT NULL,
    clients INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class Grant:
    client_id: str
    audience: str
    account_id: str | None


@dataclass(frozen=True)
class Code:
    grant: Grant
    redirect_uri: str
    challenge: str


def db_path(app_dir: Path) -> Path:
    raw = (os.environ.get("MCP_OAUTH_DB") or "").strip()
    return Path(raw) if raw else app_dir / DEFAULT_DB


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class OAuthStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as conn:
            conn.executescript(SCHEMA)
            os.chmod(self.path, 0o600)
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                now = time.time()
                conn.execute("DELETE FROM oauth_tokens WHERE exp < ?", (now,))
                conn.execute("DELETE FROM oauth_codes WHERE exp < ?", (now,))
                yield conn

    def grant(self, token: str) -> Grant | None:
        if not token or not self.path.is_file():
            return None
        try:
            with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)) as conn:
                row = conn.execute(
                    "SELECT client_id, audience, account_id FROM oauth_tokens "
                    "WHERE token_hash = ? AND kind = 'access' AND exp >= ?",
                    (token_hash(token), time.time()),
                ).fetchone()
        except sqlite3.OperationalError:
            return None
        return Grant(*row) if row else None

    def add_client(self, redirect_uris: list[str], name: str) -> str:
        client_id = secrets.token_urlsafe(16)
        with self._write() as conn:
            conn.execute(
                "INSERT INTO oauth_clients VALUES (?, ?, ?, ?)",
                (client_id, name, json.dumps(redirect_uris), int(time.time())),
            )
        return client_id

    def add_code(self, grant: Grant, redirect_uri: str, challenge: str) -> str:
        code = secrets.token_urlsafe(24)
        with self._write() as conn:
            conn.execute(
                "INSERT INTO oauth_codes VALUES (?, ?, ?, ?, ?, ?, ?)",
                (token_hash(code), grant.client_id, redirect_uri, challenge, grant.audience, grant.account_id,
                 time.time() + CODE_TTL),
            )
        return code

    def take_code(self, code: str) -> Code | None:
        if not code:
            return None
        with self._write() as conn:
            row = conn.execute(
                "DELETE FROM oauth_codes WHERE code_hash = ? "
                "RETURNING client_id, audience, account_id, redirect_uri, challenge",
                (token_hash(code),),
            ).fetchone()
        return Code(Grant(*row[:3]), row[3], row[4]) if row else None

    def take_refresh(self, token: str, audience: str | None) -> Grant | None:
        if not token:
            return None
        with self._write() as conn:
            row = conn.execute(
                "DELETE FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh' AND audience = coalesce(?, audience) "
                "RETURNING client_id, audience, account_id",
                (token_hash(token), audience),
            ).fetchone()
        return Grant(*row) if row else None

    def issue(self, grant: Grant) -> dict[str, Any]:
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        now = time.time()
        with self._write() as conn:
            conn.executemany(
                "INSERT INTO oauth_tokens VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (token_hash(access), "access", grant.client_id, grant.audience, grant.account_id, now + ACCESS_TTL),
                    (token_hash(refresh), "refresh", grant.client_id, grant.audience, grant.account_id, now + REFRESH_TTL),
                ],
            )
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": ACCESS_TTL,
            "refresh_token": refresh,
            "scope": SCOPE,
        }

    def revoke(self, token: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM oauth_tokens WHERE token_hash = ?", (token_hash(token),))

    def revoke_account(self, account_id: str) -> int:
        if not self.path.is_file():
            return 0
        with self._write() as conn:
            conn.execute("DELETE FROM oauth_codes WHERE account_id = ?", (account_id,))
            return conn.execute("DELETE FROM oauth_tokens WHERE account_id = ?", (account_id,)).rowcount


def verify(token: str, audience: str, path: Path) -> str | None:
    if audience == ADMIN or audience not in RESOURCE_PATHS:
        raise ValueError(f"verify は口座の対象だけ: {audience}")
    grant = OAuthStore(path).grant(token)
    return grant.account_id if grant and grant.audience == audience else None


def import_legacy(json_path: Path, store: OAuthStore) -> tuple[int, int] | None:
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    now = time.time()
    tokens = []
    for kind in ("access", "refresh"):
        for token, rec in (raw.get(kind) or {}).items():
            exp = rec.get("exp") if isinstance(rec, dict) else None
            if isinstance(exp, (int, float)) and exp >= now:
                tokens.append((token_hash(token), kind, str(rec.get("client_id") or CLIENT_ID), ADMIN, None, float(exp)))
    clients = [
        (cid, str(rec.get("name") or "mcp"), json.dumps(rec.get("redirect_uris") or []), int(rec.get("created") or 0))
        for cid, rec in (raw.get("clients") or {}).items()
        if isinstance(rec, dict)
    ]
    with store._write() as conn:
        if conn.execute("SELECT 1 FROM oauth_imports WHERE source = ?", (LEGACY_JSON,)).fetchone():
            return None
        conn.executemany("INSERT OR IGNORE INTO oauth_tokens VALUES (?, ?, ?, ?, ?, ?)", tokens)
        conn.executemany("INSERT OR IGNORE INTO oauth_clients VALUES (?, ?, ?, ?)", clients)
        conn.execute("INSERT INTO oauth_imports VALUES (?, ?, ?, ?)", (LEGACY_JSON, int(now), len(tokens), len(clients)))
    return len(tokens), len(clients)


def extract_token(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if auth and not auth.lower().startswith("basic "):
        return auth.strip()
    return (request.headers.get("x-mcp-token") or "").strip()


def token_ok(got: str, expected: str) -> bool:
    if not expected:
        return False
    a = got.encode("utf-8")
    b = expected.encode("utf-8")
    if len(a) != len(b):
        return False
    return hmac.compare_digest(a, b)


def public_base(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "localhost").split(",")[0].strip()
    if proto not in ("http", "https"):
        proto = "https"
    return f"{proto}://{host}"


def audience_for(resource: str, base: str) -> str | None:
    if not resource:
        return ADMIN
    try:
        parsed = urlparse(resource)
    except ValueError:
        return None
    if (parsed.hostname or "").lower() != (urlparse(base).hostname or "").lower():
        return None
    path = parsed.path.rstrip("/")
    return next((aud for aud, p in RESOURCE_PATHS.items() if p == path), None)


def cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version, Mcp-Session-Id, Mcp-Method, Mcp-Name",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Max-Age": "86400",
        "Cache-Control": "no-store",
    }


def json_cors(payload: dict[str, Any], status: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status, headers=cors_headers())


async def read_form(request: Request) -> dict[str, str]:
    ctype = (request.headers.get("content-type") or "").lower()
    if "json" in ctype:
        try:
            body = await request.json()
        except Exception:
            return {}
        if not isinstance(body, dict):
            return {}
        return {str(k): "" if v is None else str(v) for k, v in body.items()}
    raw = (await request.body()).decode("utf-8", errors="replace")
    return dict(parse_qsl(raw, keep_blank_values=True))


def s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


REDIRECT_HTTPS_HOSTS = frozenset({
    "grok.com",
    "x.ai",
    "cursor.com",
    "claude.ai",
    "claude.com",
    "anthropic.com",
    "chatgpt.com",
    "meta.ai",
    "antigravity.google",
    "antigravity.google.com",
    "oauth-redirect.googleusercontent.com",
})
REDIRECT_CUSTOM_SCHEMES = frozenset({"grok", "x-grok", "grok-app", "cursor"})


def _host_allowed(host: str, allowed: frozenset[str]) -> bool:
    return any(host == name or host.endswith("." + name) for name in allowed)


def redirect_ok(uri: str) -> bool:
    try:
        parsed = urlparse(uri)
    except ValueError:
        return False
    if not parsed.scheme or not parsed.netloc:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme in ("http", "https") and host in {"127.0.0.1", "localhost", "testserver"}:
        return True
    if parsed.scheme in REDIRECT_CUSTOM_SCHEMES:
        return True
    if parsed.scheme != "https":
        return False
    return _host_allowed(host, REDIRECT_HTTPS_HOSTS)


def server_metadata(base: str) -> dict[str, Any]:
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [SCOPE],
        "authorization_response_iss_parameter_supported": True,
    }


def resource_metadata(base: str, audience: str) -> dict[str, Any]:
    return {
        "resource": base + RESOURCE_PATHS[audience],
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [SCOPE],
    }


def authorize_page(audience: str, error: str = "", hidden: dict[str, str] | None = None) -> str:
    heading, lead, label = CONSENT_COPY[audience]
    fields = ""
    for k, v in (hidden or {}).items():
        fields += f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">\n'
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>stock-analyzer MCP</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:28rem;margin:12vh auto;padding:0 1.2rem;color:#111}}
h1{{font-size:1.15rem}}
p,label{{color:#444;line-height:1.5}}
input[type=password]{{width:100%;box-sizing:border-box;padding:.7rem;font-size:1rem;margin:.4rem 0 1rem}}
button{{background:#111;color:#fff;border:0;padding:.7rem 1.1rem;border-radius:6px;font-size:1rem}}
.err{{color:#b00020}}
</style></head><body>
<h1>{heading}</h1>
<p>{lead}</p>
{err}
<form method="post" action="/oauth/authorize" autocomplete="off">
{fields}
<label>{label}
<input type="password" name="token" required autofocus>
</label>
<button type="submit">許可する</button>
</form>
</body></html>"""


def unauthorized(request: Request, audience: str = ADMIN) -> Response:
    meta = public_base(request) + PR_METADATA + ("" if audience == ADMIN else RESOURCE_PATHS[audience])
    headers = cors_headers()
    headers["WWW-Authenticate"] = f'Bearer realm="mcp", resource_metadata="{meta}"'
    return PlainTextResponse("unauthorized", status_code=401, headers=headers)


AUTHZ_KEYS = ("response_type", "client_id", "redirect_uri", "state", "scope", "code_challenge", "code_challenge_method", "resource")


def routes(admin_token: str, store: OAuthStore, account_for: Callable[[str], str | None]) -> list[Route]:
    def consent(client_id: str, audience: str, posted: str) -> Grant | None:
        if audience == ADMIN:
            return Grant(client_id, ADMIN, None) if token_ok(posted, admin_token) else None
        account_id = account_for(posted)
        return Grant(client_id, audience, account_id) if account_id else None

    async def well_known_as(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers())
        return json_cors(server_metadata(public_base(request)))

    def well_known_pr(audience: str):
        async def endpoint(request: Request) -> Response:
            if request.method == "OPTIONS":
                return Response(status_code=204, headers=cors_headers())
            return json_cors(resource_metadata(public_base(request), audience))
        return endpoint

    async def authorize(request: Request) -> Response:
        form: dict[str, str] | None = None
        posted_token = ""
        if request.method == "POST":
            form = await read_form(request)
            posted_token = (form.get("token") or "").strip()
        src = form if form is not None else dict(request.query_params.items())
        p = {k: (src.get(k) or "").strip() for k in AUTHZ_KEYS}
        hidden = {k: v for k, v in p.items() if v}
        audience = audience_for(p["resource"], public_base(request))
        page = audience or ADMIN
        if p["response_type"] != "code":
            return HTMLResponse(authorize_page(page, "response_type は code のみです。", hidden), status_code=400)
        if p["code_challenge_method"] != "S256" or len(p["code_challenge"]) < 43:
            return HTMLResponse(authorize_page(page, "PKCE (S256) が必要です。", hidden), status_code=400)
        if not redirect_ok(p["redirect_uri"]):
            return HTMLResponse(authorize_page(page, "redirect_uri が許可されていません。", hidden), status_code=400)
        if audience is None:
            return HTMLResponse(authorize_page(page, "resource がこのサーバーの MCP ではありません。", hidden), status_code=400)
        if request.method == "GET":
            return HTMLResponse(authorize_page(audience, "", hidden))
        grant = consent(p["client_id"] or CLIENT_ID, audience, posted_token)
        if grant is None:
            return HTMLResponse(authorize_page(audience, "トークンが違います。", hidden), status_code=401)
        code = store.add_code(grant, p["redirect_uri"], p["code_challenge"])
        q = dict(parse_qsl(urlparse(p["redirect_uri"]).query, keep_blank_values=True))
        q["code"] = code
        if p["state"]:
            q["state"] = p["state"]
        q["iss"] = public_base(request)
        dest = urlparse(p["redirect_uri"])
        loc = urlunparse((dest.scheme, dest.netloc, dest.path, dest.params, urlencode(q), dest.fragment))
        return RedirectResponse(loc, status_code=302)

    async def token_endpoint(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers())
        form = await read_form(request)
        grant_type = (form.get("grant_type") or "").strip()
        resource = (form.get("resource") or "").strip()
        wanted = audience_for(resource, public_base(request)) if resource else None
        if resource and wanted is None:
            return json_cors({"error": "invalid_target"}, 400)
        if grant_type == "refresh_token":
            grant = store.take_refresh((form.get("refresh_token") or "").strip(), wanted)
            if grant is None:
                return json_cors({"error": "invalid_grant"}, 400)
            return json_cors(store.issue(grant))
        if grant_type != "authorization_code":
            return json_cors({"error": "unsupported_grant_type"}, 400)
        rec = store.take_code((form.get("code") or "").strip())
        if rec is None:
            return json_cors({"error": "invalid_grant"}, 400)
        if rec.redirect_uri != (form.get("redirect_uri") or "").strip():
            return json_cors({"error": "invalid_grant"}, 400)
        if s256((form.get("code_verifier") or "").strip()) != rec.challenge:
            return json_cors({"error": "invalid_grant"}, 400)
        if wanted is not None and wanted != rec.grant.audience:
            return json_cors({"error": "invalid_target"}, 400)
        return json_cors(store.issue(rec.grant))

    async def register(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers())
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        uris = body.get("redirect_uris") or []
        if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and redirect_ok(u) for u in uris):
            return json_cors({"error": "invalid_redirect_uri"}, 400)
        client_id = store.add_client(uris, str(body.get("client_name") or "mcp")[:80])
        return json_cors(
            {
                "client_id": client_id,
                "client_id_issued_at": int(time.time()),
                "redirect_uris": uris,
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
            201,
        )

    async def revoke(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers())
        data = await read_form(request)
        store.revoke(str(data.get("token") or "").strip())
        return Response(status_code=200, headers=cors_headers())

    as_paths = (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/mcp",
        "/.well-known/openid-configuration",
        "/.well-known/openid-configuration/mcp",
    )
    pr_paths = [(PR_METADATA, ADMIN)] + [(PR_METADATA + path, aud) for aud, path in RESOURCE_PATHS.items()]
    return [
        *(Route(path, well_known_as, methods=["GET", "OPTIONS"]) for path in as_paths),
        *(Route(path, well_known_pr(aud), methods=["GET", "OPTIONS"]) for path, aud in pr_paths),
        Route("/oauth/authorize", authorize, methods=["GET", "POST"]),
        Route("/oauth/token", token_endpoint, methods=["POST", "OPTIONS"]),
        Route("/oauth/register", register, methods=["POST", "OPTIONS"]),
        Route("/oauth/revoke", revoke, methods=["POST", "OPTIONS"]),
    ]
