from __future__ import annotations

import argparse
import calendar
import json
import os
import re
import shutil
import sqlite3
import subprocess  # nosec B404
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from string import Template

import forecast_db
import pit
from pit_mcp import POLICIES as PIT_POLICIES

DEFAULT_ROOT = Path("data/forecast/targets")
DEFAULT_CONDITION = "mcp"
DEFAULT_REMOTE = "stock-vps-pit"
MCP_SERVER = "pit"
VENDOR = "claude"
VENDORS = ("claude", "gemini")
AGY_AGENT = "pit-only"
SSH = ("ssh", "-T", "-o", "BatchMode=yes")
# KAB-771（マージしない検証）: --remote local は VPS の代わりに手元の deploy/pit_command.sh を呼ぶ。
# PIT_APP_DIR（既定はこのリポジトリ）に stock.db と data/ を置く
LOCAL = "local"
REPO = Path(__file__).resolve().parents[2]


def remote_argv(host: str, *words: str) -> list[str]:
    if host == LOCAL:
        app = Path(os.environ.setdefault("PIT_APP_DIR", str(REPO)))
        if words[0] == "mcp":
            # data/ は読み取り専用の sshfs。immutable で開かないと briefings.db が開けない
            return [str(app / ".venv/bin/python"), str(app / "analyzer/agent_forecast/pit_mcp.py"),
                    "--db", str(app / "stock.db"), "--share", str(app / "data"), "--immutable",
                    "--forecast-db", str(app / "data/forecast/forecasts.db"), "--run-id", words[1]]
        return [str(REPO / "deploy" / "pit_command.sh"), *words]
    return [*SSH, host, *words]


WEEKDAYS = "月火水木金土日"
PIT_SOURCE = (
    "- 提供されたツール（開示の文章 `corpus_search` / `corpus_read`、決算説明資料 `briefing_search` / "
    "`briefing_toc` / `briefing_page`、財務 `financial_statements`・セグメント `segments`・"
    "短信の決算表と会社予想 `earnings_detail`・株式数と分割 `share_actions`、"
    "月次 `monthly_list` / `monthly_get`、為替 `fx_rate` / `fx_rates`、"
    "米国・日本のマクロ指標 `macro_list` / `macro_series` / `macro_value`）\n"
)
PRICE_SOURCE = ("- 下に載せた、締切までに確定した直近 60 営業日の株価と TOPIX の終値"
                "（さらに前は `stock_prices`）\n")
PRICE_DAYS = 60


def price_block(db: Path, code: str, as_of: datetime) -> str:
    """KAB-771: 条件 mcp_price でプロンプトに必ず載せる株価。stock_prices と同じ締切で切る。"""
    import pit_mcp
    con = sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)
    try:
        prices = pit_mcp.stock_prices(con, code, as_of, PRICE_DAYS)["prices"]
    finally:
        con.close()
    if not prices:
        return ""
    rows = "\n".join(f"| {p['date']} | {p['close']:g} | {'' if p['topix'] is None else format(p['topix'], 'g')} |"
                     for p in prices)
    return f"\n### 株価（終値、分割調整済み）と TOPIX\n\n| 日付 | 終値 | TOPIX |\n|---|---|---|\n{rows}\n"
WEB_SOURCE = "- Web 検索（`WebSearch`）とページ取得（`WebFetch`）\n"
KNOWLEDGE = "- 会計や業界についての一般的な知識\n\n"
UNANNOUNCED = "締切は今（$today）で、この決算はまだ発表されていません。"
PIT_CUTOFF = "ツールは $today の締切までに公表された情報だけを返します。"
WEB_TOOLS = forecast_db.WEB_TOOLS
PIT_PREFIX = f"mcp__{MCP_SERVER}__"
JSON_RETRY = ("前の返答の JSON は読めませんでした（{problem}）。予想の中身は変えずに、同じ形の JSON を "
              "```json のコードブロックで 1 つだけ出し直してください。")
WEB_PAST = timedelta(minutes=15)
WEB_FUTURE = timedelta(minutes=5)


@dataclass(frozen=True)
class Condition:
    pit: bool
    web: bool
    sources: str

    @property
    def allowed_tools(self) -> tuple[str, ...]:
        return (*((PIT_PREFIX,) if self.pit else ()), *(WEB_TOOLS if self.web else ()))


CONDITIONS = {
    "mcp": Condition(pit=True, web=False, sources=(
        PIT_SOURCE + KNOWLEDGE + PIT_CUTOFF + "$today より後の出来事は、仮に知っていても使わないでください。ファイルは読めません。"
    )),
    "mcp_price": Condition(pit=True, web=False, sources=(
        PIT_SOURCE + PRICE_SOURCE + KNOWLEDGE + PIT_CUTOFF
        + "$today より後の出来事は、仮に知っていても使わないでください。ファイルは読めません。"
    )),
    "web": Condition(pit=False, web=True, sources=WEB_SOURCE + KNOWLEDGE + UNANNOUNCED + "ファイルは読めません。"),
    "mcp_web": Condition(pit=True, web=True, sources=(
        PIT_SOURCE + WEB_SOURCE + KNOWLEDGE + UNANNOUNCED + PIT_CUTOFF + "ファイルは読めません。"
    )),
}


def _jp_date(d: date, *, weekday: bool = False) -> str:
    s = f"{d.year} 年 {d.month} 月 {d.day} 日"
    return f"{s}（{WEEKDAYS[d.weekday()]}）" if weekday else s


def _quarter(fye: str, q: int) -> tuple[date, date]:
    y, m = map(int, fye.split("-"))
    k = y * 12 + m - 12 + 3 * (q - 1)
    sy, sm = k // 12, k % 12 + 1
    ek = k + 2
    ey, em = ek // 12, ek % 12 + 1
    return date(sy, sm, 1), date(ey, em, calendar.monthrange(ey, em)[1])


def template() -> str:
    return (Path(__file__).resolve().parent / "prompt.md").read_text()


def prompt_for(manifest: dict, condition: str, extra: str = "") -> str:
    fye = manifest["fiscal_year_end"]
    q = pit.PERIOD_TYPES.index(manifest["period_type"]) + 1
    code4 = manifest["code"][:4] if manifest["code"].endswith("0") else manifest["code"]
    profile = f"証券コード {code4}、{'連結' if manifest['consolidated'] else '非連結'}、{int(fye[5:])} 月決算"
    as_of = datetime.fromisoformat(manifest["as_of"])
    today = f"{_jp_date(as_of.date(), weekday=True)} {as_of:%H:%M}"
    y, m = map(int, fye.split("-"))
    fy = f"{y} 年 {m} 月期"
    kind = "決算短信" if q == 4 else f"第 {q} 四半期の決算短信"
    start, end = _quarter(fye, q)
    return Template(template()).substitute(
        sources=Template(CONDITIONS[condition].sources).substitute(today=today) + extra,
        today=today,
        lead=f"{manifest['name']}（{profile}）の {fy} の{kind}について、締切（{today}）までに公表された情報だけで予想します。",
        fy=fy,
        q=q,
        q_start=_jp_date(start),
        q_end=_jp_date(end),
        target_label=f"{y}年{m}月期 {q}Q単独（{start.year}/{start.month}/{start.day}〜{end.month}/{end.day}）",
    )


def mcp_config(remote: str, run_id: str) -> dict:
    argv = remote_argv(remote, "mcp", run_id)
    return {"mcpServers": {MCP_SERVER: {"command": argv[0], "args": argv[1:]}}}


def claude_argv(prompt: str, condition: Condition, mcp: Path, model: str | None, session: str,
                *, resume: bool = False) -> list[str]:
    allowed = [f"{t}*" if t == PIT_PREFIX else t for t in condition.allowed_tools]
    cmd = [
        "claude", "-p", prompt,
        "--tools", ",".join(WEB_TOOLS) if condition.web else "",
        "--allowedTools", ",".join(allowed),
        *(["--mcp-config", str(mcp)] if condition.pit else []),
        "--strict-mcp-config",
        "--setting-sources", "",
        "--resume" if resume else "--session-id", session,
        "--output-format", "stream-json",
        "--verbose",
    ]
    return cmd + (["--model", model] if model else [])


def drop_session(work: Path, projects: Path | None = None) -> None:
    shutil.rmtree((projects or Path.home() / ".claude" / "projects") / re.sub(r"[^A-Za-z0-9]", "-", str(work)),
                  ignore_errors=True)


def agy_binary() -> str:
    found = shutil.which("agy")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "agy"
    return str(local) if local.is_file() else "agy"


def agy_disabled_servers(global_mcp: Path | None = None) -> list[str]:
    cfg = global_mcp or (Path.home() / ".gemini" / "config" / "mcp_config.json")
    names = {"kabukpi", "linear"}
    if cfg.is_file():
        try:
            names |= set((json.loads(cfg.read_text(encoding="utf-8")).get("mcpServers") or {}).keys())
        except (OSError, json.JSONDecodeError):
            pass
    names.discard(MCP_SERVER)
    return sorted(names)


def setup_agy_workspace(work: Path, remote_host: str, run_id: str, global_mcp: Path | None = None) -> tuple[str, Path]:
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)  # nosec B603
    agents_dir = work / ".agents" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    disabled = agy_disabled_servers(global_mcp)
    servers: dict[str, dict] = {name: {"disabled": True} for name in disabled}
    servers[MCP_SERVER] = {
        **mcp_config(remote_host, run_id)["mcpServers"][MCP_SERVER],
        "tools": {name: {"eager": True} for name in PIT_POLICIES},
    }
    (work / ".agents" / "mcp_config.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    (agents_dir / f"{AGY_AGENT}.md").write_text(
        f"---\nname: {AGY_AGENT}\ndescription: Isolated pit forecast runner\ntools: []\ncommandExecutionPolicy: off\n---\n"
        "提供された pit のツールだけを使って予想してください。\n",
        encoding="utf-8",
    )
    denials = work / "denials.jsonl"
    gate = work / ".agents" / "gate.py"
    gate.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        "payload = json.load(sys.stdin)\n"
        "call = payload.get('toolCall') or {}\n"
        "name = str(call.get('name') or '')\n"
        f"if name.startswith('mcp_{MCP_SERVER}_'):\n"
        "    print(json.dumps({'decision': 'allow'}))\n"
        "else:\n"
        f"    with pathlib.Path({str(denials)!r}).open('a', encoding='utf-8') as f:\n"
        "        f.write(json.dumps({'tool': name, 'args': call.get('args')}, ensure_ascii=False) + '\\n')\n"
        "    print(json.dumps({'decision': 'deny', 'reason': 'pit MCP only'}))\n",
        encoding="utf-8",
    )
    gate.chmod(0o755)
    (work / ".agents" / "hooks.json").write_text(
        json.dumps({"pit-gate": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": str(gate)}]}]}}),
        encoding="utf-8",
    )
    settings = json.dumps({
        "trustedWorkspaces": [str(work)],
        "allowNonWorkspaceAccess": False,
        "permissions": {
            "allow": [f"mcp({MCP_SERVER}/*)"],
            "deny": [
                "command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)",
                *(f"mcp({name}/*)" for name in disabled),
            ],
        },
    })
    return settings, denials


def agy_argv(prompt: str, settings: str, model: str | None) -> list[str]:
    cmd = [
        agy_binary(), "-p", prompt,
        "--agent", AGY_AGENT,
        "--disable-slash-commands",
        "--settings", settings,
        "--output-format", "stream-json",
    ]
    return cmd + (["--model", model] if model else [])


def agy_stream_to_claude_jsonl(raw: bytes, requested_model: str | None = None, denials: list | None = None) -> bytes:
    init_model: str | None = None
    tools_by_step: dict[int, dict] = {}
    text_deltas: list[str] = []
    agent_turns = 0
    result_event: dict | None = None
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line.strip().startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = obj.get("event")
        if kind == "init":
            init_model = (obj.get("init") or {}).get("model") or init_model
        elif kind == "step_update":
            step = obj.get("step_update") or {}
            stype = step.get("step_type")
            if stype == "tool" and isinstance(step.get("step_index"), int):
                tools_by_step[step["step_index"]] = step
            elif stype == "agent_response":
                if step.get("text_delta"):
                    text_deltas.append(str(step["text_delta"]))
                if step.get("state") == "DONE":
                    agent_turns += 1
        elif kind == "result":
            result_event = obj.get("result") or {}
    model_name = init_model or requested_model or "gemini"
    events: list[dict] = [{"type": "system", "subtype": "init", "model": model_name, "tools": list(PIT_POLICIES)}]
    prefix = f"mcp_{MCP_SERVER}_"
    for idx in sorted(tools_by_step):
        step = tools_by_step[idx]
        info = step.get("tool_info") or {}
        raw_name = str(step.get("tool_name") or info.get("name") or "")
        params = info.get("parameters") if isinstance(info.get("parameters"), dict) else {}
        norm = f"mcp__{MCP_SERVER}__{raw_name.removeprefix(prefix)}" if raw_name.startswith(prefix) else raw_name
        events.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": norm, "input": params}]}})
        events.append({
            "type": "user",
            "message": {"content": [{"type": "tool_result", "content": info.get("output") or info.get("error") or "",
                                     "is_error": bool(info.get("error"))}]},
        })
    response_text = (result_event or {}).get("response") or "".join(text_deltas)
    if response_text:
        events.append({"type": "assistant", "message": {"content": [{"type": "text", "text": response_text}]}})
    if result_event is not None:
        u = result_event.get("usage") or {}
        cache_read = u.get("cache_read_tokens") or 0
        raw_in = u.get("input_tokens") or 0
        is_err = result_event.get("status") != "SUCCESS"
        events.append({
            "type": "result",
            "is_error": is_err,
            "result": response_text or str(result_event.get("error") or ""),
            "modelUsage": {model_name: {}},
            "usage": {
                "input_tokens": max(0, raw_in - cache_read),
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": cache_read,
                "output_tokens": u.get("output_tokens") or 0,
                "reasoning_tokens": u.get("thinking_tokens"),
            },
            "num_turns": max(agent_turns, result_event.get("num_turns") or 0) or None,
            "duration_ms": round((result_event.get("duration_seconds") or 0) * 1000),
            "total_cost_usd": None,
            "permission_denials": list(denials or []),
        })
    return "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events).encode("utf-8")


def remote(host: str, *words: str, stdin: bytes | None = None) -> str:
    proc = subprocess.run(remote_argv(host, *words), input=stdin, capture_output=True, check=False)  # nosec B603
    if proc.returncode:
        raise SystemExit(f"ssh {host} {' '.join(words)}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout.decode()


def now_jst() -> datetime:
    return datetime.now(pit.point_in_time.JST).replace(tzinfo=None, second=0, microsecond=0)


def web_refusal(target: pit.Target, now: datetime) -> str | None:
    if target.as_of < now - WEB_PAST or target.as_of > now + WEB_FUTURE:
        return (f"Web 検索の条件は締切を今にしたときだけ回せる（締切 {target.as_of:%Y-%m-%d %H:%M}、今 {now:%Y-%m-%d %H:%M} JST）。"
                "過去の締切だと Web に締切より後の情報が残っている。--as-of now で回す")
    return None


def start(args: argparse.Namespace) -> None:
    condition = CONDITIONS[args.condition]
    target = target_of(args)
    if condition.web and (refusal := web_refusal(target, now_jst())):
        raise SystemExit(refusal)
    manifest = pit.build(target, Path(args.db), args.root)
    if condition.web and manifest["announced_at"]:
        raise SystemExit(f"Web 検索の条件はまだ発表されていない決算だけで回せる（{manifest['id']} は {manifest['announced_at']} に発表済み）。"
                         "Web 検索で実績が見えてしまう")
    con = forecast_db.open_db(args.forecast_db)
    target_id = forecast_db.put_target(con, manifest, forecast_db.pack_sha256(manifest))
    extra = price_block(Path(args.db), target.code, target.as_of) if args.condition == "mcp_price" else ""
    prompt = prompt_for(manifest, args.condition, extra)
    run_id = forecast_db.start_run(con, target_id, condition=args.condition, vendor=args.vendor, model=args.model,
                                   prompt=prompt, template=template())
    con.close()
    print(json.dumps({"run_id": run_id, "prompt": prompt}, ensure_ascii=False))


def finish(args: argparse.Namespace, log_bytes: bytes) -> None:
    con = forecast_db.open_db(args.forecast_db)
    t = forecast_db.run_target(con, args.run_id)
    target = pit.Target(t["code"], t["period_type"], date.fromisoformat(t["period_end"]), pit.parse_as_of(t["as_of"]))
    runs = args.root / target.id / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    log = runs / f"{args.run_id}.jsonl"
    log.write_bytes(log_bytes)
    allowed = CONDITIONS[t["condition"]].allowed_tools
    forecast_db.finish_run(con, args.run_id, log if log_bytes else None, error=args.error, allowed_tools=allowed)
    pit.build(target, Path(args.db), args.root)
    forecast_db.score(con, t["target_id"], json.loads((args.root / target.id / "answer" / "actual.json").read_text()))
    row = con.execute("SELECT status, error, cost_usd, num_turns FROM forecast_runs WHERE run_id = ?", (args.run_id,)).fetchone()
    con.close()
    print(f"{target.id} {args.run_id}: {row['status']} cost=${row['cost_usd']} turns={row['num_turns']}"
          + (f" error={row['error']}" if row["error"] else ""))


def _read_denials(path: Path) -> list:
    if not path.is_file():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def forecast(host: str, target: pit.Target, args: argparse.Namespace, condition: str) -> str:
    vendor = getattr(args, "vendor", VENDOR)
    if getattr(args, "as_of", None) == "now":
        target = replace(target, as_of=now_jst())
    started = json.loads(remote(host, "start", target.code, target.period_type, target.period_end.isoformat(),
                                target.as_of.isoformat(timespec="minutes"), vendor, condition,
                                *([args.model] if args.model else [])))
    run_id = started["run_id"]
    finished = False
    log_bytes = b""
    error: str | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="pit-") as work_str:
            work = Path(work_str)
            raw_log = work / "raw.jsonl"
            denials_path = work / "denials.jsonl"
            session = str(uuid.uuid4())
            try:
                if vendor == "gemini":
                    settings, denials_path = setup_agy_workspace(work, host, run_id)
                    argv = agy_argv(started["prompt"], settings, args.model)
                else:
                    mcp = work / "mcp.json"
                    mcp.write_text(json.dumps(mcp_config(host, run_id)), encoding="utf-8")
                    argv = claude_argv(started["prompt"], CONDITIONS[condition], mcp, args.model, session)
                deadline = time.monotonic() + args.timeout
                with raw_log.open("wb") as f:
                    subprocess.run(argv, cwd=work, stdout=f, stderr=subprocess.STDOUT,  # nosec B603
                                   timeout=args.timeout, check=False)
                if vendor != "gemini" and (problem := forecast_db.json_problem(raw_log)):
                    retry = claude_argv(JSON_RETRY.format(problem=problem), CONDITIONS[condition], mcp, args.model,
                                        session, resume=True)
                    with raw_log.open("ab") as f:
                        subprocess.run(retry, cwd=work, stdout=f, stderr=subprocess.STDOUT,  # nosec B603
                                       timeout=max(deadline - time.monotonic(), 1), check=False)
            except subprocess.TimeoutExpired:
                error = "timeout"
            finally:
                drop_session(work)
            raw_bytes = raw_log.read_bytes() if raw_log.is_file() else b""
            log_bytes = (agy_stream_to_claude_jsonl(raw_bytes, args.model, _read_denials(denials_path))
                         if vendor == "gemini" and raw_bytes else raw_bytes)
            print(remote(host, "finish", run_id, *([error] if error else []), stdin=log_bytes).strip())
            finished = True
    except KeyboardInterrupt:
        error = error or "interrupted"
        raise
    except BaseException:
        error = error or "runner_error"
        raise
    finally:
        if not finished:
            remote(host, "finish", run_id, error or "interrupted", stdin=log_bytes)
    return run_id


def score(root: Path, ledger: Path) -> int:
    con = forecast_db.open_db(ledger)
    n = 0
    for manifest_path in sorted(root.glob("*/manifest.json")):
        actual_path = manifest_path.parent / "answer" / "actual.json"
        if actual_path.is_file():
            n += forecast_db.score(con, forecast_db.target_id(json.loads(manifest_path.read_text())),
                                   json.loads(actual_path.read_text()))
    con.close()
    return n


def target_of(args: argparse.Namespace) -> pit.Target:
    return pit.Target(args.code if len(args.code) == 5 else f"{args.code}0", args.period_type, args.period_end,
                      now_jst() if args.as_of == "now" else pit.parse_as_of(args.as_of))


def main() -> None:
    ap = argparse.ArgumentParser(description="締切時刻までの開示だけを返す MCP で予想させ、本番 VPS の forecasts.db に貯めて採点する")
    ap.add_argument("--db", default="stock.db", help="stock.db（VPS 側。読み取り専用で開く）")
    ap.add_argument("--share", default="data", help="共有データ（VPS 側）")
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="manifest・正解・実行ログの置き場（VPS 側）")
    ap.add_argument("--forecast-db", type=Path, default=forecast_db.DEFAULT_PATH, help="台帳（VPS 側）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="[VPS] cutoff_after より後に最初の短信が出た決算の一覧")
    one = sub.add_parser("build", help="[VPS] 1 つの決算の正解と manifest を作る（発表後に流し直すと正解が入る）")
    st = sub.add_parser("start", help="[VPS] 対象を作り、running の実行を台帳に入れて run_id とプロンプトを返す")
    fin = sub.add_parser("finish", help="[VPS] 標準入力の実行ログで実行を終え、正解を作り直して採点する")
    run = sub.add_parser("run", help="[手元] VPS で start → 手元の予想プロセス（claude / agy） → VPS で finish")
    batch = sub.add_parser("batch", help="[手元] VPS の一覧の決算を run する")
    for p in (one, st, run):
        p.add_argument("--code", required=True)
        p.add_argument("--period-type", required=True, choices=pit.PERIOD_TYPES)
        p.add_argument("--period-end", required=True, type=date.fromisoformat)
        p.add_argument("--as-of", required=True, help="締切（JST。例 2026-08-13T15:29）。run は now も受ける（実行ごとに今の分）")
    for p in (ls, batch):
        p.add_argument("--cutoff-after", required=True, help="これより後に発表された決算（JST）")
        p.add_argument("--until", default=None)
        p.add_argument("--codes", default=None, help="カンマ区切り")
    batch.add_argument("--limit", type=int, default=None)
    st.add_argument("--vendor", required=True)
    st.add_argument("--condition", default=DEFAULT_CONDITION, choices=tuple(CONDITIONS))
    st.add_argument("--model", default=None)
    fin.add_argument("--run-id", required=True)
    fin.add_argument("--error", default=None, help="手元で打ち切ったときの理由")
    for p in (run, batch):
        p.add_argument("--remote", default=DEFAULT_REMOTE, help="pit 用の鍵の ssh の Host")
        p.add_argument("--vendor", default=VENDOR, choices=VENDORS, help="予想を実行するベンダー（claude / gemini）")
        p.add_argument("--model", default=None)
        p.add_argument("--timeout", type=int, default=1800)
        p.add_argument("--condition", action="append", choices=tuple(CONDITIONS),
                       help=f"条件の名前（forecast_runs.condition）。繰り返せる。既定 {DEFAULT_CONDITION}")
        p.add_argument("--repeat", type=int, default=1, help="条件ごとに何回回すか")
    sub.add_parser("score", help="[VPS] --root の下で正解のある決算の実行を採点する（何度流しても同じ）")
    sub.add_parser("report", help="[VPS] 決算ごとの誤差の中央値、基準線・版どうしの対の比較、費用、よく読まれた材料")
    args = ap.parse_args()

    if args.cmd in ("run", "batch"):
        conditions = args.condition or [DEFAULT_CONDITION]
        if args.vendor == "gemini" and any(CONDITIONS[c].web for c in conditions):
            raise SystemExit("Gemini（agy）は Web 検索の条件に対応していない。pit 以外のツールを止める作りなので --vendor claude で回す")
        if args.cmd == "run":
            targets = [target_of(args)]
        else:
            extra = (*([args.codes] if args.codes else []), *([args.until] if args.until else []))
            lines = remote(args.remote, "list", args.cutoff_after, *extra).splitlines()
            targets = [pit.Target(f[1], f[2], date.fromisoformat(f[3]), pit.parse_as_of(f[4]))
                       for f in (line.split("\t") for line in lines if line.strip())][: args.limit]
        for target in targets:
            for condition in conditions:
                for _ in range(args.repeat):
                    forecast(args.remote, target, args, condition)
        return
    if args.cmd == "start":
        start(args)
        return
    if args.cmd == "finish":
        finish(args, sys.stdin.buffer.read())
        return
    if args.cmd == "build":
        print(json.dumps(pit.build(target_of(args), Path(args.db), args.root), ensure_ascii=False, indent=1))
        return
    if args.cmd == "score":
        print(f"採点した実行: {score(args.root, args.forecast_db)}")
        return
    if args.cmd == "report":
        con = forecast_db.open_db(args.forecast_db)
        print(forecast_db.report(con))
        con.close()
        return
    with pit.connect(Path(args.db)) as con:
        targets = pit.find_targets(
            con, pit.parse_as_of(args.cutoff_after), until=pit.parse_as_of(args.until) if args.until else None,
            codes=args.codes.split(",") if args.codes else None,
        )
    for t in targets:
        print(f"{t.id}\t{t.code}\t{t.period_type}\t{t.period_end}\t{t.as_of:%Y-%m-%dT%H:%M}")


if __name__ == "__main__":
    main()
