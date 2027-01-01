from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import bulk_tools
import log_mcp
import oauth

from app.paper_trade import accounts
from app.paper_trade import db as paper_db
from app.share_paths import share_path

SERVER_NAME = "stock-analyzer-analyst"
AUDIENCE = "analyst"
HOST = "127.0.0.1"
PORT = int(os.environ.get("ANALYST_MCP_PORT", "8011"))
SAVED_MODEL_ARGS = ("code", "revision", "model_key", "draft", "patch")
SAVED_MODEL_TEXT = (
    "code で保存した版を、doc で保存しない文書を、draft で前に送った下書きを計算する（どれか 1 つ。版は増えない）。"
    "doc を渡すと下書きの番号が見出しの行に付く。直すときは draft と patch で変更点だけを送ると、新しい番号の下書きができて計算される（元の番号はそのまま残る）。"
    "code と patch なら保存した版から下書きを作る。下書きは 7 日使わないと消える。"
    "doc と draft では"
)
DOC_ONLY = "分析用 MCP の model_compute は doc（保存しない文書）だけを計算する。保存したモデルは読めない"


def _doc_only(tool: dict[str, Any]) -> dict[str, Any]:
    schema = tool["inputSchema"]
    props = {k: v for k, v in schema["properties"].items() if k not in SAVED_MODEL_ARGS}
    desc = tool["description"].replace(SAVED_MODEL_TEXT, "doc の文書を計算する（保存しない）。")
    return {**tool, "description": desc, "inputSchema": {**schema, "properties": props, "required": ["doc"]}}


def tools() -> list[dict[str, Any]]:
    return bulk_tools.tools() + [
        _doc_only(tool) if tool["name"] == "model_compute" else tool
        for tool in log_mcp.tools_list()
        if tool["name"] in log_mcp.ANALYST_TOOLS
    ]


def instructions() -> str:
    return f"{log_mcp.instructions(log_mcp.ANALYST_TOOLS)}\n\n{bulk_tools.INSTRUCTIONS}"


def _run(name: str, args: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    if name not in log_mcp.ANALYST_TOOLS:
        return [{"type": "text", "text": f"unknown tool: {name}"}], True
    if name == "model_compute":
        if "doc" not in args or set(args) & set(SAVED_MODEL_ARGS):
            return [{"type": "text", "text": DOC_ONLY}], True
        return log_mcp.call_tool_content(name, args, log_mcp.compute_without_draft)
    return log_mcp.call_tool_content(name, args)


def server(ctx: bulk_tools.Context) -> log_mcp.Server:
    def call(name: str, args: dict[str, Any] | None) -> tuple[list[dict[str, Any]], bool]:
        args = args if isinstance(args, dict) else {}
        return bulk_tools.call(ctx, name, args) if name in bulk_tools.TOOLS else _run(name, args)

    def record(name: str, args: dict, blocks: list, is_error: bool) -> None:
        chars = sum(len(str(b.get("text") or "")) for b in blocks if b.get("type") == "text")
        accounts.log_read(ctx.files.ledger, ctx.account_id, name, args, is_error, chars)

    base = log_mcp.Server(SERVER_NAME, log_mcp.SERVER_VERSION, tools, call, instructions)
    return log_mcp.catalog_server(base, record)


def create_app(app_dir: Path) -> Starlette:
    ledger = paper_db.db_path(app_dir)
    grants = oauth.db_path(app_dir)
    files = bulk_tools.Files(share_path("bulk"), ledger, grants)

    def account_of(token: str) -> str | None:
        direct = accounts.account_for_token(ledger, token)
        if direct is not None:
            return direct
        granted = oauth.verify(token, AUDIENCE, grants) if token else None
        return granted if granted is not None and accounts.is_active(ledger, granted) else None

    def server_for(request: Request) -> log_mcp.Server | None:
        account_id = account_of(oauth.extract_token(request))
        if account_id is None:
            return None
        ctx = bulk_tools.Context(files, oauth.public_base(request), account_id)
        return server(ctx)

    endpoint = log_mcp.mcp_endpoint(server_for, AUDIENCE)
    return Starlette(routes=[
        *log_mcp.mcp_routes(oauth.RESOURCE_PATHS[AUDIENCE], endpoint),
        Route(bulk_tools.DOWNLOAD_PATH, bulk_tools.download(files), methods=["GET"]),
    ])


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(log_mcp.app_dir()), host=HOST, port=PORT, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
