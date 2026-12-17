#!/usr/bin/env python3
"""Python 標準ライブラリだけで kabukpi.com の HTTP MCP を呼ぶ汎用クライアント。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_BASE_URL = "https://kabukpi.com"
SERVER_PATHS = {"analyst": "/analyst/mcp", "paper": "/paper/mcp"}
PROTOCOL_VERSION = "2025-03-26"
CLIENT_INFO = {"name": "paper-trade-mcp-client", "version": "1.0"}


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

    p_tools = sub.add_parser("tools", help="利用可能なツール一覧を表示する")
    p_tools.add_argument("server", choices=tuple(SERVER_PATHS))

    p_call = sub.add_parser("call", help="ツールを呼び出す")
    p_call.add_argument("server", choices=tuple(SERVER_PATHS))
    p_call.add_argument("tool", help="ツール名")
    p_call.add_argument("args", nargs="?", default="{}", help="引数（JSON オブジェクト）")

    args = ap.parse_args(argv)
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
