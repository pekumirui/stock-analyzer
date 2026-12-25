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
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
TEMPLATES = SKILL / "templates"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mcp_client import (
    DEFAULT_BASE_URL,
    McpClient,
    McpError,
    read_token_file,
    refresh_token_file,
    write_token_file,
)

DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
TOKEN_LINE = re.compile(r"PAPER_TOKEN=([^\s]+)")
COMMITTED = ("AGENTS.md", "rules.md", ".mcp.json", "mcp_client.py", ".gitignore", ".claude/settings.json")
JST = timedelta(hours=9)


def template(name: str) -> str:
    return (TEMPLATES / f"{name}.tmpl").read_text(encoding="utf-8")


IGNORED = tuple(line for line in template("gitignore").splitlines() if line.strip())


@dataclass(frozen=True)
class Plan:
    owner: str
    name: str
    visibility: str
    repo_dir: Path
    token_file: Path
    instructions: Path | None
    base_url: str
    login: bool
    relogin: bool
    start_login: bool
    slippage_bps: float
    participation_rate: float
    poll_interval: float | None
    poll_timeout: float

    @property
    def repo(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def device_state_file(self) -> Path:
        return self.token_file.with_suffix(".device.json")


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


def _post_form(url: str, data: dict[str, str], timeout: float = 30.0) -> tuple[int, dict[str, Any]]:
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "paper-trade-setup/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"error": f"http_{exc.code}", "error_description": raw}
        return exc.code, body
    except urllib.error.URLError as exc:
        raise SystemExit(f"認証サーバーに接続できない: {url} ({exc.reason})") from None


def _write_secret_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    path.chmod(0o600)


def save_tokens(path: Path, body: dict[str, Any]) -> None:
    write_token_file(path, body)
    say(f"トークンを保存した（600）: {path}")


def read_token(path: Path) -> str:
    if not path.is_file():
        raise SystemExit(f"トークンのファイルが無い: {path}。OAuth デバイス認証で取得するか、ここに置く")
    if path.stat().st_mode & 0o077:
        path.chmod(0o600)
        say(f"トークンのファイルを 600 にした: {path}")
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = TOKEN_LINE.fullmatch(line)
        if m:
            return m.group(1)
    raise SystemExit(f"{path} に PAPER_TOKEN=<トークン> が見当たらない")


def start_device_login(plan: Plan) -> dict[str, Any]:
    url = plan.base_url.rstrip("/") + "/oauth/device/code"
    status, body = _post_form(url, {"client_id": "paper-trade-agent"})
    if status != 200 or "device_code" not in body or "user_code" not in body:
        raise SystemExit(f"デバイス認証の開始に失敗した: {body}")
    state = {
        "device_code": body["device_code"],
        "user_code": body["user_code"],
        "verification_uri": body.get("verification_uri") or f"{plan.base_url.rstrip('/')}/oauth/device",
        "verification_uri_complete": body.get("verification_uri_complete") or body.get("verification_uri"),
        "expires_at": time.time() + float(body.get("expires_in") or 600),
        "interval": float(body.get("interval") or 5),
    }
    _write_secret_file(plan.device_state_file, json.dumps(state, ensure_ascii=False) + "\n")
    say("ブラウザで以下の URL を開いて認証（新規口座開設または既存口座の許可）を行ってください:")
    say(f"  URL: {state['verification_uri_complete']}")
    say(f"  確認コード: {state['user_code']}")
    return state


def _load_pending_device_state(plan: Plan) -> dict[str, Any] | None:
    if not plan.device_state_file.is_file():
        return None
    try:
        state = json.loads(plan.device_state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or not state.get("device_code"):
        return None
    if float(state.get("expires_at") or 0) <= time.time():
        plan.device_state_file.unlink(missing_ok=True)
        return None
    return state


def poll_device_login(plan: Plan, state: dict[str, Any]) -> str:
    token_url = plan.base_url.rstrip("/") + "/oauth/token"
    interval = plan.poll_interval if plan.poll_interval is not None else float(state.get("interval") or 5)
    deadline = min(float(state.get("expires_at") or (time.time() + 600)), time.time() + plan.poll_timeout)
    while True:
        status, body = _post_form(token_url, {
            "grant_type": DEVICE_GRANT_TYPE,
            "device_code": str(state["device_code"]),
        })
        if status == 200 and body.get("access_token"):
            plan.device_state_file.unlink(missing_ok=True)
            save_tokens(plan.token_file, body)
            return str(body["access_token"])
        err = body.get("error")
        if err == "authorization_pending":
            if time.time() >= deadline:
                raise SystemExit("認証待ちがタイムアウトした。ブラウザで承認してからもう一度実行する")
            time.sleep(interval)
            continue
        if err == "slow_down":
            interval += 5
            if time.time() >= deadline:
                raise SystemExit("認証待ちがタイムアウトした。ブラウザで承認してからもう一度実行する")
            time.sleep(interval)
            continue
        plan.device_state_file.unlink(missing_ok=True)
        raise SystemExit(f"デバイス認証に失敗した: {err or body}")


def write_new(path: Path, text: str, mode: int | None = None) -> None:
    if path.exists():
        same = path.read_text(encoding="utf-8") == text
        say(f"そのまま: {path}" + ("" if same else "（既にあり中身が違う。上書きしない）"))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    say(f"作った: {path}")


def ensure_lines(path: Path, lines: tuple[str, ...]) -> None:
    have = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    missing = [line for line in lines if line not in have]
    if missing:
        path.write_text("".join(f"{line}\n" for line in [*have, *missing]), encoding="utf-8")
        say(f"足した: {path.name} に {', '.join(missing)}")


def check_mcp(base_url: str, token: str) -> Check:
    base = base_url.rstrip("/")
    try:
        analyst_tools = McpClient(f"{base}/analyst/mcp", token).list_tools()
    except McpError as exc:
        raise SystemExit(f"MCP につながらない: kabukpi-analyst ({exc})。トークンが正しいか、口座が止まっていないか確かめる") from None
    try:
        paper = McpClient(f"{base}/paper/mcp", token)
        paper_tools = paper.list_tools()
        text, is_error = paper.call_tool("get_account_summary", {})
    except McpError as exc:
        raise SystemExit(f"MCP につながらない: kabukpi-paper ({exc})。トークンが正しいか、口座が止まっていないか確かめる") from None
    if is_error:
        raise SystemExit(f"get_account_summary がエラーを返した: {text}")
    try:
        summary = json.loads(text)
    except ValueError:
        raise SystemExit("get_account_summary の結果が JSON ではない") from None
    if not isinstance(summary.get("cash"), int):
        raise SystemExit("get_account_summary の結果に現金が無い")
    check = Check(len(analyst_tools), len(paper_tools), summary)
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


def render_mcp_json(base_url: str) -> str:
    base = base_url.rstrip("/")
    data = json.loads(template("mcp.json"))
    data["mcpServers"]["kabukpi-analyst"]["url"] = f"{base}/analyst/mcp"
    data["mcpServers"]["kabukpi-paper"]["url"] = f"{base}/paper/mcp"
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def render_rules(tmpl: str, plan: Plan, summary: dict[str, Any]) -> str:
    return tmpl.format_map({
        "initial_cash": yen(summary["initial_cash"]),
        "opened_date": summary["opened_date"],
        "benchmark_date": summary["benchmark"]["date"],
        "participation": percent(plan.participation_rate),
        "slippage": percent(plan.slippage_bps / 10_000),
        "repo_dir": plan.repo_dir,
        "repo": plan.repo,
        "token_file": plan.token_file,
        "clock": clock_line(datetime.now().astimezone().utcoffset()),
    })


def own_instruction(plan: Plan, name: str) -> str | None:
    own = plan.instructions / name if plan.instructions else None
    return own.read_text(encoding="utf-8") if own and own.is_file() else None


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


def setup(plan: Plan) -> Check | None:
    if plan.start_login:
        start_device_login(plan)
        return None
    if plan.relogin or (not plan.token_file.is_file() and plan.login):
        pending = None if plan.relogin else _load_pending_device_state(plan)
        state = pending or start_device_login(plan)
        token = poll_device_login(plan, state)
    else:
        read_token(plan.token_file)
        try:
            if refresh_token_file(plan.token_file, plan.base_url):
                say("トークンの期限が近いので更新した")
        except McpError as exc:
            raise SystemExit(f"{exc}。--relogin で認証をやり直す") from None
        token = read_token_file(plan.token_file)
    ensure_repo(plan)
    write_new(plan.repo_dir / ".mcp.json", render_mcp_json(plan.base_url))
    write_new(plan.repo_dir / ".claude" / "settings.json", template("settings.json"))
    ensure_lines(plan.repo_dir / ".gitignore", IGNORED)
    check = check_mcp(plan.base_url, token)
    write_new(plan.repo_dir / "AGENTS.md", own_instruction(plan, "AGENTS.md") or template("AGENTS.md"))
    rules = own_instruction(plan, "rules.md") or render_rules(template("rules.md"), plan, check.summary)
    write_new(plan.repo_dir / "rules.md", rules)
    client_src = (SCRIPTS / "mcp_client.py").read_text(encoding="utf-8")
    write_new(plan.repo_dir / "mcp_client.py", client_src, mode=stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)
    commit_and_push(plan)
    return check


def require_tools() -> str:
    missing = [name for name in ("gh", "git") if shutil.which(name) is None]
    if missing:
        raise SystemExit(
            f"{'・'.join(missing)} が無い。ユーザーに入れてもらってから流し直す"
            "（gh: https://cli.github.com 、git: https://git-scm.com/downloads ）"
        )
    login = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, check=False)
    if login.returncode != 0:
        raise SystemExit("gh で GitHub にログインしていない。ユーザーに gh auth login を流してもらってから流し直す")
    if not succeeds(["git", "var", "GIT_AUTHOR_IDENT"]):
        raise SystemExit("git の user.name と user.email が無い。git config --global で設定してから流し直す")
    return login.stdout.strip()


def parse_plan(argv: list[str]) -> Plan:
    ap = argparse.ArgumentParser(description="ペーパートレードのエージェント環境を用意する（AI ベンダー非依存・冪等）")
    ap.add_argument("--repo", default="paper-trade-fund", help="リポジトリ名。持ち主は gh でログインしているアカウント")
    ap.add_argument("--visibility", choices=("private", "public"), default="private")
    ap.add_argument("--dir", type=Path, default=None, help="リポジトリを置くフォルダ。省略すると ~/<名前>")
    ap.add_argument("--token-file", type=Path, default=None, help="省略すると ~/.config/paper-trade/<名前>.env")
    ap.add_argument("--instructions", type=Path, default=None, help="AGENTS.md・rules.md を差し替えるときのフォルダ")
    ap.add_argument("--base-url", default=os.environ.get("KABUKPI_BASE_URL", DEFAULT_BASE_URL), help="kabukpi.com のベース URL")
    ap.add_argument("--login", action=argparse.BooleanOptionalAction, default=True, help="トークン未設定時に OAuth デバイス認証を行う")
    ap.add_argument("--relogin", action="store_true", help="既存トークンがあっても OAuth デバイス認証をやり直す")
    ap.add_argument("--start-login", action="store_true", help="デバイス認証の URL と確認コードだけ発行して終了する（非対話環境向け）")
    ap.add_argument("--poll-interval", type=float, default=None, help="ポーリング間隔（秒）。省略時はサーバー指定")
    ap.add_argument("--poll-timeout", type=float, default=600.0, help="承認待ちのタイムアウト（秒）")
    ap.add_argument("--slippage-bps", type=float, default=5.0, help="口座のスリッページ（bps）")
    ap.add_argument("--participation-rate", type=float, default=0.10, help="口座の出来高参加率")
    args = ap.parse_args(argv)
    name = args.repo
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise SystemExit(f"--repo はリポジトリ名だけ（英数字・.・_・-）: {name}")
    owner = require_tools()
    home = Path.home()
    return Plan(
        owner=owner, name=name, visibility=args.visibility,
        repo_dir=(args.dir or home / name).expanduser().resolve(),
        token_file=(args.token_file or home / ".config" / "paper-trade" / f"{name}.env").expanduser().resolve(),
        instructions=args.instructions.expanduser().resolve() if args.instructions else None,
        base_url=args.base_url.rstrip("/"),
        login=args.login, relogin=args.relogin, start_login=args.start_login,
        slippage_bps=args.slippage_bps, participation_rate=args.participation_rate,
        poll_interval=args.poll_interval, poll_timeout=args.poll_timeout,
    )


def main(argv: list[str] | None = None) -> int:
    setup(parse_plan(sys.argv[1:] if argv is None else argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
