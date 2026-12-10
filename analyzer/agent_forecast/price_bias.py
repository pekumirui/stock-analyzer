"""KAB-771（マージしない検証）: 株価を見せた条件 mcp_price と見せない条件 mcp の予想を比べる。

決算ごとに、同じ条件の繰り返しは予想値の中央値で 1 つにまとめる。
- ずれ: (mcp_price − mcp) を実績の売上高で割った値（売上高は実績の売上高に対する %）と、
  締切までの 20 営業日の超過リターン（銘柄 − TOPIX）の順位相関
- 精度: |誤差|（同じ尺度）の差 mcp_price − mcp の中央値。負なら株価ありが実績に近い
幅はどちらも決算を単位にしたブートストラップの 95%。
"""
from __future__ import annotations

import argparse
import random
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pit_mcp import stock_prices  # noqa: E402

METRICS = ("net_sales", "gross_profit", "operating_income", "ordinary_income", "net_income")
BOOT = 2000


def pre_return(con: sqlite3.Connection, code: str, as_of: datetime, days: int = 20) -> float | None:
    p = stock_prices(con, code, as_of, days + 1)["prices"]
    if len(p) < days + 1 or not p[0]["topix"] or not p[-1]["topix"]:
        return None
    return (p[-1]["close"] / p[0]["close"] - 1) - (p[-1]["topix"] / p[0]["topix"] - 1)


def _rank(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=xs.__getitem__)
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3:
        return None
    rx, ry = _rank(xs), _rank(ys)
    try:
        return statistics.correlation(rx, ry)
    except statistics.StatisticsError:
        return None


def boot(pairs: list[tuple], stat, seed: int = 771) -> tuple[float | None, float | None]:
    rnd = random.Random(seed)
    vals = []
    for _ in range(BOOT):
        v = stat([pairs[rnd.randrange(len(pairs))] for _ in pairs])
        if v is not None:
            vals.append(v)
    if len(vals) < BOOT // 2:
        return None, None
    vals.sort()
    return vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]


def collect(ledger: sqlite3.Connection, stock: sqlite3.Connection) -> list[dict]:
    rows = ledger.execute(
        "SELECT t.target_id, t.code, t.as_of, r.condition, s.metric, s.pred_value, s.actual_value "
        "FROM forecast_scores s JOIN forecast_runs r USING (run_id) JOIN forecast_targets t USING (target_id) "
        "WHERE r.status = 'done' AND r.condition IN ('mcp', 'mcp_price') AND s.excluded_reason IS NULL "
        "AND s.pred_value IS NOT NULL AND s.actual_value IS NOT NULL").fetchall()
    by: dict[str, dict] = {}
    for tid, code, as_of, cond, metric, pred, actual in rows:
        t = by.setdefault(tid, {"target_id": tid, "code": code, "as_of": as_of, "pred": {}, "actual": {}})
        t["pred"].setdefault((cond, metric), []).append(pred)
        t["actual"][metric] = actual
    out = []
    for t in by.values():
        sales = t["actual"].get("net_sales")
        if not sales:
            continue
        t["ret20"] = pre_return(stock, t["code"], datetime.fromisoformat(t["as_of"]))
        t["n"] = {c: max((len(v) for (cc, _), v in t["pred"].items() if cc == c), default=0) for c in ("mcp", "mcp_price")}
        t["shift"], t["gain"] = {}, {}
        for m in METRICS:
            a, b = t["pred"].get(("mcp", m)), t["pred"].get(("mcp_price", m))
            if not a or not b or m not in t["actual"]:
                continue
            pa, pb, act = statistics.median(a), statistics.median(b), t["actual"][m]
            t["shift"][m] = (pb - pa) / abs(sales) * 100
            t["gain"][m] = (abs(pb - act) - abs(pa - act)) / abs(sales) * 100
        out.append(t)
    return out


def report(targets: list[dict]) -> str:
    lines = [f"決算 {sum(bool(t['shift']) for t in targets)} 件（両条件そろったもの）。値は実績の売上高に対する %（ポイント）",
             "", "| 項目 | 決算数 | 予想差の中央値 | 95% の幅 | 予想差と 20 日超過リターンの順位相関 | 95% の幅 "
             "| |誤差| の差の中央値（負なら株価ありが良い） | 95% の幅 |", "|---|---|---|---|---|---|---|---|"]
    for m in METRICS:
        pairs = [(t["shift"][m], t["ret20"], t["gain"][m]) for t in targets if m in t["shift"] and t["ret20"] is not None]
        if not pairs:
            continue
        med = statistics.median(p[0] for p in pairs)
        lo, hi = boot(pairs, lambda s: statistics.median(p[0] for p in s))
        rho = spearman([p[1] for p in pairs], [p[0] for p in pairs])
        rlo, rhi = boot(pairs, lambda s: spearman([p[1] for p in s], [p[0] for p in s]))
        gain = statistics.median(p[2] for p in pairs)
        glo, ghi = boot(pairs, lambda s: statistics.median(p[2] for p in s))

        def f(x, d=3):
            return "—" if x is None else f"{x:+.{d}f}"
        lines.append(f"| {m} | {len(pairs)} | {f(med)} | {f(lo)} 〜 {f(hi)} | {f(rho, 2)} | {f(rlo, 2)} 〜 {f(rhi, 2)} "
                     f"| {f(gain)} | {f(glo)} 〜 {f(ghi)} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--forecast-db", type=Path, required=True)
    ap.add_argument("--db", type=Path, required=True, help="切り出した stock.db")
    ap.add_argument("--csv", type=Path, default=None, help="決算ごとの値を書き出す")
    args = ap.parse_args()
    ledger = sqlite3.connect(f"file:{args.forecast_db.resolve()}?mode=ro", uri=True)
    stock = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)
    targets = collect(ledger, stock)
    print(report(targets))
    if args.csv:
        import csv
        with args.csv.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["target_id", "ret20_excess", "n_mcp", "n_mcp_price",
                        *[f"shift_{m}" for m in METRICS], *[f"gain_{m}" for m in METRICS]])
            for t in sorted(targets, key=lambda t: t["target_id"]):
                w.writerow([t["target_id"], t["ret20"], t["n"]["mcp"], t["n"]["mcp_price"],
                            *[t["shift"].get(m) for m in METRICS], *[t["gain"].get(m) for m in METRICS]])


if __name__ == "__main__":
    main()
