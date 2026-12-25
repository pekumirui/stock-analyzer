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
DEVICE_CODE_TTL = 600
DEVICE_INTERVAL = 5
DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
USER_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
DEFAULT_DB = Path("data") / "mcp" / "oauth.db"
LEGACY_JSON = ".mcp-oauth.json"
ADMIN = "admin"
ACCOUNT = "account"
RESOURCE_PATHS: dict[str, str] = {ADMIN: "/mcp", "analyst": "/analyst/mcp", "paper": "/paper/mcp"}
ACCOUNT_AUDIENCES: tuple[str, ...] = ("analyst", "paper", ACCOUNT)
ALL_AUDIENCES: tuple[str, ...] = (*RESOURCE_PATHS, ACCOUNT)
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

_AUDIENCE_SQL = "audience TEXT NOT NULL CHECK (audience IN (" + ", ".join(f"'{a}'" for a in ALL_AUDIENCES) + "))"
_DEVICE_AUDIENCE_SQL = (
    "audience TEXT NOT NULL CHECK (audience IN (" + ", ".join(f"'{a}'" for a in ACCOUNT_AUDIENCES) + "))"
)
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
CREATE TABLE IF NOT EXISTS oauth_device_codes (
    device_code_hash TEXT PRIMARY KEY,
    user_code TEXT UNIQUE NOT NULL,
    client_id TEXT NOT NULL,
    {_DEVICE_AUDIENCE_SQL},
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'denied')),
    account_id TEXT,
    exp REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_signing_keys (
    name TEXT PRIMARY KEY,
    secret BLOB NOT NULL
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


def normalize_user_code(raw: str) -> str:
    cleaned = "".join(ch for ch in raw.upper() if ch.isalnum())
    if len(cleaned) == 8:
        return f"{cleaned[:4]}-{cleaned[4:]}"
    return cleaned


def _new_user_code() -> str:
    chars = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(8))
    return f"{chars[:4]}-{chars[4:]}"


def _migrate_audience_check(conn: sqlite3.Connection) -> None:
    for table, ddl in (
        (
            "oauth_codes",
            (
                "CREATE TABLE oauth_codes ("
                "code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, redirect_uri TEXT NOT NULL, "
                f"challenge TEXT NOT NULL, {_AUDIENCE_SQL}, account_id TEXT, exp REAL NOT NULL, {_ACCOUNT_CHECK})"
            ),
        ),
        (
            "oauth_tokens",
            (
                "CREATE TABLE oauth_tokens ("
                "token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('access', 'refresh')), "
                f"client_id TEXT NOT NULL, {_AUDIENCE_SQL}, account_id TEXT, exp REAL NOT NULL, {_ACCOUNT_CHECK})"
            ),
        ),
    ):
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
        if row is None or f"'{ACCOUNT}'" in (row[0] or ""):
            continue
        tmp = f"{table}__legacy"
        conn.execute(f"ALTER TABLE {table} RENAME TO {tmp}")
        conn.execute(ddl)
        conn.execute(f"INSERT INTO {table} SELECT * FROM {tmp}")
        conn.execute(f"DROP TABLE {tmp}")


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
                _migrate_audience_check(conn)
                now = time.time()
                conn.execute("DELETE FROM oauth_tokens WHERE exp < ?", (now,))
                conn.execute("DELETE FROM oauth_codes WHERE exp < ?", (now,))
                conn.execute("DELETE FROM oauth_device_codes WHERE exp < ?", (now,))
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

    def add_device_code(self, client_id: str, audience: str = ACCOUNT) -> tuple[str, str]:
        if audience not in ACCOUNT_AUDIENCES:
            raise ValueError(f"device flow は口座の対象だけ: {audience}")
        device_code = secrets.token_urlsafe(32)
        exp = time.time() + DEVICE_CODE_TTL
        with self._write() as conn:
            for _ in range(10):
                user_code = _new_user_code()
                try:
                    conn.execute(
                        "INSERT INTO oauth_device_codes VALUES (?, ?, ?, ?, 'pending', NULL, ?)",
                        (token_hash(device_code), user_code, client_id, audience, exp),
                    )
                    return device_code, user_code
                except sqlite3.IntegrityError:
                    continue
        raise RuntimeError("user_code の生成に失敗しました")

    def approve_device_code(self, user_code: str, account_id: str) -> bool:
        code = normalize_user_code(user_code)
        if not code or not account_id:
            return False
        with self._write() as conn:
            changed = conn.execute(
                "UPDATE oauth_device_codes SET status = 'approved', account_id = ? "
                "WHERE user_code = ? AND status = 'pending'",
                (account_id, code),
            ).rowcount
        return changed > 0

    def has_pending_device_code(self, user_code: str) -> bool:
        code = normalize_user_code(user_code)
        if not code or not self.path.is_file():
            return False
        try:
            with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)) as conn:
                row = conn.execute(
                    "SELECT 1 FROM oauth_device_codes WHERE user_code = ? AND status = 'pending' AND exp >= ?",
                    (code, time.time()),
                ).fetchone()
        except sqlite3.OperationalError:
            return False
        return row is not None

    def poll_device_code(self, device_code: str) -> tuple[str, Grant | None]:
        if not device_code:
            return "expired_token", None
        digest = token_hash(device_code)
        with self._write() as conn:
            row = conn.execute(
                "SELECT client_id, audience, status, account_id FROM oauth_device_codes WHERE device_code_hash = ?",
                (digest,),
            ).fetchone()
            if row is None:
                return "expired_token", None
            client_id, audience, status, account_id = row
            if status == "pending":
                return "authorization_pending", None
            conn.execute("DELETE FROM oauth_device_codes WHERE device_code_hash = ?", (digest,))
            if status == "denied" or not account_id:
                return "access_denied", None
            return "approved", Grant(client_id, audience, account_id)

    def take_refresh(self, token: str, audience: str | None) -> Grant | None:
        if not token:
            return None
        with self._write() as conn:
            if audience in ("analyst", "paper"):
                row = conn.execute(
                    "DELETE FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh' AND audience IN (?, ?) "
                    "RETURNING client_id, audience, account_id",
                    (token_hash(token), audience, ACCOUNT),
                ).fetchone()
            else:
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
            conn.execute("DELETE FROM oauth_device_codes WHERE account_id = ?", (account_id,))
            return conn.execute("DELETE FROM oauth_tokens WHERE account_id = ?", (account_id,)).rowcount

    def signing_key(self, name: str) -> bytes:
        query = "SELECT secret FROM oauth_signing_keys WHERE name = ?"
        try:
            with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)) as conn:
                row = conn.execute(query, (name,)).fetchone()
        except sqlite3.OperationalError:
            row = None
        if row is None:
            with self._write() as conn:
                conn.execute("INSERT OR IGNORE INTO oauth_signing_keys VALUES (?, ?)", (name, secrets.token_bytes(32)))
                row = conn.execute(query, (name,)).fetchone()
        return row[0]


def verify(token: str, audience: str, path: Path) -> str | None:
    if audience == ADMIN or audience not in RESOURCE_PATHS:
        raise ValueError(f"verify は口座の対象だけ: {audience}")
    grant = OAuthStore(path).grant(token)
    return grant.account_id if grant and grant.audience in (audience, ACCOUNT) else None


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
        "device_authorization_endpoint": f"{base}/oauth/device/code",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token", DEVICE_GRANT_TYPE],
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


_PAGE_STYLE = (
    "body{font-family:system-ui,sans-serif;max-width:30rem;margin:8vh auto;padding:0 1.2rem;color:#111}"
    "h1{font-size:1.15rem}h2{font-size:1rem;margin-top:1.5rem}"
    "p,label{color:#444;line-height:1.5;display:block}"
    "input[type=password],input[type=text]{width:100%;box-sizing:border-box;padding:.65rem;font-size:1rem;margin:.3rem 0 .9rem}"
    "button{background:#111;color:#fff;border:0;padding:.7rem 1.1rem;border-radius:6px;font-size:1rem;cursor:pointer}"
    "details{margin-top:1.6rem;border-top:1px solid #ddd;padding-top:1rem}"
    "summary{cursor:pointer;font-weight:600;color:#222}"
    ".err{color:#b00020}.ok{color:#0a6e31}"
)


def authorize_page(
    audience: str,
    error: str = "",
    hidden: dict[str, str] | None = None,
    *,
    allow_create: bool = False,
    open_create: bool = False,
) -> str:
    heading, lead, label = CONSENT_COPY[audience]
    fields = ""
    for k, v in (hidden or {}).items():
        fields += f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">\n'
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    create_block = ""
    if allow_create and audience in ("analyst", "paper"):
        open_attr = " open" if open_create else ""
        create_block = f"""
<details{open_attr}>
<summary>新規口座を開設して許可する</summary>
<form method="post" action="/oauth/authorize" autocomplete="off">
{fields}
<input type="hidden" name="mode" value="create">
<label>管理者トークン
<input type="password" name="admin_token" required>
</label>
<label>口座 ID（英小文字・数字・_・-）
<input type="text" name="account_id" placeholder="gemini-fund" required>
</label>
<label>表示名
<input type="text" name="account_name" placeholder="Gemini Fund" required>
</label>
<button type="submit">口座を開設して許可する</button>
</form>
</details>"""
    return f"""<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>stock-analyzer MCP</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>{heading}</h1>
<p>{lead}</p>
{err}
<form method="post" action="/oauth/authorize" autocomplete="off">
{fields}
<label>{label}
<input type="password" name="token" required autofocus>
</label>
<button type="submit">許可する</button>
</form>{create_block}
</body></html>"""


def device_page(
    user_code: str = "",
    error: str = "",
    *,
    allow_create: bool = False,
    open_existing: bool = False,
) -> str:
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    code_val = html.escape(user_code)
    create_section = ""
    if allow_create:
        create_section = f"""
<h2>新規口座を開設して接続する</h2>
<form method="post" action="/oauth/device" autocomplete="off">
<input type="hidden" name="mode" value="create">
<label>確認コード
<input type="text" name="user_code" value="{code_val}" placeholder="ABCD-EFGH" required>
</label>
<label>管理者トークン
<input type="password" name="admin_token" required>
</label>
<label>口座 ID（英小文字・数字・_・-）
<input type="text" name="account_id" placeholder="gemini-fund" required>
</label>
<label>表示名
<input type="text" name="account_name" placeholder="Gemini Fund" required>
</label>
<button type="submit">口座を開設して接続を許可する</button>
</form>"""
    existing_form = f"""
<form method="post" action="/oauth/device" autocomplete="off">
<input type="hidden" name="mode" value="existing">
<label>確認コード
<input type="text" name="user_code" value="{code_val}" placeholder="ABCD-EFGH" required>
</label>
<label>口座トークン
<input type="password" name="token" required>
</label>
<button type="submit">接続を許可する</button>
</form>"""
    if allow_create:
        open_attr = " open" if open_existing else ""
        existing_section = f"<details{open_attr}><summary>既存の口座トークンで接続する</summary>{existing_form}</details>"
    else:
        existing_section = f"<h2>既存の口座トークンで接続する</h2>{existing_form}"
    return f"""<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>stock-analyzer ペーパートレード認証</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>ペーパートレード MCP の接続認証</h1>
<p>エージェントが表示した確認コードを入力し、口座への接続を許可してください（分析用・注文用の両方に接続できます）。</p>
{err}
{create_section}
{existing_section}
</body></html>"""


def device_done_page(account_id: str, created: bool) -> str:
    verb = "口座を開設し、接続を許可しました" if created else "接続を許可しました"
    return f"""<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>認証完了 - stock-analyzer</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1 class="ok">認証完了</h1>
<p>口座 <code>{html.escape(account_id)}</code> の{verb}。</p>
<p>この画面を閉じて、エージェント側に戻ってください。</p>
</body></html>"""


def unauthorized(request: Request, audience: str = ADMIN) -> Response:
    meta = public_base(request) + PR_METADATA + ("" if audience == ADMIN else RESOURCE_PATHS[audience])
    headers = cors_headers()
    headers["WWW-Authenticate"] = f'Bearer realm="mcp", resource_metadata="{meta}"'
    return PlainTextResponse("unauthorized", status_code=401, headers=headers)


AUTHZ_KEYS = ("response_type", "client_id", "redirect_uri", "state", "scope", "code_challenge", "code_challenge_method", "resource")


def routes(
    admin_token: str,
    store: OAuthStore,
    account_for: Callable[[str], str | None],
    create_account: Callable[[str, str], str] | None = None,
) -> list[Route]:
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
        allow_create = create_account is not None
        if p["response_type"] != "code":
            return HTMLResponse(authorize_page(page, "response_type は code のみです。", hidden), status_code=400)
        if p["code_challenge_method"] != "S256" or len(p["code_challenge"]) < 43:
            return HTMLResponse(authorize_page(page, "PKCE (S256) が必要です。", hidden), status_code=400)
        if not redirect_ok(p["redirect_uri"]):
            return HTMLResponse(authorize_page(page, "redirect_uri が許可されていません。", hidden), status_code=400)
        if audience is None:
            return HTMLResponse(authorize_page(page, "resource がこのサーバーの MCP ではありません。", hidden), status_code=400)
        if request.method == "GET":
            return HTMLResponse(authorize_page(audience, "", hidden, allow_create=allow_create))
        client_id = p["client_id"] or CLIENT_ID
        if form is not None and (form.get("mode") or "").strip() == "create" and audience in ("analyst", "paper") and create_account is not None:
            if not token_ok((form.get("admin_token") or "").strip(), admin_token):
                return HTMLResponse(
                    authorize_page(audience, "管理者トークンが違います。", hidden, allow_create=True, open_create=True),
                    status_code=401,
                )
            try:
                account_id = create_account((form.get("account_id") or "").strip(), (form.get("account_name") or "").strip())
            except ValueError as exc:
                return HTMLResponse(
                    authorize_page(audience, str(exc), hidden, allow_create=True, open_create=True),
                    status_code=400,
                )
            grant: Grant | None = Grant(client_id, audience, account_id)
        else:
            grant = consent(client_id, audience, posted_token)
            if grant is None:
                return HTMLResponse(authorize_page(audience, "トークンが違います。", hidden, allow_create=allow_create), status_code=401)
        code = store.add_code(grant, p["redirect_uri"], p["code_challenge"])
        q = dict(parse_qsl(urlparse(p["redirect_uri"]).query, keep_blank_values=True))
        q["code"] = code
        if p["state"]:
            q["state"] = p["state"]
        q["iss"] = public_base(request)
        dest = urlparse(p["redirect_uri"])
        loc = urlunparse((dest.scheme, dest.netloc, dest.path, dest.params, urlencode(q), dest.fragment))
        return RedirectResponse(loc, status_code=302)

    async def device_code_endpoint(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers())
        form = await read_form(request)
        base = public_base(request)
        resource = (form.get("resource") or "").strip()
        if resource:
            audience = audience_for(resource, base)
            if audience is None or audience == ADMIN:
                return json_cors({"error": "invalid_target"}, 400)
        else:
            audience = ACCOUNT
        client_id = (form.get("client_id") or "").strip() or CLIENT_ID
        device_code, user_code = store.add_device_code(client_id, audience)
        verify_uri = f"{base}/oauth/device"
        return json_cors({
            "device_code": device_code,
            "user_code": user_code,
            "verification_uri": verify_uri,
            "verification_uri_complete": f"{verify_uri}?{urlencode({'user_code': user_code})}",
            "expires_in": DEVICE_CODE_TTL,
            "interval": DEVICE_INTERVAL,
        })

    async def device_verify(request: Request) -> Response:
        allow_create = create_account is not None
        if request.method == "GET":
            code = normalize_user_code(request.query_params.get("user_code") or "")
            return HTMLResponse(device_page(code, "", allow_create=allow_create))
        form = await read_form(request)
        code = normalize_user_code(form.get("user_code") or "")
        mode = (form.get("mode") or "existing").strip()
        if not store.has_pending_device_code(code):
            return HTMLResponse(
                device_page(code, "確認コードが無効か期限切れです。エージェント側でやり直してください。",
                            allow_create=allow_create, open_existing=mode != "create"),
                status_code=400,
            )
        if mode == "create" and create_account is not None:
            if not token_ok((form.get("admin_token") or "").strip(), admin_token):
                return HTMLResponse(
                    device_page(code, "管理者トークンが違います。", allow_create=True),
                    status_code=401,
                )
            try:
                account_id = create_account((form.get("account_id") or "").strip(), (form.get("account_name") or "").strip())
            except ValueError as exc:
                return HTMLResponse(device_page(code, str(exc), allow_create=True), status_code=400)
            if not store.approve_device_code(code, account_id):
                return HTMLResponse(device_page(code, "確認コードの有効期限が切れました。", allow_create=True), status_code=400)
            return HTMLResponse(device_done_page(account_id, created=True))
        account_id_opt = account_for((form.get("token") or "").strip())
        if account_id_opt is None:
            return HTMLResponse(
                device_page(code, "口座トークンが違います。", allow_create=allow_create, open_existing=True),
                status_code=401,
            )
        if not store.approve_device_code(code, account_id_opt):
            return HTMLResponse(
                device_page(code, "確認コードの有効期限が切れました。", allow_create=allow_create, open_existing=True),
                status_code=400,
            )
        return HTMLResponse(device_done_page(account_id_opt, created=False))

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
        if grant_type == DEVICE_GRANT_TYPE:
            status, dev_grant = store.poll_device_code((form.get("device_code") or "").strip())
            if status != "approved" or dev_grant is None:
                return json_cors({"error": status}, 400)
            if wanted is not None and wanted != dev_grant.audience and not (dev_grant.audience == ACCOUNT and wanted in ("analyst", "paper")):
                return json_cors({"error": "invalid_target"}, 400)
            return json_cors(store.issue(dev_grant))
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
        Route("/oauth/device/code", device_code_endpoint, methods=["POST", "OPTIONS"]),
        Route("/oauth/device", device_verify, methods=["GET", "POST"]),
        Route("/oauth/token", token_endpoint, methods=["POST", "OPTIONS"]),
        Route("/oauth/register", register, methods=["POST", "OPTIONS"]),
        Route("/oauth/revoke", revoke, methods=["POST", "OPTIONS"]),
    ]
