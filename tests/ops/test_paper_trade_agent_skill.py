from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import paper_mcp

from app.paper_trade import fill, margin, tax

SKILL = ROOT / ".agents" / "skills" / "paper-trade-agent"
SETUP = SKILL / "scripts" / "setup_agent.py"
TOKEN = "oauth_S3cret-token_value_1234567890"
REFRESH = "oauth_R3fresh-token_value_1234567890"
SUMMARY = {
    "account_id": "fund", "name": "Fund", "status": "active", "opened_date": "2026-12-17", "initial_cash": 10_000_000,
    "cash": 10_000_000, "reserved_cash": 0, "buying_power": 10_000_000, "market_value": 0, "nav": 10_000_000,
    "benchmark": {"date": "2026-12-16", "topix_close": 3748.34}, "last_settled": None,
}

FAKE_GH = """#!/usr/bin/env bash
set -eu
store="$FAKE_GH_STORE"
case "$1 $2" in
  "api user") echo tester ;;
  "repo view")
    [ -d "$store/$3.git" ] || exit 1
    if [ "${6:-}" = "--jq" ]; then cat "$store/$3.visibility"; fi ;;
  "repo create")
    mkdir -p "$store/$(dirname "$3")"
    git init -q --bare "$store/$3.git"
    echo "${4#--}" > "$store/$3.visibility"
    echo "$3" >> "$store/created" ;;
  "repo clone") git clone -q "$store/$3.git" "$4" 2>/dev/null ;;
  *) echo "unexpected gh $*" >&2; exit 2 ;;
esac
"""


def _exe(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


class FakeState:
    def __init__(self) -> None:
        self.expected_token = TOKEN
        self.device_code = "dev-code-123"
        self.user_code = "ABCD-EFGH"
        self.approved = False
        self.poll_count = 0
        self.refresh_token = REFRESH
        self.refreshes = 0


@pytest.fixture
def server():
    state = FakeState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8")
            base = f"http://127.0.0.1:{self.server.server_port}"

            if self.path == "/oauth/device/code":
                self._send_json(200, {
                    "device_code": state.device_code,
                    "user_code": state.user_code,
                    "verification_uri": f"{base}/oauth/device",
                    "verification_uri_complete": f"{base}/oauth/device?user_code={state.user_code}",
                    "expires_in": 600,
                    "interval": 0.01,
                })
                return

            if self.path == "/oauth/token":
                form = {k: v[0] for k, v in parse_qs(body).items()}
                if form.get("grant_type") == "refresh_token":
                    if form.get("refresh_token") != state.refresh_token:
                        self._send_json(400, {"error": "invalid_grant"})
                        return
                    state.refreshes += 1
                    state.expected_token = f"{TOKEN}-{state.refreshes}"
                    state.refresh_token = f"{REFRESH}-{state.refreshes}"
                    self._send_json(200, {
                        "access_token": state.expected_token, "refresh_token": state.refresh_token,
                        "token_type": "Bearer", "expires_in": 30 * 86400,
                    })
                    return
                if form.get("device_code") != state.device_code:
                    self._send_json(400, {"error": "expired_token"})
                    return
                state.poll_count += 1
                if not state.approved:
                    self._send_json(400, {"error": "authorization_pending"})
                    return
                self._send_json(200, {
                    "access_token": state.expected_token,
                    "refresh_token": REFRESH,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                })
                return

            if self.path in ("/analyst/mcp", "/paper/mcp"):
                if self.headers.get("Authorization") != f"Bearer {state.expected_token}":
                    self.send_response(401)
                    self.end_headers()
                    return
                rpc = json.loads(body)
                method = rpc.get("method")
                if "id" not in rpc:
                    self.send_response(202)
                    self.end_headers()
                    return
                if method == "initialize":
                    self._send_json(200, {"jsonrpc": "2.0", "id": rpc["id"], "result": {"protocolVersion": "2025-03-26"}})
                elif method == "tools/list":
                    if self.path == "/analyst/mcp":
                        tools = [{"name": f"t{i}", "description": "d"} for i in range(29)]
                    else:
                        tools = [{"name": f"p{i}", "description": "d"} for i in range(6)] + [{"name": "get_account_summary", "description": "d"}]
                    self._send_json(200, {"jsonrpc": "2.0", "id": rpc["id"], "result": {"tools": tools}})
                elif method == "tools/call" and rpc["params"]["name"] == "get_account_summary":
                    self._send_json(200, {
                        "jsonrpc": "2.0", "id": rpc["id"],
                        "result": {"content": [{"type": "text", "text": json.dumps(SUMMARY)}], "isError": False},
                    })
                else:
                    self._send_json(200, {"jsonrpc": "2.0", "id": rpc["id"], "error": {"code": -32601, "message": "unknown"}})
                return

            self.send_response(404)
            self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", state
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def env(tmp_path: Path, server) -> dict[str, str]:
    base_url, _ = server
    home, bin_dir, store = tmp_path / "home", tmp_path / "bin", tmp_path / "github"
    for d in (home, bin_dir, store):
        d.mkdir()
    _exe(bin_dir / "gh", FAKE_GH)
    token_file = home / ".config" / "paper-trade" / "fund.env"
    token_file.parent.mkdir(parents=True)
    token_file.write_text(f"PAPER_TOKEN={TOKEN}\n", encoding="utf-8")
    token_file.chmod(0o644)
    return {
        "HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}", "LANG": "C.UTF-8",
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "FAKE_GH_STORE": str(store), "KABUKPI_BASE_URL": base_url,
    }


def _setup(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SETUP), "--repo", "fund", *args],
        env=env, capture_output=True, text=True, check=False,
    )


def _git(env: dict[str, str], *args: str) -> str:
    bare = Path(env["FAKE_GH_STORE"]) / "tester" / "fund.git"
    return subprocess.run(["git", "-C", str(bare), *args], env=env, capture_output=True, text=True, check=True).stdout


def test_second_run_changes_nothing_and_only_analysis_connectors_are_left(env: dict[str, str]) -> None:
    first = _setup(env)
    assert first.returncode == 0, first.stderr
    assert "MCP: 分析用 29 個、注文用 7 個、現金 10,000,000 円" in first.stdout
    second = _setup(env)
    assert second.returncode == 0, second.stderr
    assert "作った" not in second.stdout and "足した" not in second.stdout and "コミットした" not in second.stdout

    assert (Path(env["FAKE_GH_STORE"]) / "created").read_text().split() == ["tester/fund"]
    assert _git(env, "rev-list", "--count", "main").strip() == "1"
    assert _git(env, "ls-tree", "-r", "--name-only", "main").split() == [".claude/settings.json", ".gitignore", ".mcp.json", "AGENTS.md", "mcp_client.py", "rules.md"]
    repo = Path(env["HOME"]) / "fund"
    assert not (repo / "CLAUDE.md").exists()
    assert not (repo / "run.sh").exists()
    settings = json.loads(_git(env, "show", "main:.claude/settings.json"))
    assert settings["disableClaudeAiConnectors"] is False
    denied = set(settings["permissions"]["deny"])
    assert {f"mcp__claude_ai_{n}" for n in ("kabukpi", "conoha_vps", "Linear", "Slack", "Google_Drive", "Gmail")} <= denied
    assert not denied & {"mcp__claude_ai_Jquants_MCP", "mcp__claude_ai_IR_BankMCP", "mcp__kabukpi-analyst", "mcp__kabukpi-paper"}
    rules = (repo / "rules.md").read_text(encoding="utf-8")
    assert "初期資金 1,000 万円。開設日は 2026-12-17" in rules
    assert "基準は 2026-12-16 の終値から数えた配当込みTOPIX" in rules
    assert "配当込みTOPIX + 15%pt" in (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "Claude" not in rules
    assert "{" not in rules
    token_file = Path(env["HOME"]) / ".config" / "paper-trade" / "fund.env"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600

    cli = subprocess.run(
        [sys.executable, str(repo / "mcp_client.py"), "--token-file", str(token_file), "call", "paper", "get_account_summary"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert cli.returncode == 0, cli.stderr
    assert json.loads(cli.stdout)["cash"] == 10_000_000


def test_two_step_device_login_completes_setup_without_vps(env: dict[str, str], server) -> None:
    _, state = server
    token_file = Path(env["HOME"]) / ".config" / "paper-trade" / "fund.env"
    token_file.unlink()

    step1 = _setup(env, "--start-login")
    assert step1.returncode == 0, step1.stderr
    assert "ABCD-EFGH" in step1.stdout
    assert "/oauth/device?user_code=ABCD-EFGH" in step1.stdout
    assert not token_file.exists()

    state.approved = True
    step2 = _setup(env, "--poll-interval", "0.01")
    assert step2.returncode == 0, step2.stderr
    assert "MCP: 分析用 29 個、注文用 7 個、現金 10,000,000 円" in step2.stdout
    assert TOKEN not in step2.stdout + step2.stderr
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    saved = token_file.read_text(encoding="utf-8")
    assert f"PAPER_TOKEN={TOKEN}\n" in saved and f"PAPER_REFRESH_TOKEN={REFRESH}\n" in saved and "PAPER_TOKEN_EXPIRES_AT=" in saved
    assert not token_file.with_suffix(".device.json").exists()


def test_token_stays_out_of_output_and_commits(env: dict[str, str]) -> None:
    done = _setup(env)
    assert done.returncode == 0, done.stderr
    assert TOKEN not in done.stdout + done.stderr
    for name in _git(env, "ls-tree", "-r", "--name-only", "main").split():
        assert TOKEN not in _git(env, "show", f"main:{name}")


def _token_file(env: dict[str, str], days_left: float, refresh: str = REFRESH) -> Path:
    path = Path(env["HOME"]) / ".config" / "paper-trade" / "fund.env"
    path.write_text(
        f"NOTE=keep\nPAPER_TOKEN={TOKEN}\nPAPER_REFRESH_TOKEN={refresh}\nPAPER_TOKEN_EXPIRES_AT={int(time.time() + days_left * 86400)}\n",
        encoding="utf-8",
    )
    path.chmod(0o600)
    return path


def _client(env: dict[str, str], path: Path, *args: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, str(SKILL / "scripts" / "mcp_client.py"), "--token-file", str(path), *args],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


@pytest.mark.parametrize("days_left, refreshes", [(16, 0), (14, 1), (-1, 1)])
def test_refresh_replaces_the_token_only_near_expiry(env: dict[str, str], server, days_left: int, refreshes: int) -> None:
    _, state = server
    path = _token_file(env, days_left)
    out, err = (client := _client(env, path, "refresh")).communicate()
    assert client.returncode == 0, err
    assert TOKEN not in out + err
    assert state.refreshes == refreshes
    text = path.read_text(encoding="utf-8")
    assert "NOTE=keep\n" in text and f"PAPER_TOKEN={state.expected_token}\n" in text and f"PAPER_REFRESH_TOKEN={state.refresh_token}\n" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert _client(env, path, "call", "paper", "get_account_summary").wait() == 0


def test_parallel_refreshes_use_the_refresh_token_once(env: dict[str, str], server) -> None:
    _, state = server
    path = _token_file(env, 1)
    clients = [_client(env, path, "refresh") for _ in range(6)]
    assert [c.wait() for c in clients] == [0] * 6
    assert state.refreshes == 1


@pytest.mark.parametrize("days_left, code", [(3, 0), (-1, 1)])
def test_refused_refresh_stops_only_after_expiry(env: dict[str, str], days_left: int, code: int) -> None:
    path = _token_file(env, days_left, refresh="revoked")
    before = path.read_text(encoding="utf-8")
    _, err = (client := _client(env, path, "refresh")).communicate()
    assert client.returncode == code
    assert "トークンを更新できない" in err
    assert path.read_text(encoding="utf-8") == before


def test_account_token_without_refresh_token_is_left_alone(env: dict[str, str], server) -> None:
    _, state = server
    path = Path(env["HOME"]) / ".config" / "paper-trade" / "fund.env"
    assert _client(env, path, "refresh").wait() == 0
    assert state.refreshes == 0
    assert path.read_text(encoding="utf-8") == f"PAPER_TOKEN={TOKEN}\n"


def test_setup_refreshes_an_expired_token(env: dict[str, str], server) -> None:
    _, state = server
    _token_file(env, -1)
    done = _setup(env)
    assert done.returncode == 0, done.stderr
    assert state.refreshes == 1


@pytest.mark.parametrize("args", [(), ("--start-login",)])
def test_missing_gh_stops_before_anything_is_made(env: dict[str, str], tmp_path: Path, args: tuple[str, ...]) -> None:
    bare = tmp_path / "nogh"
    bare.mkdir()
    (bare / "git").symlink_to(shutil.which("git"))
    done = _setup({**env, "PATH": str(bare)}, *args)
    assert done.returncode != 0
    assert "gh が無い" in done.stderr and "https://cli.github.com" in done.stderr
    assert not (Path(env["HOME"]) / "fund").exists()
    assert not list((Path(env["HOME"]) / ".config" / "paper-trade").glob("*.device.json"))


def test_gh_without_login_asks_for_login(env: dict[str, str], tmp_path: Path) -> None:
    _exe(tmp_path / "bin" / "gh", "#!/bin/sh\nexit 4\n")
    done = _setup(env, "--start-login")
    assert done.returncode != 0
    assert "gh auth login" in done.stderr


def test_wrong_token_stops_before_instructions(env: dict[str, str], server) -> None:
    _, state = server
    state.expected_token = "other-token"
    done = _setup(env)
    assert done.returncode != 0
    assert "MCP につながらない" in done.stderr
    assert not (Path(env["HOME"]) / "fund" / "rules.md").exists()


def test_rerun_keeps_files_the_agent_edited(env: dict[str, str]) -> None:
    assert _setup(env).returncode == 0
    agents = Path(env["HOME"]) / "fund" / "AGENTS.md"
    agents.write_text("自分で書き直した\n", encoding="utf-8")
    settings = agents.parent / ".claude" / "settings.json"
    settings.write_text('{"model": "x"}\n', encoding="utf-8")
    done = _setup(env)
    assert done.returncode == 0, done.stderr
    assert agents.read_text(encoding="utf-8") == "自分で書き直した\n"
    assert settings.read_text(encoding="utf-8") == '{"model": "x"}\n'
    assert re.search(r"AGENTS\.md（.*上書きしない", done.stdout) and re.search(r"\.claude/settings\.json（.*上書きしない", done.stdout)


def test_own_instructions_replace_the_templates(env: dict[str, str], tmp_path: Path) -> None:
    own = tmp_path / "own"
    own.mkdir()
    (own / "rules.md").write_text("# 自分の決まり {そのまま}\n", encoding="utf-8")
    assert _setup(env, "--instructions", str(own)).returncode == 0
    repo = Path(env["HOME"]) / "fund"
    assert (repo / "rules.md").read_text(encoding="utf-8") == "# 自分の決まり {そのまま}\n"
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == (SKILL / "templates" / "AGENTS.md.tmpl").read_text(encoding="utf-8")


def test_rules_give_the_update_times_of_the_crontab() -> None:
    rules = (SKILL / "templates" / "rules.md.tmpl").read_text(encoding="utf-8")
    said = re.findall(r"^- \*\*(平日|毎日)? ?(\d+):(\d+)(?:〜(\d+):(\d+))? 頃", rules.split("## データの更新目安")[1].split("\n## ")[0], re.M)
    jobs = [line.split(None, 5) for line in (ROOT / "deploy" / "crontab").read_text(encoding="utf-8").splitlines() if re.match(r"\d", line)]

    def at(*needles: str) -> list[tuple[str, int, int]]:
        found = [j for j in jobs if all(n in j[5] for n in needles)]
        return [("平日" if j[4] == "1-5" else "毎日", int(j[1]), int(j[0])) for j in found]

    disclosures = [(int(j[0]), j[1]) for j in jobs if "tdnet_xbrl_r2.py" in j[5]]
    assert said[0] == ("", "12", "30", "23", "00") and disclosures == [(32, "12-22"), (2, "13-23")]
    prices, settle = at("run_batch.py --prices-only"), at("settle.py")
    daily = [j for j in at("run_batch.py") if j not in prices]
    assert [(day, int(h), int(m)) for day, h, m, *_ in said[1:]] == [*prices, *daily, *settle]


def _percent(rate) -> str:
    return f"{float(rate) * 100:g}%"


@pytest.mark.parametrize("name", ["rules.md", "INSTRUCTIONS"])
def test_margin_rules_text_has_the_numbers_the_engine_uses(name: str) -> None:
    rules = (SKILL / "templates" / "rules.md.tmpl").read_text(encoding="utf-8")
    whole = {"rules.md": rules, "INSTRUCTIONS": paper_mcp.INSTRUCTIONS}[name]
    text = whole.split("## 制度信用\n")[1].split("\n## ")[0]
    stages = [margin.REGULATED[c] for c in ("003", "004", "005")]
    said = {
        "保証金率": re.findall(r"保証金率は ([\d.]+%)", text),
        "増担": re.findall(r"(\d) 次 ([\d.]+%)（うち現金 ([\d.]+%)）", text),
        "新規の停止": re.findall(r"(\d) 次は新規", text),
        "代用": re.findall(r"現物の時価(?: の |の |×)([\d.]+%)", text),
        "最低保証金": re.findall(r"(\d+) 万円に届かな", text),
        "単元": re.findall(r"(\d+) 単元（([\d,]+) 株）以上", text),
        "トリガー": re.findall(r"前日の終値の ([\d.]+%)", text),
        "金利": re.findall(r"金利 年 ([\d.]+%)", text),
        "貸株料": re.findall(r"貸株料 年 ([\d.]+%)", text),
        "配当落調整金": re.findall(r"配当の ([\d.]+%)", text),
        "追証": re.findall(r"が ([\d.]+%) を割ると追証", text),
        "期日": re.findall(r"建日の (\d+) か月後", text),
        "現引き・現渡し": re.findall(r"約定代金の合計の ([\d.]+%) が要る", text),
        "現引きの最低保証金": re.findall(r"代用が (\d+) 万円より少ない分", text),
    }
    assert said == {
        "保証金率": [_percent(margin.STANDARD.rate)],
        "増担": [(str(i), _percent(t.rate), _percent(t.cash_rate)) for i, t in enumerate(stages, 1)],
        "新規の停止": [str(len(stages) + 1)],
        "代用": [_percent(margin.SUBSTITUTE_RATE)],
        "最低保証金": [str(margin.MINIMUM_DEPOSIT // 10_000)],
        "単元": [(str(fill.SHORT_RULE_QTY // 100), f"{fill.SHORT_RULE_QTY:,}")],
        "トリガー": [_percent(fill.TRIGGER_RATE)],
        "金利": [_percent(margin.BUY_INTEREST_RATE)],
        "貸株料": [_percent(margin.STOCK_LOAN_RATE)],
        "配当落調整金": [_percent(1 - tax.NATIONAL_TAX)],
        "追証": [_percent(margin.MAINTENANCE_RATE)],
        "期日": [str(margin.DUE_MONTHS)],
        "現引き・現渡し": [_percent(margin.DELIVERY_MARGIN_RATE)],
        "現引きの最低保証金": [str(margin.MINIMUM_DEPOSIT // 10_000)],
    }
    rates = {margin.SUBSTITUTE_RATE, margin.MAINTENANCE_RATE, fill.TRIGGER_RATE, margin.BUY_INTEREST_RATE, margin.STOCK_LOAN_RATE,
             margin.DELIVERY_MARGIN_RATE,
             1 - tax.NATIONAL_TAX, margin.STANDARD.rate, *(r for t in stages for r in (t.rate, t.cash_rate))}
    assert set(re.findall(r"[\d.]+%", text)) == {_percent(r) for r in rates}
