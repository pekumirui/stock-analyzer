from __future__ import annotations

import hashlib
import itertools
import json
import math
import random
import re
import sqlite3
import uuid
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

DEFAULT_PATH = Path("data/forecast/forecasts.db")
METRICS = ("net_sales", "gross_profit", "sga", "operating_income", "ordinary_income", "net_income", "eps")
MARGIN_METRICS = ("gross_profit", "sga", "operating_income", "ordinary_income", "net_income")
LABELS = {"net_sales": "売上高", "gross_profit": "粗利", "sga": "販管費", "operating_income": "営業利益",
          "ordinary_income": "経常利益", "net_income": "純利益", "eps": "EPS(円)"}
KINDS = ("financials", "monthly", "corpus", "briefing", "web", "other")
RATIONALE_KEYS = ("rationale", "key_assumptions", "risks")
ANSWER_KEYS = ("announced_at",)
ALLOWED_TOOLS = ("mcp__pit__",)
ADDED_COLUMNS = (("forecast_runs", "template_sha256", "TEXT"), ("forecast_scores", "seasonal_scale", "REAL"))
WEB_TOOLS = ("WebSearch", "WebFetch")
BASELINES = (("guidance_base", "会社予想"), ("prior_year_base", "前年同期"))
UNRECORDED = "記録前"
BOOTSTRAP = 2000
BOOTSTRAP_SEED = 758
MIN_COMPANIES = 5
JST = timezone(timedelta(hours=9))
STAMP = "%Y-%m-%d %H:%M:%S"

KIND_CHECK = "CHECK (kind IN (" + ", ".join(f"'{k}'" for k in KINDS) + "))"
READS = f"""CREATE TABLE IF NOT EXISTS forecast_reads (
    run_id TEXT NOT NULL REFERENCES forecast_runs(run_id),
    seq INTEGER NOT NULL,
    tool TEXT NOT NULL,
    kind TEXT NOT NULL {KIND_CHECK},
    ref_id TEXT,
    sub_ref TEXT,
    args_json TEXT NOT NULL,
    result_chars INTEGER,
    is_error INTEGER NOT NULL,
    PRIMARY KEY (run_id, seq)
);"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS forecast_targets (
    target_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    period_type TEXT NOT NULL,
    period_end TEXT NOT NULL,
    as_of TEXT NOT NULL,
    announced_at TEXT,
    has_pre_revision INTEGER NOT NULL,
    pack_sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forecast_runs (
    run_id TEXT PRIMARY KEY,
    target_id TEXT NOT NULL REFERENCES forecast_targets(target_id),
    condition TEXT NOT NULL,
    vendor TEXT NOT NULL,
    model TEXT,
    prompt_sha256 TEXT NOT NULL,
    pack_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    error TEXT,
    input_tokens INTEGER,
    cache_creation_tokens INTEGER,
    cache_read_tokens INTEGER,
    output_tokens INTEGER,
    reasoning_tokens INTEGER,
    cost_usd REAL,
    duration_s REAL,
    num_turns INTEGER,
    denials INTEGER,
    thinking TEXT,
    rationale_json TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    template_sha256 TEXT
);
CREATE INDEX IF NOT EXISTS forecast_runs_target ON forecast_runs(target_id);
{READS}
CREATE TABLE IF NOT EXISTS forecast_scores (
    run_id TEXT NOT NULL REFERENCES forecast_runs(run_id),
    metric TEXT NOT NULL CHECK (metric IN ({", ".join(f"'{m}'" for m in METRICS)})),
    pred_value REAL,
    actual_value REAL,
    excluded_reason TEXT,
    guidance_base REAL,
    prior_year_base REAL,
    error_pct REAL,
    margin_error_pp REAL,
    seasonal_scale REAL,
    PRIMARY KEY (run_id, metric)
);
"""


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    if KIND_CHECK not in con.execute("SELECT sql FROM sqlite_master WHERE name = 'forecast_reads'").fetchone()[0]:
        with _write(con):
            con.execute("ALTER TABLE forecast_reads RENAME TO forecast_reads_old")
            con.execute(READS)
            con.execute("INSERT INTO forecast_reads SELECT * FROM forecast_reads_old")
            con.execute("DROP TABLE forecast_reads_old")
    for table, column, kind in ADDED_COLUMNS:
        if column not in _columns(con, table):
            with _write(con):
                if column not in _columns(con, table):
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    return con


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}


@contextmanager
def _write(con: sqlite3.Connection) -> Iterator[None]:
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def _now() -> str:
    return datetime.now(JST).strftime(STAMP)


def _stamp(raw: str | None) -> str | None:
    return datetime.fromisoformat(raw).strftime(STAMP) if raw else None


def pack_sha256(manifest: dict) -> str:
    target = {k: v for k, v in manifest.items() if k not in ANSWER_KEYS}
    return hashlib.sha256(json.dumps(target, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def target_id(manifest: dict) -> str:
    return f"{manifest['id']}_{datetime.fromisoformat(manifest['as_of']):%Y%m%dT%H%M}"


def put_target(con: sqlite3.Connection, manifest: dict, pack_sha256: str) -> str:
    tid = target_id(manifest)
    con.execute(
        "INSERT INTO forecast_targets VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (target_id) DO UPDATE SET "
        "announced_at = COALESCE(excluded.announced_at, announced_at), "
        "has_pre_revision = excluded.has_pre_revision, pack_sha256 = excluded.pack_sha256",
        (tid, manifest["code"], manifest["period_type"], manifest["period_end"], _stamp(manifest["as_of"]),
         _stamp(manifest.get("announced_at")), int(manifest["forecast_revision"]["revised"]), pack_sha256),
    )
    return tid


def start_run(con: sqlite3.Connection, target_id: str, *, condition: str, vendor: str, model: str | None, prompt: str,
              template: str | None = None) -> str:
    run_id = uuid.uuid4().hex
    cur = con.execute(
        "INSERT INTO forecast_runs (run_id, target_id, condition, vendor, model, prompt_sha256, pack_sha256, status, "
        "started_at, template_sha256) "
        "SELECT ?, target_id, ?, ?, ?, ?, pack_sha256, 'running', ?, ? FROM forecast_targets WHERE target_id = ?",
        (run_id, condition, vendor, model, _sha256(prompt), _now(), template and _sha256(template), target_id),
    )
    if cur.rowcount != 1:
        raise KeyError(f"forecast_targets に {target_id} が無い。put_target を先に")
    return run_id


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def run_condition(con: sqlite3.Connection, run_id: str) -> str | None:
    row = con.execute("SELECT condition FROM forecast_runs WHERE run_id = ?", (run_id,)).fetchone()
    return row[0] if row else None


def running_as_of(con: sqlite3.Connection, run_id: str) -> str:
    row = con.execute(
        "SELECT t.as_of FROM forecast_runs r JOIN forecast_targets t USING (target_id) WHERE r.run_id = ? AND r.status = 'running'",
        (run_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"running の実行 {run_id} が無い")
    return row[0]


def run_target(con: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    row = con.execute(
        "SELECT t.*, r.condition FROM forecast_runs r JOIN forecast_targets t USING (target_id) WHERE r.run_id = ?", (run_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"forecast_runs に {run_id} が無い")
    return row


def _loads(line: str) -> dict | None:
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None


def _pct(pred: float | None, actual: float) -> float | None:
    return round((pred - actual) / abs(actual) * 100, 1) if isinstance(pred, (int, float)) else None


def _thinking_tokens(u: dict) -> int | None:
    for v in (u.get("reasoning_tokens"), u.get("thinking_tokens"), (u.get("output_tokens_details") or {}).get("thinking_tokens")):
        if v is not None:
            return v
    return None


def _chars(content: object) -> int:
    if isinstance(content, list):
        return sum(len(c.get("text") or "") for c in content if isinstance(c, dict))
    return len(content or "") if isinstance(content, str) else 0


def _json_blocks(text: str) -> list[str]:
    return re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)


def _sum(values: list) -> int | float | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def parse_run(path: Path) -> dict:
    events = [e for line in path.read_text().splitlines() if line.strip().startswith("{") and (e := _loads(line)) is not None]
    finals = [e for e in events if e.get("type") == "result"]
    result = finals[-1] if finals else {}
    forecast: dict = {}
    for raw in reversed([b for r in finals for b in _json_blocks(r.get("result") or "")]):
        obj = _loads(raw)
        if isinstance(obj, dict) and isinstance(obj.get("forecast"), dict):
            forecast = obj
            break
    content = [c for e in events if e.get("type") == "assistant" for c in e["message"].get("content", [])]
    results = {c.get("tool_use_id"): c for e in events if e.get("type") == "user"
               and isinstance(e["message"].get("content"), list)
               for c in e["message"]["content"] if c.get("type") == "tool_result"}
    usages = [r.get("usage") or {} for r in finals]
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    return {
        "model": ",".join(sorted({m for r in finals for m in r.get("modelUsage") or {}}) or [init.get("model") or "?"]),
        "forecast": forecast,
        "usage": {k: _sum([u.get(k) for u in usages])
                  for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")},
        "reasoning_tokens": _sum([_thinking_tokens(u) for u in usages]),
        "turns": _sum([r.get("num_turns") for r in finals]),
        "duration_s": round(sum(r.get("duration_ms") or 0 for r in finals) / 1000),
        "tool_names": sorted({c["name"] for c in content if c.get("type") == "tool_use"}),
        "denials": [d for r in finals for d in r.get("permission_denials") or []],
        "web_reads": [(c, results.get(c.get("id")) or {}) for c in content
                      if c.get("type") == "tool_use" and c.get("name") in WEB_TOOLS],
        "thinking": "\n\n".join(c["thinking"] for c in content if c.get("type") == "thinking" and c.get("thinking")),
        "has_result": bool(result),
        "is_error": bool(result.get("is_error")),
        "cost_usd": _sum([r.get("total_cost_usd") for r in finals]),
    }


def json_problem(path: Path) -> str | None:
    r = parse_run(path)
    if not r["has_result"] or r["is_error"] or r["forecast"]:
        return None
    events = [e for line in path.read_text().splitlines() if line.strip().startswith("{") and (e := _loads(line)) is not None]
    text = next(e for e in reversed(events) if e.get("type") == "result").get("result") or ""
    blocks = _json_blocks(text)
    if not blocks:
        return "```json のコードブロックが無い"
    try:
        json.loads(blocks[-1])
    except json.JSONDecodeError as e:
        return f"JSON の文法の誤り: {e.msg}（JSON の {e.lineno} 行目 {e.colno} 文字目）"
    return '"forecast" の項目が無い'


def finish_run(con: sqlite3.Connection, run_id: str, log: Path | None, *, error: str | None = None,
               allowed_tools: tuple[str, ...] = ALLOWED_TOOLS) -> None:
    if log is None or not log.is_file():
        with _write(con):
            _finish(con, run_id, {"status": "failed", "error": error or "実行ログが無い", "finished_at": _now()})
        return
    r = parse_run(log)
    fc = r["forecast"]
    outside = [name for name in r["tool_names"] if not name.startswith(allowed_tools)]
    reason = error or (
        f"{' / '.join(allowed_tools)} 以外のツールを呼んだ: {', '.join(outside)}" if outside
        else "result イベントが無い（途中で止まった）" if not r["has_result"]
        else "result が is_error" if r["is_error"]
        else "予想の JSON が無い" if not isinstance(fc.get("forecast"), dict)
        else None
    )
    u = r["usage"]
    cols = {
        "status": "failed" if reason else "done",
        "error": reason,
        "input_tokens": u["input_tokens"],
        "cache_creation_tokens": u["cache_creation_input_tokens"],
        "cache_read_tokens": u["cache_read_input_tokens"],
        "output_tokens": u["output_tokens"],
        "reasoning_tokens": r["reasoning_tokens"],
        "cost_usd": r["cost_usd"],
        "duration_s": r["duration_s"] if r["has_result"] else None,
        "num_turns": r["turns"],
        "denials": len(r["denials"]) if r["has_result"] else None,
        "thinking": r["thinking"] or None,
        "rationale_json": json.dumps({k: fc.get(k) for k in RATIONALE_KEYS}, ensure_ascii=False) if fc else None,
        "finished_at": _now(),
    }
    if r["model"] != "?":
        cols["model"] = r["model"]
    preds = {m: v for m, v in (fc.get("forecast") or {}).items() if m in METRICS and _number(v)}
    with _write(con):
        _finish(con, run_id, cols)
        con.execute("DELETE FROM forecast_reads WHERE run_id = ? AND kind = 'web'", (run_id,))
        for use, res in r["web_reads"]:
            args = use.get("input") or {}
            _insert_read(con, run_id, tool=use["name"], kind="web", ref_id=args.get("url") if use["name"] == "WebFetch" else None,
                         sub_ref=None, args=args, result_chars=_chars(res.get("content")), is_error=bool(res.get("is_error")))
        for m, v in preds.items():
            con.execute(
                "INSERT INTO forecast_scores (run_id, metric, pred_value) VALUES (?, ?, ?) "
                "ON CONFLICT (run_id, metric) DO UPDATE SET pred_value = excluded.pred_value",
                (run_id, m, v),
            )


def _finish(con: sqlite3.Connection, run_id: str, cols: dict) -> None:
    cur = con.execute(f"UPDATE forecast_runs SET {', '.join(f'{k} = ?' for k in cols)} WHERE run_id = ?",
                      (*cols.values(), run_id))
    if cur.rowcount != 1:
        raise KeyError(f"forecast_runs に {run_id} が無い")


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def add_read(con: sqlite3.Connection, run_id: str, *, tool: str, kind: str, ref_id: str | None, sub_ref: str | None,
             args: dict, result_chars: int, is_error: bool) -> int:
    with _write(con):
        return _insert_read(con, run_id, tool=tool, kind=kind, ref_id=ref_id, sub_ref=sub_ref, args=args,
                            result_chars=result_chars, is_error=is_error)


def _insert_read(con: sqlite3.Connection, run_id: str, *, tool: str, kind: str, ref_id: str | None, sub_ref: str | None,
                 args: dict, result_chars: int, is_error: bool) -> int:
    seq = con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM forecast_reads WHERE run_id = ?", (run_id,)).fetchone()[0]
    con.execute(
        "INSERT INTO forecast_reads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, seq, tool, kind, ref_id, sub_ref, json.dumps(args, ensure_ascii=False, sort_keys=True),
         result_chars, int(is_error)),
    )
    return seq


def score(con: sqlite3.Connection, target_id: str, actual: dict | None) -> int:
    if actual is None:
        return 0
    truth = actual["standalone"]["values"]
    excluded = actual["standalone"]["excluded"]
    guidance = actual["baselines"]["company_forecast"].get("values") or {}
    prior = actual["baselines"]["prior_year"].get("values") or {}
    scale = (actual["baselines"].get("seasonal_scale") or {}).get("values") or {}
    sales = truth.get("net_sales")
    with _write(con):
        con.execute("UPDATE forecast_targets SET announced_at = ? WHERE target_id = ?",
                    (_stamp(actual["announced_at"]), target_id))
        runs = [r[0] for r in con.execute(
            "SELECT run_id FROM forecast_runs WHERE target_id = ? AND status != 'running' ORDER BY run_id", (target_id,))]
        for run_id in runs:
            preds = dict(con.execute(
                "SELECT metric, pred_value FROM forecast_scores WHERE run_id = ? AND pred_value IS NOT NULL", (run_id,)))
            metrics = [m for m in METRICS if m in preds or m in truth or m in excluded]
            for m in metrics:
                pred, act = preds.get(m), truth.get(m)
                margin = (round((pred - act) / sales * 100, 2)
                          if m in MARGIN_METRICS and pred is not None and act is not None and sales else None)
                con.execute(
                    "INSERT INTO forecast_scores (run_id, metric, pred_value, actual_value, excluded_reason, guidance_base, "
                    "prior_year_base, error_pct, margin_error_pp, seasonal_scale) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (run_id, metric) DO UPDATE SET "
                    "actual_value = excluded.actual_value, excluded_reason = excluded.excluded_reason, "
                    "guidance_base = excluded.guidance_base, prior_year_base = excluded.prior_year_base, "
                    "error_pct = excluded.error_pct, margin_error_pp = excluded.margin_error_pp, "
                    "seasonal_scale = excluded.seasonal_scale",
                    (run_id, m, pred, act, excluded.get(m), guidance.get(m), prior.get(m),
                     _pct(pred, act) if act else None, margin, scale.get(m)),
                )
            con.execute(
                f"DELETE FROM forecast_scores WHERE run_id = ? AND pred_value IS NULL "
                f"AND metric NOT IN ({', '.join('?' * len(metrics))})",
                (run_id, *metrics),
            )
    return len(runs)


def _base_err(base: float | None, actual: float | None) -> float | None:
    if base is None or not actual:
        return None
    err = _pct(base, actual)
    return None if err is None else abs(err)


def paired(obs: Mapping[str, tuple[str, float, float]]) -> dict:
    diffs = {tid: a - b for tid, (_, a, b) in obs.items()}
    by_code: dict[str, list[float]] = defaultdict(list)
    for tid, (code, _, _) in obs.items():
        by_code[code].append(diffs[tid])
    out = {
        "n": len(diffs), "companies": len(by_code),
        "wins": sum(d < 0 for d in diffs.values()), "losses": sum(d > 0 for d in diffs.values()),
        "ties": sum(d == 0 for d in diffs.values()),
        "median": median(diffs.values()) if diffs else None, "interval": None,
    }
    if len(by_code) >= MIN_COMPANIES:
        rng = random.Random(BOOTSTRAP_SEED)  # nosec B311
        groups = [by_code[c] for c in sorted(by_code)]
        stats = sorted(median([d for g in rng.choices(groups, k=len(groups)) for d in g]) for _ in range(BOOTSTRAP))
        out["interval"] = (stats[int(BOOTSTRAP * 0.025)], stats[math.ceil(BOOTSTRAP * 0.975) - 1])
    return out


def _version(sha: str | None) -> str:
    return sha[:7] if sha else UNRECORDED


def _observations(con: sqlite3.Connection) -> tuple[dict[tuple, dict[str, dict]], dict[tuple, str]]:
    rows: dict[tuple, dict[str, list[sqlite3.Row]]] = defaultdict(lambda: defaultdict(list))
    first: dict[tuple, str] = {}
    for r in con.execute(
        "SELECT r.vendor, r.model, r.condition, r.template_sha256, r.started_at, t.has_pre_revision, t.target_id, t.code, "
        "s.metric, s.pred_value, s.actual_value, s.guidance_base, s.prior_year_base, s.error_pct, s.margin_error_pp, "
        "s.seasonal_scale FROM forecast_scores s JOIN forecast_runs r USING (run_id) JOIN forecast_targets t USING (target_id) "
        "WHERE r.status = 'done' AND s.actual_value IS NOT NULL AND s.error_pct IS NOT NULL"
    ):
        version = _version(r["template_sha256"])
        run_key = (str(r["vendor"]), r["model"], r["condition"], version)
        first[run_key] = min(first.get(run_key, r["started_at"]), r["started_at"])
        rows[(*run_key[:3], r["has_pre_revision"], version, METRICS.index(r["metric"]))][r["target_id"]].append(r)
    return {key: {tid: _observation(runs) for tid, runs in targets.items()} for key, targets in rows.items()}, first


def _observation(runs: list[sqlite3.Row]) -> dict:
    r = runs[0]
    actual, scale = r["actual_value"], r["seasonal_scale"]
    margins = [abs(x["margin_error_pp"]) for x in runs if x["margin_error_pp"] is not None]
    return {
        "code": r["code"],
        "error_pct": sum(abs(x["error_pct"]) for x in runs) / len(runs),
        "margin": sum(margins) / len(margins) if margins else None,
        "scaled": sum(abs(x["pred_value"] - actual) for x in runs) / len(runs) / scale if scale else None,
        "base_pct": {col: _base_err(r[col], actual) for col, _ in BASELINES},
        "base_scaled": {col: abs(r[col] - actual) / scale if scale and r[col] is not None else None for col, _ in BASELINES},
        "has_base": {col: r[col] is not None for col, _ in BASELINES},
    }


def _med(values: Iterable[float | None], digits: int, unit: str = "") -> str:
    present = [v for v in values if v is not None]
    return f"{round(median(present), digits)}{unit}" if present else "−"


def _paired_cells(obs: Mapping[str, tuple[str, float, float]], dropped: int) -> str:
    got = paired(obs)
    interval = "−" if got["interval"] is None else f"{got['interval'][0]:.2f} 〜 {got['interval'][1]:.2f}"
    diff = "−" if got["median"] is None else f"{got['median']:.2f}"
    return (f"{got['n']} | {got['companies']} | {got['wins']} | {got['losses']} | {got['ties']} | {diff} | {interval} | "
            f"{dropped} |")


def _sort_key(item: tuple) -> tuple:
    return tuple(str(x) for x in item[0])


def report(con: sqlite3.Connection) -> str:
    observations, first_run = _observations(con)
    lines = [
        "## 誤差の中央値", "",
        ("誤差率は |予想 − 実績| / |実績| の %、売上高比は利益の |予想 − 実績| / 実績の売上高 の % ポイント。"
         "同じ決算を何度か回した実行は、誤差の絶対値を平均して 1 決算 1 観測にする。"
         "基準線は同じ決算の集合での会社予想（引き算）・前年同期の誤差率の中央値。done の実行で実績のある項目だけ。"),
        "",
        ("尺度化誤差は |予想 − 実績| を、その会社・その項目の前年同期差の平均（締切までの書類で直近最大 8 組）で割った値。"
         "1.0 はその会社のふだんの前年同期差と同じ大きさだけ外したということ。"), "",
        ("| ベンダー | モデル | 条件 | 事前修正 | 版 | 項目 | 決算数 | 誤差率の中央値 | 売上高比の中央値 | 尺度化誤差の中央値 "
         "| 会社予想基準線 | 前年同期基準線 |"),
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (vendor, model, cond, revised, version, i), obs in sorted(observations.items(), key=_sort_key):
        vals = list(obs.values())
        lines.append(
            f"| {vendor} | {model} | {cond} | {'あり' if revised else 'なし'} | {version} | {LABELS[METRICS[i]]} | {len(vals)} | "
            f"{_med((v['error_pct'] for v in vals), 1, '%')} | {_med((v['margin'] for v in vals), 2, 'pt')} | "
            f"{_med((v['scaled'] for v in vals), 2)} | {_med((v['base_pct']['guidance_base'] for v in vals), 1, '%')} | "
            f"{_med((v['base_pct']['prior_year_base'] for v in vals), 1, '%')} |"
        )

    lines += [
        "", "## 基準線との対の比較", "",
        ("同じ決算で LLM の尺度化誤差と基準線の尺度化誤差を比べる。差は LLM − 基準線で、負なら LLM が良い（勝ち）。"
         f"95% の幅は会社ごとにまとめて復元抽出するブートストラップ（{BOOTSTRAP} 回）で、{MIN_COMPANIES} 社未満なら出さない。"
         "幅が 0 をまたげば、差があるとは言えない。分母の無い決算は外し、その数を最後の列に出す。"), "",
        ("| ベンダー | モデル | 条件 | 事前修正 | 版 | 項目 | 基準線 | 決算数 | 会社数 | 勝ち | 負け | 引き分け "
         "| 差の中央値 | 95% の幅 | 分母なしで外した |"),
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (vendor, model, cond, revised, version, i), obs in sorted(observations.items(), key=_sort_key):
        for col, label in BASELINES:
            based = {tid: v for tid, v in obs.items() if v["has_base"][col]}
            if not based:
                continue
            pairs = {tid: (v["code"], v["scaled"], v["base_scaled"][col]) for tid, v in based.items() if v["scaled"] is not None}
            lines.append(f"| {vendor} | {model} | {cond} | {'あり' if revised else 'なし'} | {version} | {LABELS[METRICS[i]]} "
                         f"| {label} | {_paired_cells(pairs, len(based) - len(pairs))}")

    by_version: dict[tuple, dict[str, dict[str, dict]]] = defaultdict(lambda: defaultdict(dict))
    for (vendor, model, cond, _, version, i), obs in observations.items():
        by_version[(vendor, model, cond, i)][version].update(obs)
    rows = []
    for (vendor, model, cond, i), versions in sorted(by_version.items(), key=_sort_key):
        order = sorted(versions, key=lambda v: (first_run[(vendor, model, cond, v)], v))
        for older, newer in itertools.combinations(order, 2):
            common = versions[newer].keys() & versions[older].keys()
            if not common:
                continue
            pairs = {tid: (versions[newer][tid]["code"], versions[newer][tid]["scaled"], versions[older][tid]["scaled"])
                     for tid in sorted(common) if versions[newer][tid]["scaled"] is not None}
            rows.append(f"| {vendor} | {model} | {cond} | {LABELS[METRICS[i]]} | {newer} | {older} | "
                        f"{_paired_cells(pairs, len(common) - len(pairs))}")
    lines += ["", "## 版どうしの比較", ""]
    if rows:
        lines += [
            ("同じベンダー・モデル・条件で、2 つの版の両方で回した決算だけを比べる。差は 新しい版 − 古い版 の尺度化誤差で、"
             "負なら新しい版が良い（勝ち）。幅の読み方は上と同じ。"), "",
            ("| ベンダー | モデル | 条件 | 項目 | 新しい版 | 古い版 | 決算数 | 会社数 | 勝ち | 負け | 引き分け "
             "| 差の中央値 | 95% の幅 | 分母なしで外した |"),
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
            *rows,
        ]
    else:
        lines.append("2 つの版の両方で回した決算が無いので、版どうしは比べられない。")

    costs: dict[tuple, list[float]] = defaultdict(list)
    tokens: dict[tuple, list[int]] = defaultdict(list)
    reasoning: dict[tuple, list[int]] = defaultdict(list)
    counts: dict[tuple, dict[str, int]] = defaultdict(lambda: {"done": 0, "failed": 0})
    token_cols = ("input_tokens", "cache_creation_tokens", "cache_read_tokens", "output_tokens")
    for r in con.execute(
        "SELECT vendor, model, condition, status, cost_usd, input_tokens, cache_creation_tokens, "
        "cache_read_tokens, output_tokens, reasoning_tokens FROM forecast_runs WHERE status != 'running'"
    ):
        key = (str(r["vendor"]), str(r["model"]), r["condition"])
        counts[key][r["status"]] += 1
        if r["cost_usd"] is not None:
            costs[key].append(r["cost_usd"])
        if any(r[c] is not None for c in token_cols):
            tokens[key].append(sum(r[c] or 0 for c in token_cols))
        if r["reasoning_tokens"] is not None:
            reasoning[key].append(r["reasoning_tokens"])
    lines += [
        "", "## 費用", "", "失敗した実行も数える。", "",
        "| ベンダー | モデル | 条件 | done | failed | 総トークン中央値 | 思考トークン中央値 | 費用の合計$ | 費用の中央値$ |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for key in sorted(counts):
        c = costs.get(key, [])
        tok = tokens.get(key, [])
        rtok = reasoning.get(key, [])
        lines.append(
            f"| {key[0]} | {key[1]} | {key[2]} | {counts[key]['done']} | {counts[key]['failed']} | "
            f"{f'{round(median(tok)):,}' if tok else '−'} | {f'{round(median(rtok)):,}' if rtok else '−'} | "
            f"{round(sum(c), 4) if c else '−'} | {round(median(c), 4) if c else '−'} |"
        )

    lines += ["", "## よく読まれた資料の種類", "", "| 種類 | 呼び出し | 実行 |", "|---|---|---|"]
    lines += [f"| {r['kind']} | {r['reads']} | {r['runs']} |" for r in con.execute(
        "SELECT kind, COUNT(*) AS reads, COUNT(DISTINCT run_id) AS runs FROM forecast_reads "
        "GROUP BY kind ORDER BY reads DESC, kind"
    )]
    return "\n".join(lines) + "\n"
