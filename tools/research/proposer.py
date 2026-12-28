from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter
from typing import Any

SECONDS_PER_CALL = 900
ANSWER_TOOL = "StructuredOutput"
SIGN_IN = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")
SWITCHED_OFF = ("CURRENT_DATE", "ENVIRONMENT_INFO", "ATTACHMENTS", "CLAUDE_MDS", "AUTO_MEMORY")
CLI_PREAMBLE = ("x-anthropic-billing-header:", "You are a Claude agent, built on Anthropic's Claude Agent SDK.")


@dataclass(frozen=True)
class Question:
    system: str
    prompt: str
    schema: Mapping[str, Any]
    model: str
    budget_usd: float


@dataclass(frozen=True)
class Reply:
    answer: Mapping[str, Any] | None
    problem: str | None
    raw: str
    model: str
    tokens: Mapping[str, int]
    cost_usd: float
    seconds: float


@dataclass(frozen=True)
class Vendor:
    ask: Callable[[Question], Reply]
    refuse_unless_isolated: Callable[[Question], None]


class NotIsolated(Exception):
    pass


def _claude(question: Question, extra_env: Mapping[str, str], seconds: float) -> tuple[str, str | None]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") or k in SIGN_IN}
    env |= {f"CLAUDE_CODE_DISABLE_{name}": "1" for name in SWITCHED_OFF}
    argv = ["claude", "-p", question.prompt, "--system-prompt", question.system, "--tools", "", "--strict-mcp-config",
            "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence", "--model", question.model,
            "--max-budget-usd", str(question.budget_usd), "--json-schema", json.dumps(question.schema, ensure_ascii=False),
            "--output-format", "stream-json", "--verbose"]
    with tempfile.TemporaryDirectory(prefix="propose-") as work, tempfile.TemporaryFile() as out:
        try:
            subprocess.run(argv, cwd=work, env=env | extra_env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                           timeout=seconds, check=False)
            stopped = None
        except subprocess.TimeoutExpired:
            stopped = f"{seconds:.0f} 秒たっても返らない"
        out.seek(0)
        return out.read().decode("utf-8", "replace"), stopped


def _events(raw: str) -> Iterator[dict[str, Any]]:
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def _tools(events: list[dict[str, Any]]) -> set[str]:
    offered = {name for e in events if e.get("subtype") == "init" for name in (*e.get("tools", ()), *e.get("mcp_servers", ()))}
    content = [c for e in events if e.get("type") == "assistant" for c in e["message"].get("content", ())]
    return {str(name) for name in offered} | {str(c.get("name")) for c in content if str(c.get("type")).endswith("tool_use")}


def read_stream(raw: str, stopped: str | None, seconds: float) -> Reply:
    events = list(_events(raw))
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    answer = result.get("structured_output")
    if others := sorted(_tools(events) - {ANSWER_TOOL}):
        problem = f"道具が使える状態だった: {', '.join(others)}"
    elif stopped or not result:
        problem = stopped or f"途中で止まった: {raw[-300:]}"
    elif result.get("is_error") or not isinstance(answer, dict):
        problem = f"答えが無い: {result.get('subtype')} {str(result.get('result') or result.get('errors') or '')[:300]}"
    else:
        problem = None
    tokens = {k: v for k, v in (result.get("usage") or {}).items() if k.endswith("_tokens") and isinstance(v, int)}
    return Reply(None if problem else answer, problem, raw, ",".join(sorted(result.get("modelUsage") or {})), tokens,
                 float(result.get("total_cost_usd") or 0), seconds)


def ask_claude(question: Question) -> Reply:
    started = perf_counter()
    raw, stopped = _claude(question, {}, SECONDS_PER_CALL)
    return read_stream(raw, stopped, perf_counter() - started)


def _texts(content: Any) -> list[str]:
    return [content] if isinstance(content, str) else [str(c.get("text", c)) for c in content]


def refuse_unless_claude_is_isolated(question: Question) -> None:
    sent: list[dict[str, Any]] = []

    class Listener(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            if "/messages" in self.path:
                sent.append(json.loads(body))
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"type":"error","error":{"type":"invalid_request_error","message":"stop"}}')

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Listener)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="propose-home-") as home:
            raw, _ = _claude(question, {
                "HOME": home, "CLAUDE_CONFIG_DIR": str(Path(home) / ".claude"), "CLAUDE_CODE_OAUTH_TOKEN": "",
                "ANTHROPIC_AUTH_TOKEN": "", "ANTHROPIC_API_KEY": "dummy", "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}"}, 60)
    finally:
        server.shutdown()
        server.server_close()
    if not sent:
        raise NotIsolated(f"claude が何を送るか確かめられない: {raw[-300:]}")
    for request in sent:
        texts = [t for part in (request.get("system") or (), *(m["content"] for m in request["messages"])) for t in _texts(part)]
        ours = {question.system, question.prompt}
        if extra := [t for t in texts if t not in ours and not t.startswith(CLI_PREAMBLE)]:
            raise NotIsolated(f"claude が、渡していない文を足している: {extra[0][:500]}")
        if tools := sorted({t["name"] for t in request.get("tools", ())} - {ANSWER_TOOL}):
            raise NotIsolated(f"claude に道具が残っている: {', '.join(tools)}")


VENDORS = {"claude": Vendor(ask_claude, refuse_unless_claude_is_isolated)}
