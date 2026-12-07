from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404
import sys
import time
from datetime import date, datetime
from pathlib import Path

import forecast_db
import pit
from common import render_prompt

DEFAULT_ROOT = Path("/tmp/forecast-pit")
DEFAULT_CONDITION = "mcp"
MCP_SERVER = "pit"
VENDOR = "claude"


def sources(args: argparse.Namespace) -> pit.Sources:
    share = Path(args.share)
    return pit.Sources(
        stock_db=Path(args.db),
        corpus_db=share / "corpus" / "corpus.db",
        briefings_db=share / "corpus" / "briefings.db",
        briefing_dir=share / "briefing",
        immutable=args.immutable,
    )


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


def mcp_config(manifest: dict, args: argparse.Namespace, ledger: Path, run_id: str) -> dict:
    cmd = [str(Path(__file__).with_name("pit_mcp.py")), "--as-of", manifest["as_of"], "--db", str(Path(args.db).resolve()),
           "--share", str(Path(args.share).resolve()), "--forecast-db", str(ledger.resolve()), "--run-id", run_id]
    if args.immutable:
        cmd.append("--immutable")
    return {"mcpServers": {MCP_SERVER: {"command": sys.executable, "args": cmd}}}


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


def forecast(base: Path, args: argparse.Namespace, ledger: Path, condition: str) -> str:
    manifest = json.loads((base / "manifest.json").read_text())
    prompt = prompt_for(manifest)
    con = forecast_db.open_db(ledger)
    target_id = forecast_db.put_target(con, manifest, forecast_db.pack_sha256(base))
    run_id = forecast_db.start_run(con, target_id, condition=condition, vendor=VENDOR, model=args.model, prompt=prompt)
    runs = base / "runs"
    runs.mkdir(exist_ok=True)
    mcp = runs / f"{run_id}.mcp.json"
    mcp.write_text(json.dumps(mcp_config(manifest, args, ledger, run_id), ensure_ascii=False))
    log = runs / f"{run_id}.jsonl"
    error = None
    t0 = time.time()
    try:
        with log.open("w") as f:
            subprocess.run(claude_argv(prompt, mcp, args.model), cwd=runs, stdout=f, stderr=subprocess.STDOUT,  # nosec B603
                           timeout=args.timeout, check=False)
    except subprocess.TimeoutExpired:
        error = f"{args.timeout} 秒で打ち切り"
    forecast_db.finish_run(con, run_id, log, error=error)
    row = con.execute("SELECT status, cost_usd, num_turns FROM forecast_runs WHERE run_id = ?", (run_id,)).fetchone()
    print(f"{base.name} {condition} {run_id}: {row['status']} {time.time() - t0:.0f}s cost=${row['cost_usd']} turns={row['num_turns']}")
    con.close()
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


def run_all(bases: list[Path], args: argparse.Namespace) -> None:
    for base in bases:
        for condition in args.condition or [DEFAULT_CONDITION]:
            for _ in range(args.repeat):
                forecast(base, args, args.forecast_db, condition)


def main() -> None:
    ap = argparse.ArgumentParser(description="締切時刻までの開示だけを返す MCP で予想させ、forecasts.db に貯めて採点する")
    ap.add_argument("--db", default="stock.db", help="stock.db（読み取り専用で開く）")
    ap.add_argument("--share", default="data", help="共有データ（corpus/corpus.db・corpus/briefings.db・briefing/）")
    ap.add_argument("--immutable", action="store_true", help="読み取り専用の共有フォルダ（sshfs）の SQLite を immutable で開く")
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--forecast-db", type=Path, default=forecast_db.DEFAULT_PATH)
    ap.add_argument("--years", type=int, default=3, help="as_of から何年前までの開示を入れるか。0 は全部")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="cutoff_after より後に最初の短信が出た決算の一覧")
    one = sub.add_parser("build", help="1 つの決算の正解と manifest を作る（発表後に流し直すと正解が入る）")
    run = sub.add_parser("run", help="1 つの決算を作って予想させる（未発表の期もよい）")
    for p in (one, run):
        p.add_argument("--code", required=True)
        p.add_argument("--period-type", required=True, choices=pit.PERIOD_TYPES)
        p.add_argument("--period-end", required=True, type=date.fromisoformat)
        p.add_argument("--as-of", required=True, help="締切（JST。例 2026-08-13T15:29）")
    batch = sub.add_parser("batch", help="一覧の決算を作り、--run なら予想させる")
    for p in (ls, batch):
        p.add_argument("--cutoff-after", required=True, help="これより後に発表された決算（JST）")
        p.add_argument("--until", default=None)
        p.add_argument("--codes", default=None, help="カンマ区切り")
    batch.add_argument("--limit", type=int, default=None)
    batch.add_argument("--run", action="store_true", help="claude -p で予想させる（費用がかかる）")
    for p in (run, batch):
        p.add_argument("--model", default=None)
        p.add_argument("--timeout", type=int, default=1800)
        p.add_argument("--condition", action="append", help=f"条件の名前（forecast_runs.condition）。繰り返せる。既定 {DEFAULT_CONDITION}")
        p.add_argument("--repeat", type=int, default=1, help="条件ごとに何回回すか")
    sub.add_parser("score", help="--root の下で answer/actual.json がある決算の実行を採点する（何度流しても同じ）")
    sub.add_parser("report", help="モデル・条件・事前修正の有無ごとの誤差の中央値、費用、よく読まれた材料")
    args = ap.parse_args()

    if args.cmd in ("build", "run"):
        target = target_of(args)
        manifest = pit.build(target, sources(args), args.root, years=args.years)
        print(json.dumps(manifest, ensure_ascii=False, indent=1))
        if args.cmd == "run":
            run_all([args.root / target.id], args)
            print(f"採点した実行: {score(args.root, args.forecast_db)}")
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
    if args.cmd == "list":
        for t in targets:
            print(f"{t.id}\t{t.code}\t{t.period_type}\t{t.period_end}\t{t.as_of:%Y-%m-%d %H:%M}")
        return
    bases = []
    for t in targets[: args.limit]:
        manifest = pit.build(t, sources(args), args.root, years=args.years)
        print(f"{t.id}: {manifest['included']}")
        bases.append(args.root / t.id)
    if args.run:
        run_all(bases, args)
        print(f"採点した実行: {score(args.root, args.forecast_db)}")


if __name__ == "__main__":
    main()
