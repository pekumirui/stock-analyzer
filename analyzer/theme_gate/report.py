from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

DRAWS = 2000
SEED = 989
MIN_CODES = 5
GRADES = ("A", "B", "C")
HORIZONS = ("20", "60", "last")


@dataclass(frozen=True)
class Row:
    code: str
    r: date
    known: bool
    grade: str | None
    excess: Mapping[str, float | None]


Pick = Callable[[Row], bool]
Interval = tuple[float, float] | None


def bootstrap(rows: Sequence[tuple[str, float]], other: Sequence[tuple[str, float]] = ()) -> Interval:
    if len({c for c, _ in rows}) < MIN_CODES or (other and len({c for c, _ in other}) < MIN_CODES):
        return None
    codes = sorted({c for c, _ in (*rows, *other)})
    index = {c: i for i, c in enumerate(codes)}

    def totals(items: Sequence[tuple[str, float]]) -> np.ndarray:
        out = np.zeros((len(codes), 2))
        for code, value in items:
            out[index[code]] += (value, 1)
        return out

    drawn = np.random.default_rng(SEED).integers(0, len(codes), (DRAWS, len(codes)))
    means = []
    for part in (rows, other) if other else (rows,):
        summed = totals(part)[drawn].sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            means.append(summed[:, 0] / summed[:, 1])
    values = means[0] - means[1] if other else means[0]
    low, high = np.nanpercentile(values, [2.5, 97.5])
    return float(low), float(high)


def load(events: Path, runs: Path, outcomes: Path, repeat: int) -> tuple[list[Row], list[dict[str, Any]]]:
    def lines(path: Path) -> list[dict[str, Any]]:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(runs.glob("*.json"))]
    graded = {(r["code"], r["r"]): r["grade"] for r in records if r["problem"] is None and r["repeat"] == repeat}
    returns = {(o["code"], o["r"]): o["exits"] for o in lines(outcomes)}
    found = lines(events)
    if missing := [f"{e['code']} {e['r']}" for e in found if (e["code"], e["r"]) not in returns]:
        raise SystemExit(f"リターンの無いできごとがある（events と outcomes の版が違う）: {', '.join(missing)}")
    rows = [Row(e["code"], date.fromisoformat(e["r"]), e["known_example"], graded.get((e["code"], e["r"])),
                {h: (returns[e["code"], e["r"]][h] or {}).get("excess") for h in HORIZONS}) for e in found]
    return rows, records


def _values(rows: Sequence[Row], horizon: str, pick: Pick) -> list[tuple[str, float]]:
    return [(r.code, r.excess[horizon]) for r in rows if pick(r) and r.excess[horizon] is not None]


def _pct(value: float) -> str:
    return f"{value * 100:+.1f}%"


def _span(interval: Interval) -> str:
    return f"出さない（{MIN_CODES} 社未満）" if interval is None else f"{_pct(interval[0])} 〜 {_pct(interval[1])}"


def table(rows: Sequence[Row], horizon: str) -> str:
    groups = {"全体": lambda r: True, **{g: lambda r, g=g: r.grade == g for g in GRADES}, "判定なし": lambda r: r.grade is None}
    found = {name: _values(rows, horizon, pick) for name, pick in groups.items()}
    out = ["| 組 | 件数 | 会社 | 平均 | 中央値 | 勝率 | 平均の 95% の幅 |", "|---|---|---|---|---|---|---|"]
    for name, values in found.items():
        if not values:
            out.append(f"| {name} | 0 | 0 | | | | |")
            continue
        x = np.array([v for _, v in values])
        out.append(f"| {name} | {len(x)} | {len({c for c, _ in values})} | {_pct(x.mean())} | {_pct(np.median(x))} |"
                   f" {(x > 0).mean() * 100:.0f}% | {_span(bootstrap(values))} |")
    out += ["", "| 差 | 平均の差 | 95% の幅 |", "|---|---|---|"]
    for name in ("全体", "C"):
        if found["A"] and found[name]:
            gap = np.mean([v for _, v in found["A"]]) - np.mean([v for _, v in found[name]])
            out.append(f"| A − {name} | {_pct(gap)} | {_span(bootstrap(found['A'], found[name]))} |")
    return "\n".join(out)


def summary(rows: Sequence[Row], records: Sequence[Mapping[str, Any]], repeat: int) -> str:
    mine = [r for r in records if r["repeat"] == repeat]
    failed = [r for r in mine if r["problem"] is not None]
    days = [r.r for r in rows]
    weeks = ((max(days) - min(days)).days + 1) / 7 if days else 0
    passed = sum(r.grade == "A" for r in rows)
    cost = sum(r["cost_usd"] for r in mine)
    out = [f"- できごと {len(rows)} 件、{len({r.code for r in rows})} 社、判定なし {sum(r.grade is None for r in rows)} 件",
           f"- A は {passed} 件。最初から最後のできごとまでの {weeks:.1f} 週で割ると 1 週あたり {passed / weeks if weeks else 0:.2f} 件",
           f"- 費用 ${cost:.2f}、1 件あたり ${cost / len(rows) if rows else 0:.2f}（失敗した実行を含む）",
           f"- 失敗した実行 {len(failed)} 回"]
    return "\n".join(out + [f"  - {r['key']}: {r['problem']}" for r in failed])


def main() -> None:
    ap = argparse.ArgumentParser(description="判定と、その後の対 TOPIX 超過リターンを突き合わせる")
    ap.add_argument("--events", type=Path, required=True)
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--outcomes", type=Path, required=True)
    ap.add_argument("--repeat", type=int, default=1, help="何回目の判定を使うか")
    args = ap.parse_args()
    rows, records = load(args.events, args.runs, args.outcomes, args.repeat)
    print(summary(rows, records, args.repeat))
    for title, known in (("初めて見るできごと", False), ("先に知っていた 6 社", True)):
        for horizon in HORIZONS:
            label = "直近の営業日" if horizon == "last" else f"{horizon} 営業日"
            print(f"\n## {title}（{label}）\n\n{table([r for r in rows if r.known == known], horizon)}")


if __name__ == "__main__":
    main()
