from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request

_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import log_mcp
import oauth

from app.paper_trade import accounts
from app.paper_trade import db as paper_db

SERVER_NAME = "stock-analyzer-analyst"
AUDIENCE = "analyst"
HOST = "127.0.0.1"
PORT = int(os.environ.get("ANALYST_MCP_PORT", "8011"))
SAVED_MODEL_ARGS = ("code", "revision", "model_key")
SAVED_MODEL_SENTENCE = "code で保存した版を、doc で保存しない文書をその場で計算する（どちらか 1 つ。app には何も書かない）。"
DOC_ONLY = "分析用 MCP の model_compute は doc（保存しない文書）だけを計算する。保存したモデルは読めない"


def _doc_only(tool: dict[str, Any]) -> dict[str, Any]:
    schema = tool["inputSchema"]
    props = {k: v for k, v in schema["properties"].items() if k not in SAVED_MODEL_ARGS}
    desc = tool["description"].replace(SAVED_MODEL_SENTENCE, "doc の文書をその場で計算する（app には何も書かない）。")
    return {**tool, "description": desc, "inputSchema": {**schema, "properties": props, "required": ["doc"]}}


def tools() -> list[dict[str, Any]]:
    return [
        _doc_only(tool) if tool["name"] == "model_compute" else tool
        for tool in log_mcp.tools_list()
        if tool["name"] in log_mcp.ANALYST_TOOLS
    ]


def instructions() -> str:
    return log_mcp.instructions(log_mcp.ANALYST_TOOLS)


def _run(name: str, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    if name not in log_mcp.ANALYST_TOOLS:
        return [{"type": "text", "text": f"unknown tool: {name}"}], True
    if name == "model_compute" and "doc" not in args:
        return [{"type": "text", "text": DOC_ONLY}], True
    return log_mcp.call_tool_content(name, args)


def server(account_id: str, ledger: Path) -> log_mcp.Server:
    def call(name: str, args: dict[str, Any] | None) -> tuple[list[dict[str, Any]], bool]:
        args = args if isinstance(args, dict) else {}
        blocks, is_error = _run(name, args)
        chars = sum(len(str(b.get("text") or "")) for b in blocks if b.get("type") == "text")
        accounts.log_read(ledger, account_id, name, args, is_error, chars)
        return blocks, is_error

    return log_mcp.Server(SERVER_NAME, log_mcp.SERVER_VERSION, tools, call, instructions)


def create_app(app_dir: Path) -> Starlette:
    ledger = paper_db.db_path(app_dir)
    grants = oauth.db_path(app_dir)

    def account_of(token: str) -> str | None:
        direct = accounts.account_for_token(ledger, token)
        if direct is not None:
            return direct
        granted = oauth.verify(token, AUDIENCE, grants) if token else None
        return granted if granted is not None and accounts.is_active(ledger, granted) else None

    def server_for(request: Request) -> log_mcp.Server | None:
        account_id = account_of(oauth.extract_token(request))
        return None if account_id is None else server(account_id, ledger)

    endpoint = log_mcp.mcp_endpoint(server_for, AUDIENCE)
    return Starlette(routes=log_mcp.mcp_routes(oauth.RESOURCE_PATHS[AUDIENCE], endpoint))


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(log_mcp.app_dir()), host=HOST, port=PORT, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
