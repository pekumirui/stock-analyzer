from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

import forecast_db
import pit
from common import render_prompt

DEFAULT_ROOT = Path("data/forecast/targets")
DEFAULT_CONDITION = "mcp"
DEFAULT_REMOTE = "stock-vps-pit"
MCP_SERVER = "pit"
VENDOR = "claude"
SSH = ("ssh", "-T", "-o", "BatchMode=yes")


def prompt_for(manifest: dict) -> str:
    fye = manifest["fiscal_year_end"]
    code4 = manifest["code"][:4] if manifest["code"].endswith("0") else manifest["code"]
    as_of = datetime.fromisoformat(manifest["as_of"])
    target = {
        "name": manifest["name"],
        "profile": f"証券コード {code4}、{'連結' if manifest['consolidated'] else '非連結'}、{int(fye[5:])} 月決算",
        "cutoff": as_of.date().isoformat(),
        "announce": (manifest["announced_at"] or manifest["as_of"])[:10],
        "target": {"fiscal_year_end": fye, "quarter": pit.PERIOD_TYPES.index(manifest["period_type"]) + 1},
    }
    return render_prompt(target, sources="mcp")


def mcp_config(remote: str, run_id: str) -> dict:
    return {"mcpServers": {MCP_SERVER: {"command": SSH[0], "args": [*SSH[1:], remote, "mcp", run_id]}}}


def claude_argv(prompt: str, mcp: Path, model: str | None) -> list[str]:
    cmd = [
        "claude", "-p", prompt,
        "--tools", "",
        "--allowedTools", f"mcp__{MCP_SERVER}__*",
        "--mcp-config", str(mcp),
        "--strict-mcp-config",
        "--setting-sources", "",
        "--no-session-persistence",
        "--output-format", "stream-json",
        "--verbose",
    ]
    return cmd + (["--model", model] if model else [])


def remote(host: str, *words: str, stdin: bytes | None = None) -> str:
    proc = subprocess.run([*SSH, host, *words], input=stdin, capture_output=True, check=False)  # nosec B603
    if proc.returncode:
        raise SystemExit(f"ssh {host} {' '.join(words)}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout.decode()


def start(args: argparse.Namespace) -> None:
    manifest = pit.build(target_of(args), Path(args.db), args.root)
    con = forecast_db.open_db(args.forecast_db)
    target_id = forecast_db.put_target(con, manifest, forecast_db.pack_sha256(manifest))
    prompt = prompt_for(manifest)
    run_id = forecast_db.start_run(con, target_id, condition=args.condition, vendor=args.vendor, model=args.model,
                                   prompt=prompt)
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
    forecast_db.finish_run(con, args.run_id, log if log_bytes else None, error=args.error)
    pit.build(target, Path(args.db), args.root)
    forecast_db.score(con, t["target_id"], json.loads((args.root / target.id / "answer" / "actual.json").read_text()))
    row = con.execute("SELECT status, error, cost_usd, num_turns FROM forecast_runs WHERE run_id = ?", (args.run_id,)).fetchone()
    con.close()
    print(f"{target.id} {args.run_id}: {row['status']} cost=${row['cost_usd']} turns={row['num_turns']}"
          + (f" error={row['error']}" if row["error"] else ""))


def forecast(host: str, target: pit.Target, args: argparse.Namespace, condition: str) -> str:
    started = json.loads(remote(host, "start", target.code, target.period_type, target.period_end.isoformat(),
                                target.as_of.isoformat(timespec="minutes"), VENDOR, condition, *([args.model] if args.model else [])))
    run_id = started["run_id"]
    with tempfile.TemporaryDirectory(prefix="pit-") as work:
        mcp = Path(work) / "mcp.json"
        mcp.write_text(json.dumps(mcp_config(host, run_id)))
        log = Path(work) / "run.jsonl"
        error = None
        try:
            with log.open("w") as f:
                subprocess.run(claude_argv(started["prompt"], mcp, args.model), cwd=work, stdout=f,  # nosec B603
                               stderr=subprocess.STDOUT, timeout=args.timeout, check=False)
        except subprocess.TimeoutExpired:
            error = "timeout"
        print(remote(host, "finish", run_id, *([error] if error else []), stdin=log.read_bytes()).strip())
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
                      pit.parse_as_of(args.as_of))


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
    run = sub.add_parser("run", help="[手元] VPS で start → 手元の claude -p → VPS で finish")
    batch = sub.add_parser("batch", help="[手元] VPS の一覧の決算を run する")
    for p in (one, st, run):
        p.add_argument("--code", required=True)
        p.add_argument("--period-type", required=True, choices=pit.PERIOD_TYPES)
        p.add_argument("--period-end", required=True, type=date.fromisoformat)
        p.add_argument("--as-of", required=True, help="締切（JST。例 2026-08-13T15:29）")
    for p in (ls, batch):
        p.add_argument("--cutoff-after", required=True, help="これより後に発表された決算（JST）")
        p.add_argument("--until", default=None)
        p.add_argument("--codes", default=None, help="カンマ区切り")
    batch.add_argument("--limit", type=int, default=None)
    st.add_argument("--vendor", required=True)
    st.add_argument("--condition", default=DEFAULT_CONDITION)
    st.add_argument("--model", default=None)
    fin.add_argument("--run-id", required=True)
    fin.add_argument("--error", default=None, help="手元で打ち切ったときの理由")
    for p in (run, batch):
        p.add_argument("--remote", default=DEFAULT_REMOTE, help="pit 用の鍵の ssh の Host")
        p.add_argument("--model", default=None)
        p.add_argument("--timeout", type=int, default=1800)
        p.add_argument("--condition", action="append", help=f"条件の名前（forecast_runs.condition）。繰り返せる。既定 {DEFAULT_CONDITION}")
        p.add_argument("--repeat", type=int, default=1, help="条件ごとに何回回すか")
    sub.add_parser("score", help="[VPS] --root の下で正解のある決算の実行を採点する（何度流しても同じ）")
    sub.add_parser("report", help="[VPS] モデル・条件・事前修正の有無ごとの誤差の中央値、費用、よく読まれた材料")
    args = ap.parse_args()

    if args.cmd in ("run", "batch"):
        if args.cmd == "run":
            targets = [target_of(args)]
        else:
            lines = remote(args.remote, "list", args.cutoff_after, *([args.codes] if args.codes else [])).splitlines()
            targets = [pit.Target(f[1], f[2], date.fromisoformat(f[3]), pit.parse_as_of(f[4]))
                       for f in (line.split("\t") for line in lines if line.strip())][: args.limit]
        for target in targets:
            for condition in args.condition or [DEFAULT_CONDITION]:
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
