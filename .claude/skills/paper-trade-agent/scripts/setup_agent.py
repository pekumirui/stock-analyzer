#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

SKILL = Path(__file__).resolve().parents[1]
TEMPLATES = SKILL / "templates"
SERVERS = {
    "kabukpi-analyst": "https://kabukpi.com/analyst/mcp",
    "kabukpi-paper": "https://kabukpi.com/paper/mcp",
}
SUMMARY_TOOL = "mcp__kabukpi-paper__get_account_summary"
FIRST_PROMPT = "AGENTS.md を読んで始めて"
CHECK_PROMPT = f"{SUMMARY_TOOL} を 1 回だけ呼び、OK とだけ返す。ほかのツールは呼ばない。"
TOKEN_LINE = re.compile(r"PAPER_TOKEN=pt_[A-Za-z0-9_-]+")
IGNORED = ("*.env", ".claude/settings.local.json")
COMMITTED = ("AGENTS.md", "CLAUDE.md", "rules.md", ".mcp.json", ".gitignore", "run.sh")
JST = timedelta(hours=9)


@dataclass(frozen=True)
class Plan:
    owner: str
    name: str
    visibility: str
    repo_dir: Path
    token_file: Path
    log_file: Path
    instructions: Path | None
    bypass: bool
    model: str | None
    start: bool
    slippage_bps: float
    participation_rate: float

    @property
    def repo(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class Check:
    analyst_tools: int
    paper_tools: int
    summary: dict[str, Any]


def say(line: str) -> None:
    print(line, flush=True)


def run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"失敗: {shlex.join(cmd)}\n{done.stderr.strip()}")
    return done.stdout


def succeeds(cmd: list[str], cwd: Path | None = None) -> bool:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, check=False).returncode == 0


def read_token(path: Path) -> str:
    if not path.is_file():
        raise SystemExit(f"トークンのファイルが無い: {path}。運営者から受け取ったファイルをここに置く")
    if path.stat().st_mode & 0o077:
        path.chmod(0o600)
        say(f"トークンのファイルを 600 にした: {path}")
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) != 1 or not TOKEN_LINE.fullmatch(lines[0]):
        raise SystemExit(f"{path} は PAPER_TOKEN=pt_… の 1 行にする")
    return lines[0].split("=", 1)[1]


def mcp_json() -> str:
    servers = {
        name: {"type": "http", "url": url, "headers": {"Authorization": "Bearer ${PAPER_TOKEN}"}}
        for name, url in SERVERS.items()
    }
    return json.dumps({"mcpServers": servers}, indent=2) + "\n"


def write_new(path: Path, text: str, mode: int | None = None) -> None:
    if path.exists():
        same = path.read_text(encoding="utf-8") == text
        say(f"そのまま: {path.name}" + ("" if same else "（既にあり中身が違う。上書きしない）"))
        return
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    say(f"作った: {path.name}")


def ensure_lines(path: Path, lines: tuple[str, ...]) -> None:
    have = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    missing = [line for line in lines if line not in have]
    if missing:
        path.write_text("".join(f"{line}\n" for line in [*have, *missing]), encoding="utf-8")
        say(f"足した: {path.name} に {', '.join(missing)}")


def approve_servers(repo_dir: Path) -> None:
    path = repo_dir / ".claude" / "settings.local.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    enabled = data.get("enabledMcpjsonServers", [])
    missing = [name for name in SERVERS if name not in enabled]
    if missing:
        data["enabledMcpjsonServers"] = [*enabled, *missing]
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        say(f"MCP を承認した: {', '.join(missing)}（.claude/settings.local.json）")


def parse_check(stream: str) -> Check:
    events = [json.loads(line) for line in stream.splitlines() if line.startswith("{")]
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), None)
    if init is None:
        raise SystemExit("claude -p の出力に init が無い")
    status = {s["name"]: s.get("status") for s in init.get("mcp_servers", [])}
    down = [f"{name}={status.get(name)}" for name in SERVERS if status.get(name) != "connected"]
    if down:
        raise SystemExit(f"MCP につながらない: {', '.join(down)}。トークンが正しいか、口座が止まっていないかを運営者に確かめる")
    tools = init.get("tools", [])
    counts = {name: sum(t.startswith(f"mcp__{name}__") for t in tools) for name in SERVERS}
    calls = {
        block["id"]
        for e in events if e.get("type") == "assistant"
        for block in e["message"].get("content", []) if block.get("type") == "tool_use" and block.get("name") == SUMMARY_TOOL
    }
    results = [
        block for e in events if e.get("type") == "user"
        for block in e["message"].get("content", []) if block.get("type") == "tool_result" and block.get("tool_use_id") in calls
    ]
    if not results or results[0].get("is_error"):
        raise SystemExit(f"{SUMMARY_TOOL} が結果を返さなかった")
    content = results[0]["content"]
    text = content if isinstance(content, str) else "".join(c.get("text", "") for c in content)
    summary = json.loads(text)
    if not isinstance(summary.get("cash"), int):
        raise SystemExit(f"{SUMMARY_TOOL} の結果に現金が無い")
    return Check(counts["kabukpi-analyst"], counts["kabukpi-paper"], summary)


def check_mcp(plan: Plan, claude: str, token: str) -> Check:
    cmd = [claude, "-p", CHECK_PROMPT, "--output-format", "stream-json", "--verbose", "--tools", "",
           "--allowedTools", SUMMARY_TOOL, "--no-session-persistence"]
    if plan.model:
        cmd += ["--model", plan.model]
    check = parse_check(run(cmd, cwd=plan.repo_dir, env={**os.environ, "PAPER_TOKEN": token}))
    say(f"MCP: 分析用 {check.analyst_tools} 個、注文用 {check.paper_tools} 個、現金 {check.summary['cash']:,} 円")
    return check


def yen(amount: int) -> str:
    return f"{amount // 10_000:,} 万円" if amount % 10_000 == 0 else f"{amount:,} 円"


def percent(rate: float) -> str:
    return f"{rate * 100:g}%"


def clock_line(offset: timedelta | None) -> str:
    if offset == JST:
        return "この環境の時計は日本時間"
    minutes = int((offset or timedelta()).total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    return f"この環境の時計は UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}。注文の時刻は日本時間（UTC+09:00）で考える"


def cron_line() -> str:
    crontab = shutil.which("crontab")
    if crontab is None:
        return "`crontab` は無い。定期の起動はこの環境のほかの仕組みで行う"
    done = subprocess.run([crontab, "-l"], capture_output=True, text=True, check=False)
    if done.returncode == 0 or "no crontab" in done.stderr:
        return f"`crontab` を使える。定期の起動は `{crontab}` で `run.sh` を登録する"
    return "`crontab` はあるが使えない。定期の起動はこの環境のほかの仕組みで行う"


def permission_line(bypass: bool) -> str:
    if bypass:
        return "`run.sh` は `--permission-mode bypassPermissions` で起動するので、権限の確認は出ない"
    return "`run.sh` は Claude Code の既定の権限で起動する。確認が要る操作は断られる"


def render_rules(template: str, plan: Plan, summary: dict[str, Any], claude: str) -> str:
    bench = summary["benchmark"]
    return template.format_map({
        "initial_cash": yen(summary["initial_cash"]),
        "opened_date": summary["opened_date"],
        "benchmark_date": bench["date"],
        "benchmark_close": bench["topix_close"],
        "participation": percent(plan.participation_rate),
        "slippage": percent(plan.slippage_bps / 10_000),
        "repo_dir": plan.repo_dir,
        "repo": plan.repo,
        "token_file": plan.token_file,
        "log_file": plan.log_file,
        "claude": claude,
        "permissions": permission_line(plan.bypass),
        "cron": cron_line(),
        "clock": clock_line(datetime.now().astimezone().utcoffset()),
    })


def run_script(plan: Plan, claude: str) -> str:
    flags = ["--permission-mode", "bypassPermissions"] if plan.bypass else []
    if plan.model:
        flags += ["--model", plan.model]
    q = shlex.quote
    log = q(str(plan.log_file))
    launch = " ".join(["exec", q(claude), "-p", '"$prompt"', *map(q, flags), ">>", log, "2>&1"])
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'cd "$(dirname "$0")"\n'
        f"set -a; . {q(str(plan.token_file))}; set +a\n"
        f"mkdir -p {q(str(plan.log_file.parent))}\n"
        f'prompt="${{1:-{FIRST_PROMPT}}}"\n'
        f"echo \"== $(date '+%Y-%m-%d %H:%M:%S %z') $prompt\" >> {log}\n"
        f"{launch}\n"
    )


def own_instruction(plan: Plan, name: str) -> str | None:
    own = plan.instructions / name if plan.instructions else None
    return own.read_text(encoding="utf-8") if own and own.is_file() else None


def template(name: str) -> str:
    return (TEMPLATES / f"{name}.tmpl").read_text(encoding="utf-8")


def ensure_repo(plan: Plan) -> None:
    if succeeds(["gh", "repo", "view", plan.repo, "--json", "name"]):
        have = run(["gh", "repo", "view", plan.repo, "--json", "visibility", "--jq", ".visibility"]).strip().lower()
        say(f"そのまま: GitHub の {plan.repo}" + ("" if have == plan.visibility else f"（公開範囲は {have} のまま。変えない）"))
    else:
        run(["gh", "repo", "create", plan.repo, f"--{plan.visibility}"])
        say(f"作った: GitHub の {plan.repo}（{plan.visibility}）")
    if not plan.repo_dir.exists():
        run(["gh", "repo", "clone", plan.repo, str(plan.repo_dir)])
        say(f"作った: {plan.repo_dir}")
    origin = run(["git", "remote", "get-url", "origin"], cwd=plan.repo_dir).strip()
    if not re.search(rf"[:/]{re.escape(plan.repo)}(\.git)?/?$", origin):
        raise SystemExit(f"{plan.repo_dir} の origin が {plan.repo} ではない: {origin}")
    if not succeeds(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=plan.repo_dir):
        run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=plan.repo_dir)


def commit_and_push(plan: Plan) -> None:
    run(["git", "add", "--", *COMMITTED], cwd=plan.repo_dir)
    if not succeeds(["git", "diff", "--cached", "--quiet"], cwd=plan.repo_dir):
        run(["git", "commit", "-q", "-m", "AGENTS.md・rules.md・MCP の設定"], cwd=plan.repo_dir)
        say("コミットした")
    run(["git", "push", "-q", "-u", "origin", "HEAD"], cwd=plan.repo_dir)
    say(f"push した: {plan.repo}")


def start_agent(plan: Plan) -> None:
    if plan.log_file.exists():
        say(f"起こさない: ログが既にある（{plan.log_file}）。もう一度起こすなら {plan.repo_dir}/run.sh")
        return
    process = subprocess.Popen([str(plan.repo_dir / "run.sh")], cwd=plan.repo_dir, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    say(f"起こした: pid {process.pid}、ログ {plan.log_file}")


def setup(plan: Plan) -> Check:
    claude = shutil.which("claude")
    if claude is None:
        raise SystemExit("claude が PATH に無い")
    token = read_token(plan.token_file)
    ensure_repo(plan)
    write_new(plan.repo_dir / ".mcp.json", mcp_json())
    ensure_lines(plan.repo_dir / ".gitignore", IGNORED)
    approve_servers(plan.repo_dir)
    check = check_mcp(plan, claude, token)
    write_new(plan.repo_dir / "AGENTS.md", own_instruction(plan, "AGENTS.md") or template("AGENTS.md"))
    write_new(plan.repo_dir / "CLAUDE.md", "@AGENTS.md\n")
    rules = own_instruction(plan, "rules.md") or render_rules(template("rules.md"), plan, check.summary, claude)
    write_new(plan.repo_dir / "rules.md", rules)
    write_new(plan.repo_dir / "run.sh", run_script(plan, claude), mode=stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)
    commit_and_push(plan)
    if plan.start:
        start_agent(plan)
    return check


def parse_plan(argv: list[str]) -> Plan:
    ap = argparse.ArgumentParser(description="ペーパートレードのエージェントを 1 つ用意する（何度流しても同じ状態になる）")
    ap.add_argument("--repo", required=True, help="リポジトリ名か 所有者/名前")
    ap.add_argument("--visibility", choices=("private", "public"), default="private")
    ap.add_argument("--dir", type=Path, default=None, help="リポジトリを置くフォルダ。省略すると ~/<名前>")
    ap.add_argument("--token-file", type=Path, default=None, help="省略すると ~/.config/paper-trade/<名前>.env")
    ap.add_argument("--log", type=Path, default=None, help="省略すると ~/.local/state/paper-trade/<名前>.log")
    ap.add_argument("--instructions", type=Path, default=None, help="AGENTS.md・rules.md を差し替えるときのフォルダ")
    ap.add_argument("--permissions", choices=("bypass", "default"), default="bypass")
    ap.add_argument("--model", default=None)
    ap.add_argument("--start", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--slippage-bps", type=float, default=5.0, help="運営者が口座を作ったときの値")
    ap.add_argument("--participation-rate", type=float, default=0.10, help="運営者が口座を作ったときの値")
    args = ap.parse_args(argv)
    owner, _, name = args.repo.rpartition("/")
    owner = owner or run(["gh", "api", "user", "--jq", ".login"]).strip()
    home = Path.home()
    return Plan(
        owner=owner, name=name, visibility=args.visibility,
        repo_dir=(args.dir or home / name).expanduser().resolve(),
        token_file=(args.token_file or home / ".config" / "paper-trade" / f"{name}.env").expanduser().resolve(),
        log_file=(args.log or home / ".local" / "state" / "paper-trade" / f"{name}.log").expanduser().resolve(),
        instructions=args.instructions.expanduser().resolve() if args.instructions else None,
        bypass=args.permissions == "bypass", model=args.model, start=args.start,
        slippage_bps=args.slippage_bps, participation_rate=args.participation_rate,
    )


def main(argv: list[str] | None = None) -> int:
    setup(parse_plan(sys.argv[1:] if argv is None else argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
