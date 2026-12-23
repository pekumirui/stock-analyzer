#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:
    fcntl = None

DEFAULT_BASE_URL = "https://kabukpi.com"
SERVER_PATHS = {"analyst": "/analyst/mcp", "paper": "/paper/mcp"}
PROTOCOL_VERSION = "2025-03-26"
CLIENT_INFO = {"name": "paper-trade-mcp-client", "version": "1.0"}
TOKEN_KEYS = ("PAPER_TOKEN", "PAPER_REFRESH_TOKEN", "PAPER_TOKEN_EXPIRES_AT")
REFRESH_BEFORE = 15 * 24 * 3600


def read_token_file(path: Path) -> str:
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == "PAPER_TOKEN":
            token = value.strip()
            if token:
                return token
    raise SystemExit(f"{path} に PAPER_TOKEN が見当たらない")


def read_token_values(path: Path) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs if key.strip() in TOKEN_KEYS}


def write_token_file(path: Path, body: dict[str, Any]) -> None:
    values = {"PAPER_TOKEN": str(body["access_token"])}
    if body.get("refresh_token"):
        values["PAPER_REFRESH_TOKEN"] = str(body["refresh_token"])
        values["PAPER_TOKEN_EXPIRES_AT"] = str(int(time.time() + float(body.get("expires_in") or 0)))
    old = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    kept = [line for line in old if line.split("=", 1)[0].strip() not in TOKEN_KEYS]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("".join(f"{line}\n" for line in [*kept, *(f"{k}={v}" for k, v in values.items())]))
    tmp.replace(path)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    fd = os.open(path.with_name(f"{path.name}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _exchange_refresh_token(base_url: str, refresh_token: str) -> dict[str, Any]:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/oauth/token",
        data=urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": refresh_token}).encode("utf-8"),
        headers={"Accept": "application/json", "User-Agent": "paper-trade-mcp-client/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise McpError(f"トークンを更新できない: HTTP {exc.code}") from None
    except (urllib.error.URLError, ValueError) as exc:
        raise McpError(f"トークンを更新できない: {exc}") from None
    if not isinstance(body, dict) or not body.get("access_token"):
        raise McpError("トークンを更新できない: 応答に access_token が無い")
    return body


def refresh_token_file(path: Path, base_url: str) -> bool:
    if not read_token_values(path).get("PAPER_REFRESH_TOKEN"):
        return False
    with _locked(path):
        values = read_token_values(path)
        left = float(values.get("PAPER_TOKEN_EXPIRES_AT") or 0) - time.time()
        if left > REFRESH_BEFORE:
            return False
        try:
            body = _exchange_refresh_token(base_url, values["PAPER_REFRESH_TOKEN"])
        except McpError as exc:
            if left <= 0:
                raise
            print(f"{exc}。今のトークンはあと {left / 86400:.0f} 日使える", file=sys.stderr)
            return False
        write_token_file(path, body)
        return True


def _parse_rpc_body(raw: bytes, content_type: str) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if "text/event-stream" in content_type.lower():
        last: dict[str, Any] = {}
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    last = json.loads(payload)
        return last
    return json.loads(text)


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, url: str, token: str, timeout: float = 30.0) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout
        self.session_id: str | None = None
        self._req_id = 0
        self._initialized = False

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "paper-trade-mcp-client/1.0",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                if resp.status == 202:
                    return {}
                return _parse_rpc_body(resp.read(), resp.headers.get("Content-Type") or "")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace").strip()
            raise McpError(f"HTTP {exc.code}: {body or exc.reason}") from None
        except urllib.error.URLError as exc:
            raise McpError(f"接続失敗: {exc.reason}") from None

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._req_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": self._req_id, "method": method}
        if params is not None:
            body["params"] = params
        reply = self._post(body)
        if "error" in reply:
            err = reply["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise McpError(f"RPC error: {msg}")
        return reply.get("result")

    def initialize(self) -> dict[str, Any]:
        if self._initialized:
            return {}
        result = self._rpc(
            "initialize",
            {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True
        return result if isinstance(result, dict) else {}

    def list_tools(self) -> list[dict[str, Any]]:
        self.initialize()
        result = self._rpc("tools/list", {})
        tools = result.get("tools", []) if isinstance(result, dict) else []
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[str, bool]:
        self.initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if not isinstance(result, dict):
            return json.dumps(result, ensure_ascii=False), False
        content = result.get("content", [])
        if isinstance(content, str):
            text = content
        else:
            text = "".join(c.get("text", "") for c in content if isinstance(c, dict))
        return text, bool(result.get("isError"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="kabukpi.com HTTP MCP クライアント")
    ap.add_argument("--base-url", default=os.environ.get("KABUKPI_BASE_URL", DEFAULT_BASE_URL))
    ap.add_argument("--token-file", type=Path, default=None, help="PAPER_TOKEN を読む .env ファイル（省略時は環境変数 PAPER_TOKEN）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("refresh", help="期限が近ければ --token-file のトークンを更新する")

    p_tools = sub.add_parser("tools", help="利用可能なツール一覧を表示する")
    p_tools.add_argument("server", choices=tuple(SERVER_PATHS))

    p_call = sub.add_parser("call", help="ツールを呼び出す")
    p_call.add_argument("server", choices=tuple(SERVER_PATHS))
    p_call.add_argument("tool", help="ツール名")
    p_call.add_argument("args", nargs="?", default="{}", help="引数（JSON オブジェクト）")

    args = ap.parse_args(argv)
    if args.cmd == "refresh":
        if not args.token_file:
            raise SystemExit("refresh には --token-file を指定する")
        try:
            refreshed = refresh_token_file(args.token_file, args.base_url)
        except McpError as exc:
            raise SystemExit(str(exc)) from None
        print("トークンを更新した" if refreshed else "トークンの更新は要らない")
        return 0
    if args.token_file:
        try:
            refresh_token_file(args.token_file, args.base_url)
        except McpError as exc:
            print(exc, file=sys.stderr)
    token = read_token_file(args.token_file) if args.token_file else (os.environ.get("PAPER_TOKEN") or "").strip()
    if not token:
        raise SystemExit("PAPER_TOKEN が未設定。環境変数 PAPER_TOKEN または --token-file を指定する")
    url = args.base_url.rstrip("/") + SERVER_PATHS[args.server]
    client = McpClient(url, token)

    if args.cmd == "tools":
        tools = client.list_tools()
        print(json.dumps([{"name": t.get("name"), "description": t.get("description")} for t in tools], ensure_ascii=False, indent=2))
        return 0

    try:
        parsed_args = json.loads(args.args)
    except ValueError as exc:
        raise SystemExit(f"args は JSON オブジェクトにする: {exc}") from None
    if not isinstance(parsed_args, dict):
        raise SystemExit("args は JSON オブジェクトにする")
    text, is_error = client.call_tool(args.tool, parsed_args)
    if is_error:
        print(text, file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
