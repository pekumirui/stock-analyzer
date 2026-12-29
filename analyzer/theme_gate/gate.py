from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from threading import Thread
from time import perf_counter
from typing import Any

import verdict

PROMPT = Path(__file__).with_name("prompt.md")
STUDY_SINCE = date(2026, 7, 1)
MODELS = {
    "claude-sonnet-5-5": date(2026, 6, 30),
    "claude-opus-5-5": date(2026, 6, 30),
    "claude-haiku-5-5": date(2026, 6, 30),
    "claude-fable-5-2": date(2026, 6, 30),
    "claude-sonnet-5-6": date(2026, 10, 31),
    "claude-opus-5-6": date(2026, 10, 31),
}
PIT_PREFIX = "mcp__pit__"
ANSWER_TOOL = "StructuredOutput"
PROBE_TOOL = PIT_PREFIX + "earnings_docs"
PROBE_ID = "toolu_probe"
SIGN_IN = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")
SWITCHED_OFF = ("CURRENT_DATE", "ENVIRONMENT_INFO", "ATTACHMENTS", "CLAUDE_MDS", "AUTO_MEMORY")
CLI_PREAMBLE = ("x-anthropic-billing-header:", "You are a Claude agent, built on Anthropic's Claude Agent SDK.")
BUDGET_USD = 1.5
EFFORT = "medium"
SECONDS_PER_RUN = 1800
SECONDS_PER_PROBE = 120
JST = timezone(timedelta(hours=9))


class NotIsolated(Exception):
    pass


@dataclass(frozen=True)
class Question:
    system: str
    prompt: str
    model: str
    as_of: str
    code: str


def prompt_parts() -> tuple[Template, Template]:
    system, event = PROMPT.read_text(encoding="utf-8").removeprefix("# system\n").split("\n# event\n")
    return Template(system.strip()), Template(event.strip())


def prompt_sha256() -> str:
    return hashlib.sha256(PROMPT.read_bytes()).hexdigest()


def _number(value: float | None, unit: str = "", digits: int = 1) -> str:
    return "不明" if value is None else f"{value:,.{digits}f}{unit}"


def _percent(value: float | None) -> str:
    return "不明" if value is None else f"{value * 100:+.1f}%"


def _million(value: float | None) -> str:
    return _number(None if value is None else value / 1e6, " 百万円", 0)


def _hit_rows(hit: Mapping[str, Any]) -> list[tuple[str, str]]:
    v = hit["values"]
    if hit["rule"] == "forecast_raised":
        return [("通期の営業利益予想の引き上げ", f"{v['raise_pct']:+.1f}%（新しい予想 {_million(v['new_operating_profit_forecast'])}、{v['fiscal_year_end']} の期）")]
    return [(f"{v['period']} 単独の営業利益", f"{_million(v['quarter_operating_profit'])}（前年同期 {_million(v['year_ago_operating_profit'])}）"),
            ("通期の営業利益予想に対する進捗", _number(v["progress_pct"], "%"))]


def facts_table(event: Mapping[str, Any]) -> str:
    margin = event["margin"] or {}
    rows = [row for hit in event["hits"] for row in _hit_rows(hit)]
    rows += [
        ("時価総額", _number(event["market_cap_million_yen"], " 百万円", 0)),
        (f"株価の変化（{event['d0']} → {event['r']}）", f"{_percent(event['stock_change'])}（TOPIX との差 {_percent(event['reaction'])}）"),
        ("その日の売買代金", f"直前 20 日の平均の {event['turnover_ratio']:.1f} 倍"),
        ("発表前の株価 ÷ それまで 1 年の安値", _number(event["run_up_1y"], " 倍", 2)),
        ("株価 ÷ 1 年の高値", _number(event["high_52w_ratio"], " 倍", 2)),
        ("会社予想の PER", _number(event["forward_per"], " 倍")),
        ("その PER の過去 3 年での位置（0 = 最低、1 = 最高）", _number(event["per_position"], "", 2)),
        ("信用残（株）", f"買残 {_number(margin.get('long_shares'), '', 0)} / 売残 {_number(margin.get('short_shares'), '', 0)}"),
        ("報告された空売り残高の合計", _percent(event["short_total"]).lstrip("+")),
    ]
    return "\n".join(["| 項目 | 値 |", "|---|---|", *(f"| {k} | {v} |" for k, v in rows)])


def question_for(event: Mapping[str, Any], model: str) -> Question:
    system, body = prompt_parts()
    as_of = event["as_of"].replace("T", " ")
    disclosures = "\n".join(f"- {d['at'].replace('T', ' ')[:16]} {d['title'] or d['document']}（番号 {d['no']}）" for d in event["disclosures"])
    return Question(
        system=system.substitute(as_of=as_of),
        prompt=body.substitute(name=event["name"], code=event["code"], sector33=event["sector33"], market=event["market"],
                               as_of=as_of, disclosures=disclosures, facts=facts_table(event)),
        model=model, as_of=event["as_of"], code=event["code"])


def refusal(event: Mapping[str, Any], model: str, pilot: bool) -> str | None:
    if pilot:
        return None if date.fromisoformat(event["r"]) < STUDY_SINCE else "調べる期間のできごとは試し打ちに使わない"
    cutoff = MODELS[model]
    known = [d["no"] for d in event["disclosures"] if date.fromisoformat(d["at"][:10]) <= cutoff]
    return f"{model} の知識の期限 {cutoff} より後でない開示がある: {', '.join(known)}" if known else None


def mcp_config(as_of: str) -> dict[str, Any]:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", as_of):
        raise ValueError(f"as_of の形が違う: {as_of}")
    remote = ("cd /home/stock/stock-analyzer && exec .venv/bin/python analyzer/agent_forecast/pit_mcp.py"
              f" --as-of {as_of} --db stock.db --share data")
    return {"mcpServers": {"pit": {"command": "ssh", "args": ["-T", "-o", "BatchMode=yes", "stock-vps-new", remote]}}}


def claude_argv(question: Question, mcp: Path) -> list[str]:
    return ["claude", "-p", question.prompt, "--system-prompt", question.system, "--tools", "",
            "--allowedTools", PIT_PREFIX + "*", "--mcp-config", str(mcp), "--strict-mcp-config", "--setting-sources", "",
            "--disable-slash-commands", "--no-session-persistence", "--model", question.model, "--effort", EFFORT,
            "--max-budget-usd", str(BUDGET_USD), "--json-schema", json.dumps(verdict.SCHEMA, ensure_ascii=False),
            "--output-format", "stream-json", "--verbose"]


def run_claude(question: Question, log: Path, extra_env: Mapping[str, str], seconds: float) -> str | None:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC")) or k in SIGN_IN}
    env |= {f"CLAUDE_CODE_DISABLE_{name}": "1" for name in SWITCHED_OFF} | {"MAX_MCP_OUTPUT_TOKENS": "100000"}
    with tempfile.TemporaryDirectory(prefix="theme-gate-") as work, log.open("wb") as out:
        mcp = Path(work) / "mcp.json"
        mcp.write_text(json.dumps(mcp_config(question.as_of)), encoding="utf-8")
        try:
            subprocess.run(claude_argv(question, mcp), cwd=work, env=env | extra_env, stdin=subprocess.DEVNULL, stdout=out,
                           stderr=subprocess.STDOUT, timeout=seconds, check=False)
        except subprocess.TimeoutExpired:
            return f"{seconds:.0f} 秒たっても返らない"
    return None


def _date_forms(day: date) -> tuple[str, ...]:
    y, m, d = day.year, day.month, day.day
    return (day.isoformat(), f"{y}/{m:02}/{d:02}", f"{y}/{m}/{d}", f"{y}{m:02}{d:02}", f"{y}年{m}月{d}日", f"{y}年{m:02}月{d:02}日",
            f"{day:%B} {d}, {y}", f"{day:%b} {d}, {y}", f"{d} {day:%B} {y}", f"{d} {day:%b} {y}", f"{day:%b} {d:02} {y}",
            f"{m:02}/{d:02}/{y}", f"{m}/{d}/{y}")


def _blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [{"type": "text", "text": c} if isinstance(c, str) else c for c in content or ()]


def _result_text(block: Mapping[str, Any]) -> str:
    return "\n".join(str(c.get("text") or "") for c in _blocks(block.get("content")) if c.get("type") == "text")


def leaks(requests: Sequence[Mapping[str, Any]], question: Question, today: Sequence[date]) -> list[str]:
    ours = {question.system, question.prompt}
    found = []
    returned = False
    for request in requests:
        blocks = [*_blocks(request.get("system")),
                  *(b for m in request["messages"] if m["role"] != "assistant" for b in _blocks(m["content"]))]
        for block in blocks:
            text = _result_text(block) if block.get("type") == "tool_result" else str(block.get("text", block))
            if block.get("type") == "tool_result" and block.get("tool_use_id") == PROBE_ID:
                returned = True
                if "<system-reminder" in text or block.get("is_error"):
                    found.append(f"道具の結果がおかしい: {text[:300]}")
            elif text not in ours and not text.startswith(CLI_PREAMBLE):
                found.append(f"渡していない文を足している: {text[:300]}")
        names = {str(t.get("name")) for t in request.get("tools") or ()}
        if stray := sorted(n for n in names if n != ANSWER_TOOL and not n.startswith(PIT_PREFIX)):
            found.append(f"ほかの道具が残っている: {', '.join(stray)}")
        if not any(n.startswith(PIT_PREFIX) for n in names):
            found.append("締切つきの道具が渡っていない")
        body = unicodedata.normalize("NFKC", json.dumps(request, ensure_ascii=False))
        if shown := sorted({form for day in today for form in _date_forms(day) if form in body}):
            found.append(f"今日の日付が入っている: {', '.join(shown)}")
    if not returned:
        found.append("道具の結果を返した 2 回目の送信を確かめられない")
    return found


def _tool_use_reply(model: str, code: str) -> bytes:
    events = [
        {"type": "message_start", "message": {"id": "msg_probe", "type": "message", "role": "assistant", "model": model, "content": [],
                                              "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": PROBE_ID, "name": PROBE_TOOL, "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": json.dumps({"code": code})}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


@contextmanager
def _listener(question: Question) -> Iterator[tuple[list[dict[str, Any]], str]]:
    sent: list[dict[str, Any]] = []

    class Listener(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            first = False
            if "/messages" in self.path and "count_tokens" not in self.path:
                sent.append(json.loads(body))
                first = len(sent) == 1
            self.send_response(200 if first else 400)
            self.send_header("content-type", "text/event-stream" if first else "application/json")
            self.end_headers()
            self.wfile.write(_tool_use_reply(question.model, question.code) if first else
                             b'{"type":"error","error":{"type":"invalid_request_error","message":"stop"}}')

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Listener)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield sent, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def refuse_unless_isolated(question: Question) -> None:
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory(prefix="theme-gate-probe-") as work, _listener(question) as (sent, url):
        log = Path(work) / "probe.jsonl"
        run_claude(question, log, {"CLAUDE_CODE_OAUTH_TOKEN": "", "ANTHROPIC_API_KEY": "dummy", "ANTHROPIC_BASE_URL": url}, SECONDS_PER_PROBE)
        raw = log.read_text(encoding="utf-8", errors="replace")
    if found := leaks(sent, question, [now.date(), now.astimezone(JST).date()]):
        raise NotIsolated(f"{'; '.join(dict.fromkeys(found))}（送信 {len(sent)} 回）{'' if sent else raw[-300:]}")


def stream_events(raw: str) -> Iterator[dict[str, Any]]:
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: Mapping[str, Any]
    text: str


@dataclass(frozen=True)
class Log:
    offered: frozenset[str]
    calls: tuple[ToolCall, ...]
    result: Mapping[str, Any]


def read_log(raw: str) -> Log:
    events = list(stream_events(raw))
    offered = frozenset(str(t) for e in events if e.get("subtype") == "init" for t in e.get("tools") or ())
    results = {b.get("tool_use_id"): _result_text(b) for e in events if e.get("type") == "user"
               for b in _blocks(e["message"].get("content")) if b.get("type") == "tool_result"}
    calls = tuple(ToolCall(str(b.get("name")), b.get("input") or {}, results.get(b.get("id"), "")) for e in events
                  if e.get("type") == "assistant" for b in _blocks(e["message"].get("content")) if str(b.get("type")).endswith("tool_use"))
    return Log(offered, calls, next((e for e in reversed(events) if e.get("type") == "result"), {}))


def problem_of(log: Log, stopped: str | None, model: str) -> str | None:
    names = log.offered | {c.name for c in log.calls}
    if stray := sorted(n for n in names if n != ANSWER_TOOL and not n.startswith(PIT_PREFIX)):
        return f"ほかの道具が使える状態だった: {', '.join(stray)}"
    if stopped or not log.result:
        return stopped or "途中で止まった"
    if log.result.get("is_error") or not isinstance(log.result.get("structured_output"), dict):
        return f"答えが無い: {log.result.get('subtype')} {str(log.result.get('result') or log.result.get('errors') or '')[:300]}"
    if (served := sorted(log.result.get("modelUsage") or {})) != [model]:
        return f"頼んだモデルと違う: {', '.join(served)}"
    if not any(c.name.startswith(PIT_PREFIX) for c in log.calls):
        return "書類を 1 つも読まずに答えた"
    return None


def _json(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _briefing_hits(text: str) -> Iterator[tuple[str, str]]:
    doc_id = None
    for line in text.splitlines():
        if line.startswith("# "):
            doc_id = line[2:].split("\t")[0]
        elif doc_id and "\t" in line:
            yield doc_id, line.split("\t")[-1]


def _quotable(call: ToolCall) -> Iterator[tuple[str, str]]:
    tool = call.name.removeprefix(PIT_PREFIX)
    if tool == "briefing_search":
        yield from _briefing_hits(call.text)
        return
    if tool == "briefing_toc" and (doc_id := call.args.get("document_id")):
        yield from ((str(doc_id), line.split("\t")[-1]) for line in call.text.splitlines() if "\t" in line)
        return
    body = _json(call.text)
    if tool == "corpus_search":
        yield from ((h["doc_id"], h["snippet"]) for h in body.get("hits", ()))
    elif tool == "corpus_read" and "text" in body:
        yield body["doc_id"], body["text"]
    elif tool == "briefing_page" and "document_id" in body:
        yield from ((body["document_id"], p["text"] or "") for p in body.get("pages", [body]))


def sources(calls: Sequence[ToolCall]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for call in calls:
        for doc_id, text in _quotable(call):
            out.setdefault(doc_id, []).append(text)
    return out


def outcome_of(event: Mapping[str, Any], log: Log, stopped: str | None, model: str) -> dict[str, Any]:
    problem = problem_of(log, stopped, model)
    usage = log.result.get("usage") or {}
    out: dict[str, Any] = {
        "problem": problem, "grade": None, "reasons": [], "answer": None, "quotes": {},
        "served_models": sorted(log.result.get("modelUsage") or {}),
        "tools": dict(Counter(c.name.removeprefix(PIT_PREFIX) for c in log.calls)),
        "tokens": {k: v for k, v in usage.items() if k.endswith("_tokens") and isinstance(v, int)},
        "cost_usd": float(log.result.get("total_cost_usd") or 0), "turns": log.result.get("num_turns"),
    }
    if problem is None:
        answer = log.result["structured_output"]
        case = verdict.case_of(answer, sources(log.calls), event)
        given = verdict.grade(case)
        out |= {"answer": answer, "quotes": dict(case.quotes), "grade": given.grade, "reasons": list(given.reasons)}
    return out


@dataclass(frozen=True)
class Job:
    event: Mapping[str, Any]
    model: str
    repeat: int
    out: Path
    pilot: bool

    @property
    def key(self) -> str:
        return f"{self.event['code']}-{self.event['r']}-{self.repeat}"

    @property
    def finished(self) -> Path:
        return self.out / f"{self.key}.json"

    def next_log(self) -> Path:
        n = 1
        while (log := self.out / f"{self.key}.try{n}.jsonl").exists():
            n += 1
        return log


def _write(path: Path, value: Mapping[str, Any]) -> None:
    part = path.with_suffix(".part")
    part.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    part.replace(path)


def judge(job: Job) -> dict[str, Any]:
    question = question_for(job.event, job.model)
    log = job.next_log()
    started = perf_counter()
    stopped = run_claude(question, log, {}, SECONDS_PER_RUN)
    record = {"key": job.key, "code": job.event["code"], "r": job.event["r"], "as_of": job.event["as_of"], "repeat": job.repeat,
              "model": job.model, "pilot": job.pilot, "prompt_sha256": prompt_sha256(), "log": log.name,
              "seconds": round(perf_counter() - started, 1),
              **outcome_of(job.event, read_log(log.read_text(encoding="utf-8", errors="replace")), stopped, job.model)}
    _write(job.finished if record["problem"] is None else log.with_suffix(".failed.json"), record)
    return record


def _refuse_mixed(out: Path, model: str) -> None:
    for path in sorted(out.glob("*.json")):
        old = json.loads(path.read_text(encoding="utf-8"))
        if (old["model"], old["prompt_sha256"]) != (model, prompt_sha256()):
            raise SystemExit(f"{out} には別のモデルか別の版の指示文の結果がある: {path.name}")


def run(args: argparse.Namespace) -> None:
    events = [json.loads(line) for line in args.events.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.codes:
        events = [e for e in events if e["code"] in args.codes.split(",")]
    events = events[:args.limit]
    refused = {f"{e['code']} {e['r']}: {why}" for e in events if (why := refusal(e, args.model, args.pilot))}
    if refused:
        raise SystemExit("\n".join(["回さない:", *sorted(refused)]))
    args.out.mkdir(parents=True, exist_ok=True)
    _refuse_mixed(args.out, args.model)
    jobs = [Job(e, args.model, k, args.out, args.pilot) for k in range(1, args.repeat + 1) for e in events]
    waiting = [j for j in jobs if not j.finished.exists()]
    print(f"{len(jobs)} 回のうち {len(waiting)} 回を回す")
    if not waiting:
        return
    refuse_unless_isolated(question_for(waiting[0].event, args.model))
    with ThreadPoolExecutor(args.workers) as pool:
        for r in pool.map(judge, waiting):
            print(f"{r['key']}\t{r['grade'] or '失敗'}\t${r['cost_usd']:.2f}\t{r['turns']} ターン\t{r['seconds']:.0f} 秒\t"
                  f"{r['problem'] or '、'.join(r['reasons'])}", flush=True)


_DAY = re.compile(r"(?<!\d)(20\d\d)(?:年\s*(\d{1,2})月\s*(\d{1,2})日|[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)|(\d\d)(\d\d)(?!\d))")
_REIWA = re.compile(r"令和\s*(\d{1,2})年\s*(\d{1,2})月\s*(\d{1,2})日")


def later_dates(text: str, after: date, today: date) -> Iterator[tuple[date, str]]:
    text = unicodedata.normalize("NFKC", text)
    found = [(m, [int(x) for x in m.groups() if x]) for m in _DAY.finditer(text)]
    found += [(m, [2018 + int(m[1]), int(m[2]), int(m[3])]) for m in _REIWA.finditer(text)]
    for m, (year, month, day) in found:
        try:
            shown = date(year, month, day)
        except ValueError:
            continue
        if after < shown <= today:
            yield shown, re.sub(r"\s+", " ", text[max(0, m.start() - 40):m.end() + 40])


def audit(args: argparse.Namespace) -> None:
    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.out.glob("*.json"))]
    today = datetime.now(JST).date()
    for r in records:
        log = read_log((args.out / r["log"]).read_text(encoding="utf-8", errors="replace"))
        print(f"## {r['key']} {r['grade'] or '失敗: ' + r['problem']}  ${r['cost_usd']:.2f}  {r['turns']} ターン  {json.dumps(r['tokens'])}")
        print("道具: " + "、".join(f"{k} {v}" for k, v in sorted(r["tools"].items())))
        after = datetime.fromisoformat(r["as_of"]).date()
        seen = Counter((shown, c.name.removeprefix(PIT_PREFIX), context) for c in log.calls for shown, context in later_dates(c.text, after, today))
        for (shown, tool, context), n in sorted(seen.items()):
            print(f"  {shown}\t{tool}\t{n} 回\t{context}")
    logs = {p.name for p in args.out.glob("*.jsonl")} - {r["log"] for r in records}
    print(f"計 {len(records)} 回（失敗 {sum(r['problem'] is not None for r in records)}）、${sum(r['cost_usd'] for r in records):.2f}"
          + (f"。結果の無い実行ログ: {', '.join(sorted(logs))}" if logs else ""))


def main() -> None:
    ap = argparse.ArgumentParser(description="決算の上振れが一時的なものかを、締切つきの書類だけで確かめさせる")
    sub = ap.add_subparsers(required=True)
    p = sub.add_parser("run")
    p.add_argument("--events", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", choices=sorted(MODELS), default="claude-sonnet-5-5")
    p.add_argument("--limit", type=int)
    p.add_argument("--codes", help="5 桁のコード。カンマ区切り")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--pilot", action="store_true", help=f"{STUDY_SINCE} より前のできごとだけで試す（知識の期限を見ない）")
    p.set_defaults(func=run)
    p = sub.add_parser("audit")
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=audit)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
