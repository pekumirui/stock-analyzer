from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from functools import partial
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.research import lookahead
from app.research.baseline import B0_WITH_TEXT, BUNDLES, TEXT, score
from app.research.ledger import PastTrial
from app.research.panel import Known, Panel, load
from app.research.portfolio import centred_ranks
from app.research.referee import basis_of, scored_rows, similarity, snapshot_of
from app.research.scoring import members
from app.research.spec import SPECS, EvaluationSpec
from tools.research.run_baseline import DEFAULT_ANSWERS, DEFAULT_DOCUMENTS, DEFAULT_PANEL, FIRST, SEED, TEXT_FIRST, UNIVERSES, with_text

EVERY = 20


def _agreement(a: np.ndarray, b: np.ndarray) -> float:
    both = np.isfinite(a) & np.isfinite(b)
    first, second = centred_ranks(a[both]), centred_ranks(b[both])
    return float(np.corrcoef(first, second)[0, 1]) if first.any() and second.any() else np.nan


def _mean(values: Sequence[float]) -> str:
    return f"{np.nanmean(values):.2f}" if np.isfinite(values).any() else "—"


def describe(known: Known, sessions: Sequence[date], universe: str) -> None:
    member = known[f"in_{universe}"] == 1
    rows = [r for r, d in enumerate(sessions) if d >= FIRST][::EVERY]
    years = sorted({sessions[r].year for r in rows})
    found = {name: {r: np.where(member[r], values[r], np.nan) for r in rows}
             for name, families in BUNDLES.items() for values in [score(known, families, universe)]}
    rows_of = {name: [r for r in rows if TEXT not in families or sessions[r] >= TEXT_FIRST] for name, families in BUNDLES.items()}

    print(f"\n### {universe}（{EVERY} 営業日おき）: 値のある割合\n\n| 点数 | {' | '.join(map(str, years))} |\n|{'---|' * (len(years) + 1)}")
    for name, by_row in found.items():
        shares = [np.mean([np.isfinite(by_row[r][member[r]]).mean() for r in rows if sessions[r].year == y]) for y in years]
        print(f"| {name} | {' | '.join(f'{x:.1%}' for x in shares)} |")

    both = {(a, b): _mean([_agreement(found[a][r], found[b][r]) for r in {*rows_of[a]} & {*rows_of[b]}]) for a, b in combinations(found, 2)}
    print(f"\n### {universe}: 順位相関\n\n| 点数 | {EVERY} 営業日後の自分 | いちばん多い同点 | {' | '.join(found)} |\n|{'---|' * (len(found) + 3)}")
    for name, by_row in found.items():
        later = [_agreement(by_row[a], by_row[b]) for a, b in zip(rows_of[name], rows_of[name][1:])]
        tied = [np.unique(seen, return_counts=True)[1].max() / len(seen)
                for r in rows_of[name] if len(seen := by_row[r][np.isfinite(by_row[r])])]
        cells = [both.get((name, other)) or both.get((other, name)) or "" for other in found]
        print(f"| {name} | {_mean(later)} | {np.mean(tied):.0%} | {' | '.join(cells)} |", flush=True)


def check_future(panel: Panel, spec: EvaluationSpec) -> None:
    rows, rng, against = scored_rows(panel, spec, "design"), np.random.default_rng(SEED), None
    print(f"\n### {spec.name}: 成績を計算しない門（{len(rows)} 日）\n\n| 点数 | 先読みの検査 | 値のある割合 | 中立化した順位の、B0 との相関 |\n|---|---|---|---|")
    for name, families in BUNDLES.items():
        ask = partial(score, families=families, universe=spec.primary_universe)
        values = lookahead.scores_without_future(ask, panel.known, rows, rng)
        lookahead.refuse_fixed_positions(ask, panel.known, values, rows, rng)
        passed = ["look_ahead", "fixed_positions"]
        if families == B0_WITH_TEXT:
            lookahead.refuse_future_on_any_day(ask, panel.known, values, rows)
            passed.append("look_ahead_every_day")
        inside = [(r, columns) for r in rows if (columns := members(panel.known, spec.primary_universe, r)) is not None and len(columns)]
        coverage = np.mean([np.isfinite(values[r, columns]).mean() for r, columns in inside])
        shot = snapshot_of(panel, spec, rows, values)
        against = against or PastTrial(1, 1, basis_of(panel, spec), shot)
        print(f"| {name} | 通る: {'、'.join(passed)} | {coverage:.1%} | {similarity(shot, panel.codes, against):.3f} |", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="基準 B0 の点数そのものと、先読みの検査だけを見る。成績は計算しない")
    ap.add_argument("--panel", type=Path, default=DEFAULT_PANEL)
    ap.add_argument("--answers", type=Path, default=DEFAULT_ANSWERS)
    ap.add_argument("--documents", type=Path, default=DEFAULT_DOCUMENTS)
    ap.add_argument("--only", choices=("scores", "future"), action="append")
    args = ap.parse_args(argv)
    wanted = args.only or ("scores", "future")
    panel = with_text(load(args.panel), args.answers, args.documents)
    if "scores" in wanted:
        for universe in UNIVERSES:
            describe(panel.known, panel.sessions, universe)
    if "future" in wanted:
        for spec in SPECS.values():
            check_future(panel, spec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
