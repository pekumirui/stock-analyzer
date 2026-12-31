"""管理用と分析用の公開定義をローカルで計測する。DB や API は呼ばない。"""
import json
import sys
from pathlib import Path

import tiktoken

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))

import analyst_mcp
import log_mcp


def main() -> None:
    enc = tiktoken.get_encoding("o200k_base")
    analyst = log_mcp.Server(analyst_mcp.SERVER_NAME, log_mcp.SERVER_VERSION, analyst_mcp.tools,
                             analyst_mcp._run, analyst_mcp.instructions)
    for base in (log_mcp.LOGS_SERVER, analyst):
        for view in ("full", "", "compact"):
            server = log_mcp.catalog_server(base, view)
            listing = json.dumps(server.tools(), ensure_ascii=False, separators=(",", ":"))
            tools = len(enc.encode(listing))
            guide = len(enc.encode(server.instructions()))
            print(server.name, view or "default", f"一覧 {tools} + 案内 {guide} = {tools + guide}")


if __name__ == "__main__":
    main()
