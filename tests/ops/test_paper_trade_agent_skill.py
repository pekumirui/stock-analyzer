from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".claude" / "skills" / "paper-trade-agent"
SETUP = SKILL / "scripts" / "setup_agent.py"
TOKEN = "pt_" + "S3cret-token_value" * 2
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

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_CLAUDE_ARGV"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if "stream-json" not in sys.argv:
    print("agent started")
    sys.exit(0)
up = os.environ.get("PAPER_TOKEN") == os.environ["FAKE_EXPECTED_TOKEN"]
status = "connected" if up else "failed"
tools = [f"mcp__kabukpi-analyst__t{i}" for i in range(29)] + [f"mcp__kabukpi-paper__t{i}" for i in range(6)]
tools += ["mcp__kabukpi-paper__get_account_summary"] if up else []
events = [
    {"type": "system", "subtype": "init", "tools": tools,
     "mcp_servers": [{"name": "kabukpi-analyst", "status": status}, {"name": "kabukpi-paper", "status": status}]},
    {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "u1", "name": "mcp__kabukpi-paper__get_account_summary", "input": {}}]}},
    {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "u1", "content": [{"type": "text", "text": os.environ["FAKE_SUMMARY"]}]}]}},
    {"type": "result", "subtype": "success"},
]
for e in events:
    print(json.dumps(e))
"""


def _exe(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    home, bin_dir, store = tmp_path / "home", tmp_path / "bin", tmp_path / "github"
    for d in (home, bin_dir, store):
        d.mkdir()
    _exe(bin_dir / "gh", FAKE_GH)
    _exe(bin_dir / "claude", FAKE_CLAUDE)
    token_file = home / ".config" / "paper-trade" / "fund.env"
    token_file.parent.mkdir(parents=True)
    token_file.write_text(f"PAPER_TOKEN={TOKEN}\n", encoding="utf-8")
    token_file.chmod(0o644)
    return {
        "HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}", "LANG": "C.UTF-8",
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "FAKE_GH_STORE": str(store), "FAKE_CLAUDE_ARGV": str(tmp_path / "claude_argv"),
        "FAKE_EXPECTED_TOKEN": TOKEN, "FAKE_SUMMARY": json.dumps(SUMMARY),
    }


def _setup(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SETUP), "--repo", "fund", *args], env=env, capture_output=True, text=True,
                          check=False)


def _git(env: dict[str, str], *args: str) -> str:
    bare = Path(env["FAKE_GH_STORE"]) / "tester" / "fund.git"
    return subprocess.run(["git", "-C", str(bare), *args], env=env, capture_output=True, text=True, check=True).stdout


def test_second_run_changes_nothing(env: dict[str, str]) -> None:
    first = _setup(env, "--no-start")
    assert first.returncode == 0, first.stderr
    assert "MCP: 分析用 29 個、注文用 7 個、現金 10,000,000 円" in first.stdout
    second = _setup(env, "--no-start")
    assert second.returncode == 0, second.stderr
    assert "作った" not in second.stdout and "足した" not in second.stdout and "コミットした" not in second.stdout

    assert (Path(env["FAKE_GH_STORE"]) / "created").read_text().split() == ["tester/fund"]
    assert _git(env, "rev-list", "--count", "main").strip() == "1"
    assert _git(env, "ls-tree", "--name-only", "main").split() == [".gitignore", ".mcp.json", "AGENTS.md", "CLAUDE.md", "rules.md", "run.sh"]
    repo = Path(env["HOME"]) / "fund"
    assert json.loads((repo / ".claude" / "settings.local.json").read_text())["enabledMcpjsonServers"] == ["kabukpi-analyst", "kabukpi-paper"]
    assert (repo / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    rules = (repo / "rules.md").read_text()
    assert "初期資金 1,000 万円。開設日は 2026-12-17" in rules
    assert "2026-12-16 の TOPIX（配当なし）の終値 3748.34" in rules
    assert "{" not in rules
    token_file = Path(env["HOME"]) / ".config" / "paper-trade" / "fund.env"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600


def test_token_stays_out_of_args_output_and_commits(env: dict[str, str]) -> None:
    done = _setup(env, "--no-start")
    assert done.returncode == 0, done.stderr
    assert TOKEN not in done.stdout + done.stderr
    assert TOKEN not in Path(env["FAKE_CLAUDE_ARGV"]).read_text()
    for name in _git(env, "ls-tree", "--name-only", "main").split():
        assert TOKEN not in _git(env, "show", f"main:{name}")


def test_wrong_token_stops_before_instructions(env: dict[str, str]) -> None:
    env["FAKE_EXPECTED_TOKEN"] = "pt_other"
    done = _setup(env, "--no-start")
    assert done.returncode != 0
    assert "MCP につながらない" in done.stderr
    assert not (Path(env["HOME"]) / "fund" / "rules.md").exists()


def test_rerun_keeps_files_the_agent_edited(env: dict[str, str]) -> None:
    assert _setup(env, "--no-start").returncode == 0
    agents = Path(env["HOME"]) / "fund" / "AGENTS.md"
    agents.write_text("自分で書き直した\n", encoding="utf-8")
    done = _setup(env, "--no-start")
    assert done.returncode == 0, done.stderr
    assert agents.read_text(encoding="utf-8") == "自分で書き直した\n"
    assert "上書きしない" in done.stdout


def test_own_instructions_replace_the_templates(env: dict[str, str], tmp_path: Path) -> None:
    own = tmp_path / "own"
    own.mkdir()
    (own / "rules.md").write_text("# 自分の決まり {そのまま}\n", encoding="utf-8")
    assert _setup(env, "--no-start", "--instructions", str(own)).returncode == 0
    repo = Path(env["HOME"]) / "fund"
    assert (repo / "rules.md").read_text(encoding="utf-8") == "# 自分の決まり {そのまま}\n"
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == (SKILL / "templates" / "AGENTS.md.tmpl").read_text(encoding="utf-8")


def test_first_start_happens_once(env: dict[str, str]) -> None:
    first = _setup(env, "--model", "opus")
    assert first.returncode == 0, first.stderr
    log = Path(env["HOME"]) / ".local" / "state" / "paper-trade" / "fund.log"
    for _ in range(100):
        if "agent started" in (log.read_text() if log.exists() else ""):
            break
        time.sleep(0.05)
    assert "AGENTS.md を読んで始めて" in log.read_text()
    launched = json.loads(Path(env["FAKE_CLAUDE_ARGV"]).read_text().splitlines()[-1])
    assert launched == ["-p", "AGENTS.md を読んで始めて", "--permission-mode", "bypassPermissions", "--model", "opus"]
    second = _setup(env, "--model", "opus")
    assert second.returncode == 0, second.stderr
    assert "起こさない" in second.stdout
