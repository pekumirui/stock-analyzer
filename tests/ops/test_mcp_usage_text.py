from __future__ import annotations

import ast
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "mcp"), str(ROOT / "analyzer" / "agent_forecast")]
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import analyst_mcp
import log_mcp
import paper_mcp
import pit_mcp

INTERNALS = re.compile(
    r"バッチが入れる|日次バッチ|毎晩|KAB-\d|crontab|cron-run"
    r"|\b(?:GET|POST|PUT|PATCH|DELETE) /|/api/v1/|\b(?:jobs|config)/\w"
    r"|\b(?:stock|corpus|briefings|forecasts|literature)\.db\b|FTS5|trigram|sqlite_master|pragma_\w|FastAPI"
)
OPS_GROUPS = ("DB とファイル", "運用")
OPS_TOOLS = {name for heading, _, names in log_mcp.TOOL_GROUPS if heading in OPS_GROUPS for name in names}
RETURN_SOURCES = [
    "app/bulk/datasets.py", "mcp/analyst_mcp.py", "mcp/bulk_tools.py", "mcp/earnings_tools.py", "mcp/holder_tools.py", "mcp/limit_reason_tools.py", "mcp/literature_tools.py",
    "mcp/log_mcp.py",
    "mcp/market_tools.py", "mcp/model_tools.py", "mcp/paper_mcp.py", "mcp/screen_tools.py",
    "app/paper_trade/orders.py", "app/paper_trade/views.py", "app/paper_trade/margin.py",
]


def _descriptions(node: object, names: bool = False) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and not names:
                yield value
            else:
                yield from _descriptions(value, key == "properties")
    elif isinstance(node, list):
        for value in node:
            yield from _descriptions(value)


def _leaks(texts: Iterator[str] | list[str]) -> list[str]:
    return [f"{hit[0]} ← {text}" for text in texts if (hit := INTERNALS.search(text))]


SERVERS = {
    "admin": (lambda: log_mcp.instructions(set(log_mcp.TOOLS)), log_mcp.tools_list),
    "analyst": (analyst_mcp.instructions, analyst_mcp.tools),
    "paper": (lambda: paper_mcp.INSTRUCTIONS, paper_mcp.tools),
    "pit": (lambda: pit_mcp.instructions(log_mcp), lambda: pit_mcp.tools(log_mcp)),
}


@pytest.mark.parametrize("server", SERVERS)
def test_descriptions_say_how_to_use_and_not_how_it_is_built(server: str) -> None:
    instructions, tools = SERVERS[server]
    assert _leaks([instructions()]) == []
    leaks = {tool["name"]: _leaks(_descriptions(tool)) for tool in tools() if tool["name"] not in OPS_TOOLS}
    assert {name: found for name, found in leaks.items() if found} == {}


OPS_CODE = {fn.__name__ for name, (_, _, fn) in log_mcp.TOOLS.items() if name in OPS_TOOLS} | {"_job_error"}
OWNER_PAGE = {"create_app"}


def _sentences(path: str) -> Iterator[str]:
    for top in ast.parse((ROOT / path).read_text(encoding="utf-8")).body:
        if isinstance(top, ast.AnnAssign) and getattr(top.target, "id", "") == "TOOLS" or getattr(top, "name", "") in OPS_CODE | OWNER_PAGE:
            continue
        for node in ast.walk(top):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(r"[ぁ-んァ-ヶ一-龠]|^[a-z]\w* \w", node.value):
                yield node.value


@pytest.mark.parametrize("path", RETURN_SOURCES)
def test_returned_sentences_do_not_name_jobs_files_or_routes(path: str) -> None:
    assert _leaks(_sentences(path)) == []
