from __future__ import annotations

import argparse
import json
import time
from datetime import date, datetime
from pathlib import Path
from statistics import median

import pit
from common import render_prompt
from run import claude
from score import _pct, parse_run

DEFAULT_ROOT = Path("/tmp/forecast-pit")
SCORED = ("net_sales", "gross_profit", "sga", "operating_income", "ordinary_income", "net_income", "eps")
PROFITS = ("gross_profit", "sga", "operating_income", "ordinary_income", "net_income")
LABELS = {"net_sales": "売上高", "gross_profit": "粗利", "sga": "販管費", "operating_income": "営業利益",
          "ordinary_income": "経常利益", "net_income": "純利益", "eps": "EPS(円)"}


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
    return render_prompt(target)


def forecast(base: Path, model: str | None, timeout: int) -> dict:
    manifest = json.loads((base / "manifest.json").read_text())
    prompt = prompt_for(manifest)
    (base / "prompt.md").write_text(prompt, encoding="utf-8")
    mcp = base / "mcp.json"
    mcp.write_text(json.dumps({"mcpServers": {}}))
    t0 = time.time()
    result = claude(base / "inputs", prompt, base / "results" / "claude.jsonl", mcp_config=mcp, extra_tools=[],
                    model=model, timeout=timeout)
    print(f"{base.name}: {time.time() - t0:.0f}s cost=${result.get('total_cost_usd')} turns={result.get('num_turns')}")
    return result


def errors(rows: dict[str, dict | None], truth: dict[str, float]) -> dict:
    sales = truth.get("net_sales")
    out = {}
    for name, values in rows.items():
        values = values or {}
        pct = {k: _pct(values.get(k), truth[k]) for k in SCORED if k in truth}
        margin = {
            k: round((values[k] - truth[k]) / sales * 100, 2)
            for k in PROFITS if k in truth and isinstance(values.get(k), (int, float)) and sales
        }
        out[name] = {"pct": pct, "margin_pp": margin}
    return out


def score(base: Path) -> dict | None:
    actual = json.loads((base / "answer" / "actual.json").read_text())
    log = base / "results" / "claude.jsonl"
    if not actual or not log.exists():
        return None
    manifest = json.loads((base / "manifest.json").read_text())
    run = parse_run(log)
    truth = actual["standalone"]["values"]
    rows = {"予想": run["forecast"].get("forecast", {})}
    for name, key in (("会社予想から", "company_forecast"), ("前年同期", "prior_year")):
        rows[name] = actual["baselines"][key].get("values")
    out = {"id": base.name, "revised": manifest["forecast_revision"]["revised"], "actual": truth,
           "excluded": actual["standalone"]["excluded"], "rows": rows, "errors": errors(rows, truth),
           "cost": run["cost"], "model": run["model"], "turns": run["turns"], "reads": len(run["reads"]),
           "denials": len(run["denials"])}
    (base / "results" / "score.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def summarize(scores: list[dict]) -> list[dict]:
    out = []
    for revised in (False, True, None):
        group = [s for s in scores if revised is None or s["revised"] is revised]
        for name in ("予想", "会社予想から", "前年同期"):
            for k in SCORED:
                pct = [abs(v) for s in group if (v := s["errors"][name]["pct"].get(k)) is not None]
                margin = [abs(v) for s in group if (v := s["errors"][name]["margin_pp"].get(k)) is not None]
                if pct:
                    out.append({"revised": revised, "row": name, "item": k, "n": len(pct),
                                "median_abs_pct": round(median(pct), 1),
                                "median_abs_margin_pp": round(median(margin), 2) if margin else None})
    return out


def table(scores: list[dict]) -> str:
    lines = ["| 対象 | 事前修正 | 行 | " + " | ".join(LABELS[k] for k in SCORED) + " |", "|" + "---|" * (len(SCORED) + 3)]
    for s in scores:
        actual = [f"{s['actual'][k]:,}" if k in s["actual"] else ("外す" if k in s["excluded"] else "−") for k in SCORED]
        lines.append(f"| {s['id']} | {'あり' if s['revised'] else 'なし'} | 実績 | " + " | ".join(actual) + " |")
        for name, values in s["rows"].items():
            values = values or {}
            cells = [
                f"{values[k]:,} ({s['errors'][name]['pct'].get(k)}%)" if k in values and k in s["actual"] else "−" for k in SCORED
            ]
            lines.append(f"| | | {name} | " + " | ".join(cells) + " |")
    lines += ["", "誤差の中央値（|予想 − 実績| / |実績| の %、利益は |予想 − 実績| / 実績の売上高 の % ポイントも）", "",
              "| 事前修正 | 行 | 項目 | 件数 | 誤差率の中央値 | 売上高比の中央値 |", "|---|---|---|---|---|---|"]
    for r in summarize(scores):
        group = {False: "なし", True: "あり", None: "全部"}[r["revised"]]
        margin = "−" if r["median_abs_margin_pp"] is None else f"{r['median_abs_margin_pp']}pt"
        lines.append(f"| {group} | {r['row']} | {LABELS[r['item']]} | {r['n']} | {r['median_abs_pct']}% | {margin} |")
    lines += ["", "| 対象 | モデル | 費用$ | ターン | 読んだファイル | 拒否 |", "|---|---|---|---|---|---|"]
    lines += [f"| {s['id']} | {s['model']} | {s['cost']} | {s['turns']} | {s['reads']} | {s['denials']} |" for s in scores]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="締切時刻までの開示だけで材料を切り出し、予想させて採点する")
    ap.add_argument("--db", default="stock.db", help="stock.db（読み取り専用で開く）")
    ap.add_argument("--share", default="data", help="共有データ（corpus/corpus.db・corpus/briefings.db・briefing/）")
    ap.add_argument("--immutable", action="store_true", help="読み取り専用の共有フォルダ（sshfs）の SQLite を immutable で開く")
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--years", type=int, default=3, help="as_of から何年前までの開示を入れるか。0 は全部")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="cutoff_after より後に最初の短信が出た決算の一覧")
    one = sub.add_parser("build", help="1 つの決算の材料を作る")
    one.add_argument("--code", required=True)
    one.add_argument("--period-type", required=True, choices=pit.PERIOD_TYPES)
    one.add_argument("--period-end", required=True, type=date.fromisoformat)
    one.add_argument("--as-of", required=True, help="締切（JST。例 2026-08-13T15:29）")
    batch = sub.add_parser("batch", help="一覧の決算を切り出し、--run なら予想させて採点する")
    for p in (ls, batch):
        p.add_argument("--cutoff-after", required=True, help="これより後に発表された決算（JST）")
        p.add_argument("--until", default=None)
        p.add_argument("--codes", default=None, help="カンマ区切り")
    batch.add_argument("--limit", type=int, default=None)
    batch.add_argument("--run", action="store_true", help="claude -p で予想させる（費用がかかる）")
    batch.add_argument("--model", default=None)
    batch.add_argument("--timeout", type=int, default=1800)
    sub.add_parser("score", help="--root の下の予想を採点し直す")
    args = ap.parse_args()

    if args.cmd == "build":
        target = pit.Target(args.code if len(args.code) == 5 else f"{args.code}0", args.period_type, args.period_end,
                            pit.parse_as_of(args.as_of))
        print(json.dumps(pit.build(target, sources(args), args.root, years=args.years), ensure_ascii=False, indent=1))
        return
    if args.cmd == "score":
        scores = [s for b in sorted(args.root.iterdir()) if (b / "answer").is_dir() and (s := score(b))]
        print(table(scores))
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
    scores = []
    for t in targets[: args.limit]:
        manifest = pit.build(t, sources(args), args.root, years=args.years)
        print(f"{t.id}: {manifest['included']}")
        if args.run:
            forecast(args.root / t.id, args.model, args.timeout)
            if (s := score(args.root / t.id)) is not None:
                scores.append(s)
    if scores:
        text = table(scores)
        (args.root / "score.md").write_text(text, encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()
