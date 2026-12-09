from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analyzer" / "agent_forecast"))
import forecast_db as fdb

LOG = Path(__file__).parent / "fixtures" / "forecast_claude_stream.jsonl"
SPLIT = "株式分割・併合の権利落ち日 2026-10-29 が前の累計の開示と今回の開示の間にあり、EPS の株数がそろわない"
MANIFEST = {
    "id": "6036_Q1_20260930", "code": "60360", "period_type": "Q1", "period_end": "2026-09-30",
    "as_of": "2026-11-13T15:29:00", "announced_at": None,
    "forecast_revision": {"previous_announcement": "2026-08-14 15:30", "revisions": [], "revised": False},
}
ACTUAL = {
    "announced_at": "2026-11-13 15:30",
    "standalone": {
        "values": {"net_sales": 1000.0, "gross_profit": 400.0, "sga": 300.0, "operating_income": 100.0,
                   "ordinary_income": 105.0, "net_income": 70.0},
        "excluded": {"eps": SPLIT},
    },
    "baselines": {
        "company_forecast": {"values": None, "reason": "会社予想は通期と第 2 四半期累計だけ"},
        "prior_year": {"values": {"net_sales": 950.0, "operating_income": 90.0}, "excluded": {}},
    },
}


def _db(tmp_path: Path) -> tuple[sqlite3.Connection, str]:
    con = fdb.open_db(tmp_path / "forecast" / "forecasts.db")
    return con, fdb.put_target(con, MANIFEST, "pack0")


def _run(con: sqlite3.Connection, tid: str, cond: str, log: Path | None = LOG) -> str:
    run_id = fdb.start_run(con, tid, condition=cond, vendor="claude", model="sonnet", prompt=f"prompt {cond}")
    fdb.add_read(con, run_id, tool="earnings_detail", kind="financials", ref_id="6036", sub_ref=None,
                 args={"code": "6036"}, result_chars=31, is_error=False)
    fdb.add_read(con, run_id, tool="briefing_page", kind="briefing", ref_id="140120260814512345", sub_ref="5",
                 args={"doc_id": "140120260814512345", "page": 5}, result_chars=24, is_error=False)
    fdb.add_read(con, run_id, tool="corpus_read", kind="corpus", ref_id="S100ABCD", sub_ref="事業等のリスク",
                 args={"doc_id": "S100ABCD", "section": "事業等のリスク"}, result_chars=0, is_error=True)
    if log is not None:
        fdb.finish_run(con, run_id, log)
    return run_id


def _variant(tmp_path: Path, name: str, old: str, new: str) -> Path:
    text = LOG.read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / name
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path


def _dump(con: sqlite3.Connection) -> list[tuple]:
    return [tuple(r) for r in con.execute("SELECT * FROM forecast_scores ORDER BY run_id, metric")]


def test_conditions_and_repeats_accumulate_with_thinking_tokens_and_reads(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    runs = [_run(con, tid, cond) for cond in ("A", "B") for _ in range(2)]

    rows = con.execute("SELECT * FROM forecast_runs WHERE target_id = ? ORDER BY condition, started_at", (tid,)).fetchall()
    assert len(rows) == 4 and len(set(runs)) == 4
    assert sorted(r["condition"] for r in rows) == ["A", "A", "B", "B"]
    for r in rows:
        assert r["status"] == "done" and r["error"] is None
        assert r["model"] == "claude-sonnet-5-5" and r["vendor"] == "claude"
        assert r["thinking"] == "まず前年同期の単独を見る。\n\n説明資料の 5 ページに販管費の計画がある。"
        assert (r["input_tokens"], r["cache_creation_tokens"], r["cache_read_tokens"], r["output_tokens"]) == (25, 9000, 41000, 370)
        assert r["reasoning_tokens"] == 120
        assert (r["cost_usd"], r["duration_s"], r["num_turns"], r["denials"]) == (0.21345, 84, 3, 1)
        assert r["pack_sha256"] == "pack0" and r["finished_at"] >= r["started_at"]
        rationale = json.loads(r["rationale_json"])
        assert sorted(rationale) == ["key_assumptions", "rationale", "risks"]
        assert rationale["key_assumptions"] == ["9 月も 7・8 月と同じ伸び"]
    prompts = {r["condition"]: r["prompt_sha256"] for r in rows}
    assert prompts["A"] != prompts["B"]

    reads = con.execute(
        "SELECT seq, tool, kind, json_extract(args_json, '$.doc_id'), json_extract(args_json, '$.section'), "
        "json_extract(args_json, '$.page'), is_error FROM forecast_reads WHERE run_id = ? ORDER BY seq", (runs[2],),
    ).fetchall()
    assert [tuple(r) for r in reads] == [
        (1, "earnings_detail", "financials", None, None, None, 0),
        (2, "briefing_page", "briefing", "140120260814512345", None, 5, 0),
        (3, "corpus_read", "corpus", "S100ABCD", "事業等のリスク", None, 1),
    ]
    preds = dict(con.execute("SELECT metric, pred_value FROM forecast_scores WHERE run_id = ?", (runs[0],)).fetchall())
    assert preds == {"net_sales": 1050, "gross_profit": 420, "sga": 310, "operating_income": 110,
                     "ordinary_income": 112, "net_income": 77.5, "eps": 25.3}


BAD_COMMA = (r'\"eps\": 25.3\n }', r'\"eps\": 25.3,\n }')


def test_a_broken_json_is_named_and_a_retried_log_is_read_as_one_run(tmp_path: Path) -> None:
    bad = _variant(tmp_path, "bad.jsonl", *BAD_COMMA)
    problem = fdb.json_problem(bad)
    assert problem is not None and problem.startswith("JSON の文法の誤り")
    assert fdb.json_problem(LOG) is None
    assert fdb.json_problem(_variant(tmp_path, "err.jsonl", '"is_error": false', '"is_error": true')) is None

    retried = tmp_path / "retried.jsonl"
    retried.write_bytes(bad.read_bytes() + LOG.read_bytes())
    assert fdb.json_problem(retried) is None
    r = fdb.parse_run(retried)
    one = fdb.parse_run(LOG)
    assert r["forecast"]["forecast"]["net_sales"] == 1050
    assert r["usage"]["output_tokens"] == 2 * one["usage"]["output_tokens"]
    assert r["turns"] == 2 * one["turns"] and r["cost_usd"] == 2 * one["cost_usd"]

    con, tid = _db(tmp_path)
    run_id = _run(con, tid, "A", retried)
    row = con.execute("SELECT status, num_turns FROM forecast_runs WHERE run_id = ?", (run_id,)).fetchone()
    assert tuple(row) == ("done", 6)


def test_a_null_item_is_not_a_prediction_and_the_run_is_still_done(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    run_id = _run(con, tid, "A", _variant(tmp_path, "null.jsonl", r'\"gross_profit\": 420', r'\"gross_profit\": null'))

    assert con.execute("SELECT status FROM forecast_runs WHERE run_id = ?", (run_id,)).fetchone()[0] == "done"
    preds = dict(con.execute("SELECT metric, pred_value FROM forecast_scores WHERE run_id = ?", (run_id,)).fetchall())
    assert "gross_profit" not in preds and preds["operating_income"] == 110 and len(preds) == 6

    fdb.score(con, tid, ACTUAL)
    row = con.execute("SELECT pred_value, actual_value, error_pct, margin_error_pp FROM forecast_scores "
                      "WHERE run_id = ? AND metric = 'gross_profit'", (run_id,)).fetchone()
    assert tuple(row) == (None, 400, None, None)


def test_target_keeps_as_of_apart_and_pack_hash_tracks_the_target_not_the_answer(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    later = fdb.put_target(con, {**MANIFEST, "as_of": "2026-11-12T09:00:00"}, "pack1")
    assert tid == "6036_Q1_20260930_20261113T1529" and later != tid
    assert con.execute("SELECT as_of FROM forecast_targets WHERE target_id = ?", (tid,)).fetchone()[0] == "2026-11-13 15:29:00"

    first = fdb.pack_sha256(MANIFEST)
    assert fdb.pack_sha256(dict(reversed(MANIFEST.items()))) == first
    assert fdb.pack_sha256({**MANIFEST, "announced_at": "2026-11-13 15:30"}) == first
    assert fdb.pack_sha256({**MANIFEST, "as_of": "2026-11-12T09:00:00"}) != first
    revised = {**MANIFEST["forecast_revision"], "revised": True}
    assert fdb.pack_sha256({**MANIFEST, "forecast_revision": revised}) != first


def test_crash_ends_failed_and_unfinished_run_stays_running(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    lines = LOG.read_text(encoding="utf-8").splitlines(keepends=True)
    crashed = tmp_path / "crashed.jsonl"
    crashed.write_text("".join(lines[:-1]) + '{"type": "assistant", "message": {"con', encoding="utf-8")
    failed = _run(con, tid, "A", crashed)
    running = _run(con, tid, "B", log=None)
    missing = _run(con, tid, "C", tmp_path / "nothing.jsonl")
    timed_out = _run(con, tid, "D")
    fdb.finish_run(con, timed_out, LOG, error="timeout 1800s")

    rows = {r["run_id"]: r for r in con.execute("SELECT * FROM forecast_runs")}
    assert rows[failed]["status"] == "failed" and "result" in rows[failed]["error"]
    assert rows[failed]["thinking"].startswith("まず前年同期") and rows[failed]["cost_usd"] is None
    assert rows[running]["status"] == "running" and rows[running]["finished_at"] is None
    assert rows[missing]["status"] == "failed" and rows[missing]["error"] == "実行ログが無い"
    assert rows[timed_out]["status"] == "failed" and rows[timed_out]["error"] == "timeout 1800s"


def test_score_fills_actuals_only_after_announcement_and_is_repeatable(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    done = _run(con, tid, "A")
    crashed = _run(con, tid, "B", _variant(tmp_path, "crash.jsonl", '"type": "result"', '"type": "partial"'))
    running = _run(con, tid, "C", log=None)

    assert fdb.score(con, tid, None) == 0
    assert con.execute("SELECT COUNT(*) FROM forecast_scores WHERE actual_value IS NOT NULL OR error_pct IS NOT NULL "
                       "OR excluded_reason IS NOT NULL OR prior_year_base IS NOT NULL").fetchone()[0] == 0
    assert con.execute("SELECT announced_at FROM forecast_targets").fetchone()[0] is None

    assert fdb.score(con, tid, ACTUAL) == 2
    first = _dump(con)
    assert fdb.score(con, tid, ACTUAL) == 2
    assert _dump(con) == first

    got = {r["metric"]: tuple(r)[2:] for r in con.execute(
        "SELECT run_id, metric, pred_value, actual_value, excluded_reason, guidance_base, prior_year_base, error_pct, "
        "margin_error_pp, seasonal_scale FROM forecast_scores WHERE run_id = ?", (done,))}
    assert got == {
        "net_sales": (1050, 1000, None, None, 950, 5.0, None, None),
        "gross_profit": (420, 400, None, None, None, 5.0, 2.0, None),
        "sga": (310, 300, None, None, None, 3.3, 1.0, None),
        "operating_income": (110, 100, None, None, 90, 10.0, 1.0, None),
        "ordinary_income": (112, 105, None, None, None, 6.7, 0.7, None),
        "net_income": (77.5, 70, None, None, None, 10.7, 0.75, None),
        "eps": (25.3, None, SPLIT, None, None, None, None, None),
    }
    missed = {r["metric"]: (r["pred_value"], r["actual_value"]) for r in
              con.execute("SELECT * FROM forecast_scores WHERE run_id = ?", (crashed,))}
    assert missed["operating_income"] == (None, 100) and missed["eps"] == (None, None) and len(missed) == 7
    assert con.execute("SELECT COUNT(*) FROM forecast_scores WHERE run_id = ?", (running,)).fetchone()[0] == 0
    assert con.execute("SELECT announced_at FROM forecast_targets").fetchone()[0] == "2026-11-13 15:30:00"

    fdb.score(con, tid, _scaled({"net_sales": 40.0, "eps": 2.0}))
    scales = dict(con.execute("SELECT metric, seasonal_scale FROM forecast_scores WHERE run_id = ?", (done,)).fetchall())
    assert scales == {"net_sales": 40.0, "gross_profit": None, "sga": None, "operating_income": None,
                      "ordinary_income": None, "net_income": None, "eps": 2.0}


def _scaled(values: dict) -> dict:
    return {**ACTUAL, "baselines": {**ACTUAL["baselines"], "seasonal_scale": {"values": values, "pairs": {}, "excluded": {}}}}


def test_report_counts_a_target_once_however_often_it_was_run_and_works_without_a_denominator(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    _run(con, tid, "A")
    _run(con, tid, "A", _variant(tmp_path, "a2.jsonl", 'operating_income\\": 110', 'operating_income\\": 130'))
    _run(con, tid, "B", _variant(tmp_path, "b.jsonl", '"total_cost_usd": 0.21345', '"total_cost_usd": 0.5'))
    _run(con, tid, "B", _variant(tmp_path, "b2.jsonl", '"type": "result"', '"type": "partial"'))
    fdb.score(con, tid, ACTUAL)

    text = fdb.report(con)
    medians = text.split("## 基準線との対の比較")[0]
    assert "| claude | claude-sonnet-5-5 | A | なし | 記録前 | 営業利益 | 1 | 20.0% | 2.0pt | − | − | 10.0% |" in medians
    assert "| claude | claude-sonnet-5-5 | A | なし | 記録前 | 純利益 | 1 | 10.7% | 0.75pt | − | − | − |" in medians
    assert "| claude | claude-sonnet-5-5 | B | なし | 記録前 | 営業利益 | 1 | 10.0% | 1.0pt | − | − | 10.0% |" in medians
    assert "| claude | claude-sonnet-5-5 | A | なし | 記録前 | 売上高 | 1 | 5.0% | − | − | − | 5.0% |" in medians
    assert "EPS" not in medians
    paired_rows = text.split("## 基準線との対の比較")[1].split("## 版どうしの比較")[0]
    assert "| claude | claude-sonnet-5-5 | A | なし | 記録前 | 営業利益 | 前年同期 | 0 | 0 | 0 | 0 | 0 | − | − | 1 |" in paired_rows
    assert "会社予想" not in paired_rows.split("|---|")[-1]
    assert "2 つの版の両方で回した決算が無い" in text
    assert "| claude | claude-sonnet-5-5 | A | 2 | 0 | 50,395 | 120 | 0.4269 | 0.2135 |" in text
    assert "| claude | claude-sonnet-5-5 | B | 1 | 1 | 50,395 | 120 | 0.5 | 0.5 |" in text
    assert "| briefing | 4 | 4 |" in text and "| corpus | 4 | 4 |" in text


def test_report_compares_llm_with_baselines_and_versions_on_the_same_targets(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    other = fdb.put_target(con, {**MANIFEST, "as_of": "2026-11-12T09:00:00"}, "pack1")
    for target in (tid, other):
        run = fdb.start_run(con, target, condition="mcp", vendor="claude", model=None, prompt="p", template="旧")
        fdb.finish_run(con, run, LOG)
    run = fdb.start_run(con, tid, condition="mcp", vendor="claude", model=None, prompt="p", template="新")
    con.execute("UPDATE forecast_runs SET started_at = '2999-01-01 00:00:00' WHERE run_id = ?", (run,))
    fdb.finish_run(con, run, _variant(tmp_path, "new.jsonl", 'operating_income\\": 110', 'operating_income\\": 95'))
    for target in (tid, other):
        fdb.score(con, target, _scaled({"net_sales": 40.0, "operating_income": 20.0}))

    text = fdb.report(con)
    old, new = (hashlib.sha256(t.encode()).hexdigest()[:7] for t in ("旧", "新"))
    paired_rows = text.split("## 基準線との対の比較")[1].split("## 版どうしの比較")[0]
    assert f"| claude | claude-sonnet-5-5 | mcp | なし | {old} | 営業利益 | 前年同期 | 2 | 1 | 0 | 0 | 2 | 0.00 | − | 0 |" in paired_rows
    assert f"| claude | claude-sonnet-5-5 | mcp | なし | {new} | 営業利益 | 前年同期 | 1 | 1 | 1 | 0 | 0 | -0.25 | − | 0 |" in paired_rows
    versions = text.split("## 版どうしの比較")[1].split("## 費用")[0]
    assert f"| claude | claude-sonnet-5-5 | mcp | 営業利益 | {new} | {old} | 1 | 1 | 1 | 0 | 0 | -0.25 | − | 0 |" in versions
    assert f"| claude | claude-sonnet-5-5 | mcp | 売上高 | {new} | {old} | 1 | 1 | 0 | 0 | 1 | 0.00 | − | 0 |" in versions


def test_paired_counts_wins_and_losses_and_takes_the_median_difference() -> None:
    got = fdb.paired({"t1": ("A", 1.0, 2.0), "t2": ("A", 3.0, 1.0), "t3": ("B", 0.5, 0.5), "t4": ("C", 0.2, 1.2)})
    assert (got["n"], got["companies"], got["wins"], got["losses"], got["ties"]) == (4, 3, 2, 1, 1)
    assert got["median"] == -0.5
    assert got["interval"] is None


def _companies(n: int, diff) -> dict:
    return {f"t{i}{j}": (f"c{i}", 1.0 + diff(i, j), 1.0) for i in range(n) for j in range(2)}


def test_paired_interval_is_repeatable_and_needs_five_companies() -> None:
    mixed = _companies(6, lambda i, j: (i - 3) * 0.1 + j * 0.05)
    first = fdb.paired(mixed)["interval"]
    assert first is not None and first == fdb.paired(dict(reversed(mixed.items())))["interval"]
    assert first[0] < 0 < first[1]
    assert fdb.paired(_companies(4, lambda i, j: (i - 2) * 0.1))["interval"] is None


def test_paired_interval_stays_below_zero_when_a_beats_b_on_every_target() -> None:
    low, high = fdb.paired(_companies(7, lambda i, j: -0.1 - 0.05 * i - 0.01 * j))["interval"]
    assert low <= high < 0


def test_open_db_lets_an_older_ledger_take_web_reads_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "forecast" / "forecasts.db"
    path.parent.mkdir()
    old = sqlite3.connect(path)
    old.executescript(fdb.SCHEMA.replace("'web', ", ""))
    old.close()
    con, tid = _db(tmp_path)
    run_id = _run(con, tid, "mcp", log=None)
    other = fdb.open_db(path)
    assert fdb.add_read(other, run_id, tool="WebSearch", kind="web", ref_id=None, sub_ref=None,
                        args={"query": "q"}, result_chars=5, is_error=False) == 4
    assert [r[0] for r in con.execute("SELECT kind FROM forecast_reads ORDER BY seq")] == ["financials", "briefing", "corpus", "web"]


def test_open_db_adds_the_new_columns_to_an_older_ledger_and_leaves_old_runs_unrecorded(tmp_path: Path) -> None:
    path = tmp_path / "forecast" / "forecasts.db"
    path.parent.mkdir()
    old = sqlite3.connect(path)
    old.executescript(fdb.SCHEMA.replace(",\n    template_sha256 TEXT", "").replace("\n    seasonal_scale REAL,", ""))
    assert "template_sha256" not in {r[1] for r in old.execute("PRAGMA table_info(forecast_runs)")}
    assert "seasonal_scale" not in {r[1] for r in old.execute("PRAGMA table_info(forecast_scores)")}
    old.execute("INSERT INTO forecast_targets VALUES ('t0', '60360', 'Q1', '2026-09-30', '2026-11-13 15:29:00', NULL, 0, 'p')")
    old.execute("INSERT INTO forecast_runs (run_id, target_id, condition, vendor, prompt_sha256, pack_sha256, status, started_at) "
                "VALUES ('old', 't0', 'mcp', 'claude', 'x', 'p', 'done', '2026-11-01 00:00:00')")
    old.commit()
    old.close()
    con = fdb.open_db(path)
    new_run = fdb.start_run(con, "t0", condition="mcp", vendor="claude", model=None, prompt="p", template="ひな形")
    got = dict(con.execute("SELECT run_id, template_sha256 FROM forecast_runs").fetchall())
    assert got == {"old": None, new_run: hashlib.sha256("ひな形".encode()).hexdigest()}
    fdb.finish_run(con, new_run, LOG)
    fdb.score(con, "t0", _scaled({"net_sales": 40.0}))
    assert con.execute("SELECT seasonal_scale FROM forecast_scores WHERE metric = 'net_sales'").fetchone()[0] == 40.0


def test_add_read_numbers_reads_in_call_order_across_connections(tmp_path: Path) -> None:
    con, tid = _db(tmp_path)
    other = fdb.open_db(tmp_path / "forecast" / "forecasts.db")
    run_id = fdb.start_run(con, tid, condition="A", vendor="claude", model=None, prompt="p")

    def read(c: sqlite3.Connection, n: int) -> int:
        return fdb.add_read(c, run_id, tool="monthly_get", kind="monthly", ref_id=None, sub_ref=str(n),
                            args={"n": n}, result_chars=n, is_error=False)

    assert [read(con if n % 2 else other, n) for n in range(1, 7)] == [1, 2, 3, 4, 5, 6]

    def worker(n: int) -> None:
        c = fdb.open_db(tmp_path / "forecast" / "forecasts.db")
        for i in range(20):
            read(c, 100 * n + i)
        c.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2, 3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    seqs = [r[0] for r in con.execute("SELECT seq FROM forecast_reads WHERE run_id = ? ORDER BY seq", (run_id,))]
    assert seqs == list(range(1, 67))
    order = [json.loads(r[0])["n"] for r in con.execute(
        "SELECT args_json FROM forecast_reads WHERE run_id = ? AND result_chars >= 100 AND result_chars < 200 ORDER BY seq", (run_id,))]
    assert order == list(range(100, 120))
