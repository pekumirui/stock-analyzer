from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analyzer" / "agent_forecast"))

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


def _args(tmp_path: Path) -> Namespace:
    return Namespace(db=str(tmp_path / "stock.db"), share=str(tmp_path / "share"), immutable=True)


def test_claude_sees_no_built_in_tool_and_only_the_pit_mcp(tmp_path: Path) -> None:
    mcp = tmp_path / "mcp.json"
    mcp.write_text(json.dumps(pit_run.mcp_config(MANIFEST, _args(tmp_path), tmp_path / "f.db", "r1")))
    argv = pit_run.claude_argv("予想して", mcp, "sonnet")
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--allowedTools") + 1] == "mcp__pit__*"
    assert argv[argv.index("--mcp-config") + 1] == str(mcp)
    assert "--strict-mcp-config" in argv and argv[argv.index("--setting-sources") + 1] == ""
    assert not any(tool in arg for arg in argv[3:] for tool in FILE_TOOLS)
    assert "--dangerously-skip-permissions" not in argv and "--add-dir" not in argv
    servers = json.loads(mcp.read_text())["mcpServers"]
    assert list(servers) == ["pit"]
    cmd = servers["pit"]["args"]
    assert cmd[0].endswith("analyzer/agent_forecast/pit_mcp.py")
    assert cmd[cmd.index("--as-of") + 1] == MANIFEST["as_of"]
    assert cmd[cmd.index("--run-id") + 1] == "r1" and "--immutable" in cmd


def test_mcp_prompt_points_at_the_tools_not_files() -> None:
    prompt = pit_run.prompt_for(MANIFEST)
    assert "corpus_read" in prompt and "earnings_detail" in prompt
    assert "README.md" not in prompt and "./data/" not in prompt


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
