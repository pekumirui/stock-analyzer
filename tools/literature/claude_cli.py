from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from app.literature import convert
from app.literature.convert import Answer, Part

PASSED_ENV = ("HOME", "PATH", "USER", "LANG", "LC_ALL", "TMPDIR", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")
PDF_NAME = "paper.pdf"
READ_PAGES = 20
TIMEOUT_SEC = 2400
UNKNOWN_RESET_SEC = 1800
LIMIT_TEXT = re.compile(r"hit your .{0,40}limit|usage limit|out of (?:usage )?credits", re.I)


class Trouble(Exception):
    pass


class NotOnPlan(Exception):
    pass


class Limited(Exception):
    def __init__(self, resets_at: float, why: str) -> None:
        super().__init__(why)
        self.resets_at = resets_at


@dataclass(frozen=True)
class Window:
    used: float
    resets_at: float


@dataclass
class Spent:
    parts: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0

    def add(self, other: Spent) -> None:
        self.parts += other.parts
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.usd += other.usd


@dataclass(frozen=True)
class Reply:
    text: str
    stop: str
    spent: Spent = field(default_factory=Spent)


def _windows(info: Mapping) -> dict[str, Window]:
    return {name: Window(float(w.get("utilization") or 0), float(w.get("resetsAt") or 0))
            for name, w in (info.get("unifiedWindows") or {}).items()}


def _finished(event: Mapping, limit: Mapping) -> Reply:
    usage, text = event.get("usage") or {}, str(event.get("result") or "")
    spent = Spent(1, sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                  int(usage.get("output_tokens") or 0), float(event.get("total_cost_usd") or 0))
    if event.get("stop_reason") == "refusal":
        return Reply(text, "refusal", spent)
    if not event.get("is_error") and event.get("subtype") == "success":
        return Reply(text, str(event.get("stop_reason") or ""), spent)
    status = event.get("api_error_status")
    said = f"{status or event.get('subtype')} {text[:200]}"
    if status == 429 or LIMIT_TEXT.search(text):
        raise Limited(float(limit.get("resetsAt") or 0) or time.time() + UNKNOWN_RESET_SEC, said)
    if status in (401, 403):
        raise NotOnPlan(f"claude にログインできていない: {said}")
    raise Trouble(said)


def read_events(lines: Iterable[str], on_windows: Callable[[dict[str, Window]], None]) -> Reply:
    limit: Mapping = {}
    other = ""
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            other = line.strip() or other
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init" and event.get("apiKeySource") != "none":
            raise NotOnPlan(f"契約枠でなく API の鍵で動こうとした（{event.get('apiKeySource')}）")
        if kind == "rate_limit_event":
            limit = event.get("rate_limit_info") or {}
            on_windows(_windows(limit))
            if limit.get("status") == "rejected" or limit.get("isUsingOverage"):
                raise Limited(float(limit.get("resetsAt") or 0) or time.time() + UNKNOWN_RESET_SEC,
                              f"{limit.get('rateLimitType')} {'追加の課金に移った' if limit.get('isUsingOverage') else '使い切った'}")
        if kind == "result":
            return _finished(event, limit)
    raise Trouble(f"結果を返さずに終わった {other[:300]}".rstrip())


def _kill(child: subprocess.Popen[str]) -> None:
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class Claude:
    def __init__(self, command: Sequence[str], on_windows: Callable[[dict[str, Window]], None]) -> None:
        self.command = tuple(command)
        self.on_windows = on_windows
        self.lock = threading.RLock()
        self.children: set[subprocess.Popen[str]] = set()
        self.closed = False

    def close(self) -> None:
        with self.lock:
            self.closed = True
            for child in self.children:
                _kill(child)

    def _start(self, cwd: str, prompt: str) -> subprocess.Popen[str]:
        env = {k: os.environ[k] for k in PASSED_ENV if k in os.environ}
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(convert.MAX_OUTPUT_TOKENS)
        with tempfile.TemporaryFile("w+", encoding="utf-8") as stdin, self.lock:
            if self.closed:
                raise Trouble("止めた")
            stdin.write(prompt)
            stdin.seek(0)
            child = subprocess.Popen(
                [*self.command, "-p", "--model", convert.MODEL, "--effort", convert.EFFORT, "--system-prompt", convert.SYSTEM,
                 "--tools", "Read", "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "",
                 "--no-session-persistence", "--output-format", "stream-json", "--verbose"],
                cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", start_new_session=True)
            self.children.add(child)
        return child

    def transcribe(self, source: convert.Source, part: Part) -> tuple[Answer, Spent]:
        pages = len(convert.shown_pages(source, part))
        ranges = " と ".join(f"{a}-{min(a + READ_PAGES - 1, pages)}" for a in range(1, pages + 1, READ_PAGES))
        prompt = (f"{PDF_NAME} を Read の pages に {ranges} を渡して見て、論文を書き起こす。取り出した文字は下にある。\n\n"
                  f"{convert.request_text(source, part, with_text=True)}")
        with tempfile.TemporaryDirectory(prefix="literature-") as cwd:
            (Path(cwd) / PDF_NAME).write_bytes(convert.part_pdf(source, part))
            child = self._start(cwd, prompt)
            timer = threading.Timer(TIMEOUT_SEC, _kill, [child])
            timer.start()
            try:
                reply = read_events(child.stdout, self.on_windows)
            finally:
                timer.cancel()
                _kill(child)
                child.wait()
                child.stdout.close()
                with self.lock:
                    self.children.discard(child)
        return Answer(part, reply.text, reply.stop), reply.spent
