from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from argparse import Namespace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analyzer" / "agent_forecast"))

import claude_context
import forecast_db
import pit_run

LOG = Path(__file__).parent / "fixtures" / "forecast_claude_stream.jsonl"
MANIFEST = {"id": "6036_Q1_20260930", "code": "60360", "name": "テスト技研", "period_type": "Q1",
            "period_end": "2026-09-30", "fiscal_year_end": "2027-06", "as_of": "2026-11-13T15:29:00",
            "announced_at": None, "consolidated": True, "forecast_revision": {"revised": False}}
ACTUAL = {
    "announced_at": "2026-11-13 15:30",
    "standalone": {"values": {"net_sales": 1000.0, "operating_income": 100.0, "eps": 24.0},
                   "excluded": {"eps": "分割"}},
    "baselines": {"company_forecast": {"values": {"net_sales": 980.0}}, "prior_year": {"values": {"net_sales": 900.0}}},
}
FILE_TOOLS = ("Read", "Grep", "Glob", "Bash", "Edit", "Write", "WebFetch", "WebSearch")


def test_claude_sees_no_built_in_tool_and_only_the_pit_mcp_on_the_vps(tmp_path: Path) -> None:
    mcp = tmp_path / "mcp.json"
    mcp.write_text(json.dumps(pit_run.mcp_config("stock-vps-pit", "r1")))
    argv = pit_run.claude_argv("予想して", pit_run.CONDITIONS["mcp"], mcp, "sonnet", "s1")
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--allowedTools") + 1] == "mcp__pit__*"
    assert argv[argv.index("--mcp-config") + 1] == str(mcp)
    assert "--strict-mcp-config" in argv and argv[argv.index("--setting-sources") + 1] == ""
    assert not any(tool in arg for arg in argv[3:] for tool in FILE_TOOLS)
    assert "--dangerously-skip-permissions" not in argv and "--add-dir" not in argv
    servers = json.loads(mcp.read_text())["mcpServers"]
    assert list(servers) == ["pit"]
    assert [servers["pit"]["command"], *servers["pit"]["args"]] == ["ssh", "-T", "-o", "BatchMode=yes", "stock-vps-pit", "mcp", "r1"]


@pytest.mark.parametrize(("condition", "tools", "allowed", "has_mcp"), [
    ("web", "WebSearch,WebFetch", "WebSearch,WebFetch", False),
    ("mcp_web", "WebSearch,WebFetch", "mcp__pit__*,WebSearch,WebFetch", True),
])
def test_web_conditions_add_only_web_search_and_fetch(tmp_path: Path, condition: str, tools: str, allowed: str,
                                                      has_mcp: bool) -> None:
    mcp = tmp_path / "mcp.json"
    argv = pit_run.claude_argv("予想して", pit_run.CONDITIONS[condition], mcp, None, "s1")
    assert argv[argv.index("--tools") + 1] == tools
    assert argv[argv.index("--allowedTools") + 1] == allowed
    assert ("--mcp-config" in argv) is has_mcp
    assert "--strict-mcp-config" in argv and argv[argv.index("--setting-sources") + 1] == ""
    assert not any(tool in arg for arg in argv[3:] for tool in ("Read", "Grep", "Glob", "Bash", "Edit", "Write"))


def _vps(tmp_path: Path) -> Namespace:
    return Namespace(db=str(tmp_path / "stock.db"), root=tmp_path / "root", forecast_db=tmp_path / "forecasts.db",
                     code="6036", period_type="Q1", period_end=date(2026, 9, 30), as_of="2026-11-13T15:29",
                     vendor="claude", condition="mcp", model="sonnet", error=None)


def _fake_build(actual: dict | None):
    def build(target, stock_db, root):
        base = root / target.id
        (base / "answer").mkdir(parents=True, exist_ok=True)
        (base / "answer" / "actual.json").write_text(json.dumps(actual))
        return {**MANIFEST, "as_of": target.as_of.isoformat(), "announced_at": actual and actual["announced_at"]}
    return build


def _now() -> datetime:
    return datetime.now(pit_run.pit.point_in_time.JST).replace(tzinfo=None, second=0, microsecond=0)


@pytest.mark.parametrize(("as_of", "actual"), [
    (lambda: _now() - timedelta(hours=1), None),
    (lambda: _now() + timedelta(minutes=30), None),
    (_now, ACTUAL),
])
def test_vps_refuses_a_web_run_unless_the_target_is_unannounced_and_the_cutoff_is_now(
        tmp_path: Path, monkeypatch, as_of, actual) -> None:
    monkeypatch.setattr(pit_run.pit, "build", _fake_build(actual))
    for condition in ("web", "mcp_web"):
        with pytest.raises(SystemExit):
            pit_run.start(Namespace(**{**vars(_vps(tmp_path)), "condition": condition,
                                       "as_of": as_of().isoformat(timespec="minutes")}))
    con = forecast_db.open_db(tmp_path / "forecasts.db")
    assert con.execute("SELECT COUNT(*) FROM forecast_runs").fetchone()[0] == 0


def test_vps_starts_a_web_run_on_an_unannounced_target_with_cutoff_now(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(pit_run.pit, "build", _fake_build(None))
    pit_run.start(Namespace(**{**vars(_vps(tmp_path)), "condition": "web", "as_of": "now"}))
    started = json.loads(capsys.readouterr().out)
    assert "WebSearch" in started["prompt"] and "corpus_read" not in started["prompt"]
    con = forecast_db.open_db(tmp_path / "forecasts.db")
    assert con.execute("SELECT condition, status FROM forecast_runs").fetchone()[:] == ("web", "running")


def test_unknown_condition_and_gemini_web_are_refused_before_anything_runs(monkeypatch) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(pit_run, "remote", lambda host, *words, stdin=None: calls.append(words) or "")
    for argv in (["start", "--code", "6036", "--period-type", "Q1", "--period-end", "2026-09-30", "--as-of", "now",
                  "--vendor", "claude", "--condition", "no_monthly"],
                 ["run", "--code", "6036", "--period-type", "Q1", "--period-end", "2026-09-30", "--as-of", "now",
                  "--vendor", "gemini", "--condition", "mcp", "--condition", "web"]):
        monkeypatch.setattr(sys, "argv", ["pit_run.py", *argv])
        with pytest.raises(SystemExit) as exc:
            pit_run.main()
        assert exc.value.code != 0
    assert calls == []


def _with_web_calls(tmp_path: Path) -> Path:
    lines = LOG.read_text().splitlines()
    calls = [
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "w1", "name": "WebSearch", "input": {"query": "テスト技研 受注"}},
            {"type": "tool_use", "id": "w2", "name": "WebFetch", "input": {"url": "https://example.com/ir", "prompt": "受注"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "w1", "content": "検索結果 3 件"},
            {"type": "tool_result", "tool_use_id": "w2", "content": [{"type": "text", "text": "失敗"}], "is_error": True}]}},
    ]
    log = tmp_path / "web.jsonl"
    log.write_text("\n".join([lines[0], *map(json.dumps, calls), *lines[1:]]) + "\n")
    return log


@pytest.mark.parametrize(("condition", "outside"), [("mcp", "WebSearch"), ("web", "mcp__pit__earnings_detail"), ("mcp_web", None)])
def test_finish_allows_only_the_tools_of_the_condition_the_run_started_with(tmp_path: Path, monkeypatch, capsys,
                                                                            condition: str, outside: str | None) -> None:
    args = _vps(tmp_path)
    con = forecast_db.open_db(args.forecast_db)
    tid = forecast_db.put_target(con, MANIFEST, forecast_db.pack_sha256(MANIFEST))
    run_id = forecast_db.start_run(con, tid, condition=condition, vendor="claude", model=None, prompt="p")
    monkeypatch.setattr(pit_run.pit, "build", _fake_build(None))
    pit_run.finish(Namespace(**{**vars(args), "run_id": run_id}), _with_web_calls(tmp_path).read_bytes())
    row = con.execute("SELECT status, error FROM forecast_runs").fetchone()
    assert row["status"] == ("failed" if outside else "done")
    assert outside is None and row["error"] is None or outside in row["error"]
    reads = con.execute("SELECT seq, tool, kind, ref_id, json_extract(args_json, '$.query'), result_chars, is_error "
                        "FROM forecast_reads ORDER BY seq").fetchall()
    assert [tuple(r) for r in reads] == [
        (1, "WebSearch", "web", None, "テスト技研 受注", len("検索結果 3 件"), 0),
        (2, "WebFetch", "web", "https://example.com/ir", None, len("失敗"), 1),
    ]


def test_vps_start_then_finish_records_the_run_and_scores_once_announced(tmp_path: Path, monkeypatch, capsys) -> None:
    args = _vps(tmp_path)
    monkeypatch.setattr(pit_run.pit, "build", _fake_build(None))
    pit_run.start(args)
    started = json.loads(capsys.readouterr().out)
    assert "予想" in started["prompt"]
    con = forecast_db.open_db(args.forecast_db)
    assert forecast_db.running_as_of(con, started["run_id"]) == "2026-11-13 15:29:00"

    monkeypatch.setattr(pit_run.pit, "build", _fake_build(ACTUAL))
    pit_run.finish(Namespace(**{**vars(args), "run_id": started["run_id"]}), LOG.read_bytes())
    assert "done" in capsys.readouterr().out
    row = con.execute("SELECT status, vendor, model FROM forecast_runs").fetchone()
    assert tuple(row) == ("done", "claude", "claude-sonnet-5-5")
    assert (args.root / MANIFEST["id"] / "runs" / f"{started['run_id']}.jsonl").read_bytes() == LOG.read_bytes()
    assert con.execute("SELECT actual_value FROM forecast_scores WHERE metric = 'net_sales'").fetchone()[0] == 1000.0
    try:
        forecast_db.running_as_of(con, started["run_id"])
    except KeyError:
        pass
    else:
        raise AssertionError("終わった実行の MCP は開けない")


def test_start_records_the_version_of_the_prompt_template(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(pit_run.pit, "build", _fake_build(None))
    template = hashlib.sha256((ROOT / "analyzer" / "agent_forecast" / "prompt.md").read_bytes()).hexdigest()
    for vendor in ("claude", "claude", "gemini"):
        pit_run.start(Namespace(**{**vars(_vps(tmp_path)), "vendor": vendor}))
    con = forecast_db.open_db(tmp_path / "forecasts.db")
    rows = con.execute("SELECT vendor, template_sha256, prompt_sha256 FROM forecast_runs").fetchall()
    versions = {vendor: {r[1] for r in rows if r[0] == vendor} for vendor in ("claude", "gemini")}
    assert versions["gemini"] == {template}
    assert len(versions["claude"]) == 1 and template not in versions["claude"], "日付を隠す前の Claude の予想と版を分ける"
    assert template not in {r[2] for r in rows}


def test_the_runner_starts_as_a_script() -> None:
    script = ROOT / "analyzer" / "agent_forecast" / "pit_run.py"
    subprocess.run([sys.executable, str(script), "--help"], cwd=ROOT, capture_output=True, check=True)


SEND = """
import json, os, sys, urllib.error, urllib.request
hidden = all(os.environ.get(f"CLAUDE_CODE_DISABLE_{n}") == "1" for n in ("CURRENT_DATE", "ENVIRONMENT_INFO"))
text = eval(sys.argv[1]) if hidden else "環境変数が無い " + os.getcwd()
if text:
    body = json.dumps({"system": text}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", body))
    except urllib.error.HTTPError:
        pass
"""


@pytest.mark.parametrize(("text", "refused"), [
    ("'締切は 2026 年 8 月 13 日'", None),
    ("f\"Today's date is {__import__('datetime').date.today()}.\"", "今日の日付"),
    ("'Primary working directory: ' + os.getcwd()", "作業フォルダ"),
    ("''", "確かめられない"),
])
def test_claude_is_not_run_when_it_would_be_told_today(text: str, refused: str | None) -> None:
    def argv(prompt: str) -> list[str]:
        return [sys.executable, "-c", SEND, text]

    if refused is None:
        claude_context.refuse_if_today_is_sent(argv)
    else:
        with pytest.raises(SystemExit, match=refused):
            claude_context.refuse_if_today_is_sent(argv)


def test_a_run_that_called_anything_but_pit_fails(tmp_path: Path) -> None:
    lines = LOG.read_text().splitlines()
    sneaky = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x", "name": "mcp__kabukpi__db_query",
                                                            "input": {"sql": "SELECT 1"}}]}}
    log = tmp_path / "run.jsonl"
    log.write_text("\n".join([lines[0], json.dumps(sneaky), *lines[1:]]) + "\n")
    con = forecast_db.open_db(tmp_path / "forecasts.db")
    tid = forecast_db.put_target(con, MANIFEST, forecast_db.pack_sha256(MANIFEST))
    run_id = forecast_db.start_run(con, tid, condition="mcp", vendor="gemini", model=None, prompt="p")
    forecast_db.finish_run(con, run_id, log)
    status, error = con.execute("SELECT status, error FROM forecast_runs").fetchone()
    assert status == "failed" and "mcp__kabukpi__db_query" in error


def test_mcp_prompt_points_at_the_tools_not_files() -> None:
    prompt = pit_run.prompt_for(MANIFEST, "mcp")
    assert hashlib.sha256(prompt.encode()).hexdigest() == "116d3c5be961a7d23e49125a6989ad2fab0ca722a6dd4e5433cae80c66ccb2f8"
    assert "WebSearch" not in prompt
    assert "corpus_read" in prompt and "earnings_detail" in prompt and "share_actions" in prompt and "macro_series" in prompt
    assert "README.md" not in prompt and "./data/" not in prompt
    assert "15:29" in prompt
    announced = {**MANIFEST, "as_of": "2026-11-01T09:00:00", "announced_at": "2026-11-13 15:30"}
    pre_announce = {**MANIFEST, "as_of": "2026-11-01T09:00:00", "announced_at": None}
    assert pit_run.prompt_for(announced, "mcp") == pit_run.prompt_for(pre_announce, "mcp")
    assert "11 月 13 日" not in pit_run.prompt_for(announced, "mcp")


def test_gemini_workspace_isolates_tools_and_converts_stream_json(tmp_path: Path) -> None:
    global_mcp = tmp_path / "global_mcp.json"
    global_mcp.write_text(json.dumps({"mcpServers": {"kabukpi": {"url": "https://kabukpi.com/mcp"}, "extra": {"command": "x"}}}))
    work = tmp_path / "work"
    work.mkdir()
    settings_raw, denials_path = pit_run.setup_agy_workspace(work, "stock-vps-pit", "r42", global_mcp=global_mcp)
    mcp_cfg = json.loads((work / ".agents" / "mcp_config.json").read_text())["mcpServers"]
    assert mcp_cfg["kabukpi"] == {"disabled": True}
    assert mcp_cfg["linear"] == {"disabled": True}
    assert mcp_cfg["extra"] == {"disabled": True}
    assert [mcp_cfg["pit"]["command"], *mcp_cfg["pit"]["args"]] == ["ssh", "-T", "-o", "BatchMode=yes", "stock-vps-pit", "mcp", "r42"]
    assert set(mcp_cfg["pit"]["tools"]) == set(pit_run.PIT_POLICIES)
    assert all(v == {"eager": True} for v in mcp_cfg["pit"]["tools"].values())

    agent_md = (work / ".agents" / "agents" / "pit-only.md").read_text()
    assert "tools: []" in agent_md and "commandExecutionPolicy: off" in agent_md

    settings = json.loads(settings_raw)
    assert settings["allowNonWorkspaceAccess"] is False
    assert settings["permissions"]["allow"] == ["mcp(pit/*)"]
    for denied in ("command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(kabukpi/*)", "mcp(extra/*)"):
        assert denied in settings["permissions"]["deny"]

    gate = work / ".agents" / "gate.py"
    allow = subprocess.run([sys.executable, str(gate)], input='{"toolCall":{"name":"mcp_pit_share_actions","args":{"code":"6036"}}}',
                           capture_output=True, text=True, check=True)
    assert json.loads(allow.stdout) == {"decision": "allow"}
    deny = subprocess.run([sys.executable, str(gate)], input='{"toolCall":{"name":"run_command","args":{"CommandLine":"ls"}}}',
                          capture_output=True, text=True, check=True)
    assert json.loads(deny.stdout)["decision"] == "deny"
    assert json.loads(denials_path.read_text())["tool"] == "run_command"

    argv = pit_run.agy_argv("予想して", settings_raw, "gemini-4-carbon-high")
    assert "--agent" in argv and argv[argv.index("--agent") + 1] == "pit-only"
    assert "--disable-slash-commands" in argv and "--dangerously-skip-permissions" not in argv

    forecast_block = '```json\n{"forecast": {"net_sales": 1050, "operating_income": 110}, "confidence": "高"}\n```'
    agy_lines = [
        {"event": "init", "init": {"model": "gemini-4-carbon-high", "tools": []}},
        {"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response"}},
        {"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "tool",
                                                 "tool_name": "mcp_pit_share_actions",
                                                 "tool_info": {"name": "mcp_pit_share_actions", "parameters": {"code": "6036"}}}},
        {"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "tool",
                                                 "tool_name": "mcp_pit_share_actions",
                                                 "tool_info": {"name": "mcp_pit_share_actions", "parameters": {"code": "6036"},
                                                               "output": "ok"}}},
        {"event": "step_update", "step_update": {"step_index": 3, "state": "DONE", "step_type": "agent_response",
                                                 "text_delta": forecast_block}},
        {"event": "result", "result": {"status": "SUCCESS", "response": forecast_block, "duration_seconds": 12.4,
                                       "num_turns": 1, "usage": {"input_tokens": 6000, "cache_read_tokens": 1500,
                                                                 "output_tokens": 300, "thinking_tokens": 220,
                                                                 "total_tokens": 6300}}},
    ]
    converted = pit_run.agy_stream_to_claude_jsonl(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in agy_lines).encode("utf-8"),
        "gemini-4-carbon-high",
        [{"tool": "run_command"}],
    )
    out_log = tmp_path / "gemini.jsonl"
    out_log.write_bytes(converted)
    con = forecast_db.open_db(tmp_path / "forecasts.db")
    tid = forecast_db.put_target(con, MANIFEST, forecast_db.pack_sha256(MANIFEST))
    run_id = forecast_db.start_run(con, tid, condition="mcp", vendor="gemini", model="gemini-4-carbon-high", prompt="p")
    forecast_db.finish_run(con, run_id, out_log)
    row = con.execute("SELECT status, vendor, model, input_tokens, cache_read_tokens, output_tokens, reasoning_tokens, "
                      "num_turns, denials FROM forecast_runs WHERE run_id = ?", (run_id,)).fetchone()
    assert tuple(row) == ("done", "gemini", "gemini-4-carbon-high", 4500, 1500, 300, 220, 2, 1)


def test_interrupted_forecast_still_finishes_the_run_on_the_vps(monkeypatch) -> None:
    calls: list[tuple] = []

    def fake_remote(host: str, *words: str, stdin: bytes | None = None) -> str:
        calls.append((host, *words, stdin))
        if words[0] == "start":
            return json.dumps({"run_id": "r99", "prompt": "予想して"})
        return "finished"

    def boom(*_a, **_kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(pit_run, "remote", fake_remote)
    monkeypatch.setattr(pit_run.subprocess, "run", boom)
    target = pit_run.pit.Target("60360", "Q1", date(2026, 9, 30), datetime(2026, 11, 13, 15, 29))
    args = Namespace(vendor="claude", model="sonnet", timeout=30)
    with pytest.raises(KeyboardInterrupt):
        pit_run.forecast("stock-vps-pit", target, args, "mcp")
    assert [c[1] for c in calls] == ["start", "finish"]
    assert calls[1][2:4] == ("r99", "interrupted")


LOG = Path(__file__).parent / "fixtures" / "forecast_claude_stream.jsonl"


@pytest.mark.parametrize(("first", "retried"), [
    (LOG.read_text().replace(r'\"eps\": 25.3\n }', r'\"eps\": 25.3,\n }'), True),
    (LOG.read_text(), False),
    (LOG.read_text().replace('"is_error": false', '"is_error": true'), False),
])
def test_an_unreadable_json_is_sent_back_once_in_the_same_session(monkeypatch, first: str, retried: bool) -> None:
    calls: list[list[str]] = []
    finished: list[bytes] = []
    dropped: list[Path] = []
    cwds: list[Path] = []

    def fake_remote(host: str, *words: str, stdin: bytes | None = None) -> str:
        if words[0] == "start":
            return json.dumps({"run_id": "r99", "prompt": "予想して"})
        finished.append(stdin)
        return "finished"

    def fake_run(argv, *, stdout, cwd, env, **_kw):
        assert all(env[f"CLAUDE_CODE_DISABLE_{name}"] == "1" for name in ("CURRENT_DATE", "ENVIRONMENT_INFO"))
        calls.append(argv)
        cwds.append(cwd)
        stdout.write((first if len(calls) == 1 else LOG.read_text()).encode())

    monkeypatch.setattr(pit_run, "remote", fake_remote)
    monkeypatch.setattr(pit_run.subprocess, "run", fake_run)
    monkeypatch.setattr(pit_run, "drop_session", dropped.append)
    target = pit_run.pit.Target("60360", "Q1", date(2026, 9, 30), datetime(2026, 11, 13, 15, 29))
    pit_run.forecast("stock-vps-pit", target, Namespace(vendor="claude", model="sonnet", timeout=30), "mcp")

    session = calls[0][calls[0].index("--session-id") + 1]
    assert len(calls) == (2 if retried else 1) and dropped == cwds[:1] and set(cwds) == {cwds[0]}
    if retried:
        assert calls[1][calls[1].index("--resume") + 1] == session
        assert "JSON の文法の誤り" in calls[1][2] and "予想して" not in calls[1][2]
        assert calls[1][3:calls[1].index("--resume")] == calls[0][3:calls[0].index("--session-id")]
    assert finished == [(first + (LOG.read_text() if retried else "")).encode()]


def test_drop_session_removes_only_the_work_dirs_project(tmp_path: Path) -> None:
    mine = tmp_path / "-tmp-pit-ab-c1"
    (mine / "memory").mkdir(parents=True)
    (mine / "s1.jsonl").write_text("{}")
    other = tmp_path / "-home-me"
    other.mkdir()
    (other / "s2.jsonl").write_text("{}")
    pit_run.drop_session(Path("/tmp/pit-ab_c1"), tmp_path)
    pit_run.drop_session(Path("/tmp/pit-gone"), tmp_path)
    assert not mine.exists() and (other / "s2.jsonl").is_file()


def test_batch_passes_until_to_remote_list(monkeypatch) -> None:
    seen: list[tuple] = []

    def fake_remote(host: str, *words: str, stdin: bytes | None = None) -> str:
        seen.append(words)
        return ""

    monkeypatch.setattr(pit_run, "remote", fake_remote)
    monkeypatch.setattr(sys, "argv", ["pit_run.py", "batch", "--cutoff-after", "2026-09-01", "--until", "2026-10-01",
                                      "--codes", "6036,2780", "--vendor", "gemini"])
    pit_run.main()
    assert seen == [("list", "2026-09-01", "6036,2780", "2026-10-01")]


def _dump(con) -> list[tuple]:
    return [tuple(r) for r in con.execute("SELECT * FROM forecast_scores ORDER BY run_id, metric")]


def test_a_run_before_the_announcement_is_scored_once_the_actual_appears(tmp_path: Path) -> None:
    root, ledger = tmp_path / "root", tmp_path / "forecasts.db"
    base = root / MANIFEST["id"]
    (base / "answer").mkdir(parents=True)
    (base / "manifest.json").write_text(json.dumps(MANIFEST))
    (base / "answer" / "actual.json").write_text("null")
    con = forecast_db.open_db(ledger)
    tid = forecast_db.put_target(con, MANIFEST, forecast_db.pack_sha256(MANIFEST))
    runs = [forecast_db.start_run(con, tid, condition=c, vendor="claude", model="sonnet", prompt="p") for c in ("mcp", "mcp", "no_monthly")]
    for run_id in runs:
        forecast_db.finish_run(con, run_id, LOG)

    assert pit_run.score(root, ledger) == 0
    assert con.execute("SELECT COUNT(*) FROM forecast_scores WHERE actual_value IS NOT NULL").fetchone()[0] == 0

    (base / "answer" / "actual.json").write_text(json.dumps(ACTUAL))
    assert pit_run.score(root, ledger) == 3
    first = _dump(con)
    assert pit_run.score(root, ledger) == 3
    assert _dump(con) == first
    rows = con.execute(
        "SELECT r.condition, s.pred_value, s.actual_value, s.error_pct, s.guidance_base, s.prior_year_base "
        "FROM forecast_scores s JOIN forecast_runs r USING (run_id) WHERE s.metric = 'net_sales' ORDER BY r.condition",
    ).fetchall()
    assert [tuple(r) for r in rows] == [("mcp", 1050.0, 1000.0, 5.0, 980.0, 900.0)] * 2 + [("no_monthly", 1050.0, 1000.0, 5.0, 980.0, 900.0)]
    eps = con.execute("SELECT DISTINCT excluded_reason FROM forecast_scores WHERE metric = 'eps'").fetchall()
    assert [r[0] for r in eps] == ["分割"]
    assert con.execute("SELECT announced_at FROM forecast_targets").fetchone()[0] == "2026-11-13 15:30:00"
