from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cache, cached_property, partial
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.research.increment import yardstick
from app.research.panel import Panel, load
from app.research.pool import holds, pooled
from app.research.referee import VALIDATION_SLOTS, bonferroni_line, design_line, scored_rows
from app.research.spec import SPEC, SPECS, EvaluationSpec
from tools.research.calibrate_referee import BATCH, DEFAULT_PANEL, FINEST_STEP, STAGES, Planter, plain_t, rng_for, table
from tools.research.compare_portfolios import Planted

SEED = 974
STRENGTHS = (0.02, 0.03, 0.05)
TYPICAL_SPREAD = {"large": 0.097, "small": 0.060}
SIZES = (1, 2, 4, 8)
SHARED = (0.0, 0.2, 0.5)
TRIALS = (1, 100)
PHI = 0.98
KEPT_AFTER_HORIZON = {"0.98": 0.98 ** SPEC.horizon_sessions, "0.995（B0 並み）": 0.9}
CHECKED = ((0.03, 0.2), (0.03, 0.5))
WORLDS_A_BATCH = 4
SCARCE: Mapping[str, tuple[float, float]] = {
    "全部そろう": (1.0, 1.0), "半分の案は 5 割の区切りだけ": (1.0, 0.5), "半分の案は 2 割の区切りだけ": (1.0, 0.2),
    "どの案も 5 割の区切りだけ": (0.5, 0.5)}


def _share(passed: np.ndarray) -> str:
    return f"{passed.mean():.2%} ± {np.sqrt(passed.mean() * (1 - passed.mean()) / len(passed)):.2%}"


def increments(panel: Panel, draws: int, out: Path) -> None:
    ruler = yardstick(panel, SPEC, scored_rows(panel, SPEC, "design")[-1] + 1)
    strengths = (0.0, *STRENGTHS)
    found = {f"{phi}|{s}": np.full((draws, 2), np.nan) for phi, s in product(KEPT_AFTER_HORIZON, strengths)}
    ics = {key: [] for key in found}
    for phi, kept in KEPT_AFTER_HORIZON.items():
        planted = Planted(ruler.market, SPEC, strengths, kept)
        for draw in range(draws):
            for strength, scores in zip(strengths, planted.scores(draw)):
                found[f"{phi}|{strength}"][draw] = [x.added for x in ruler.adding(scores).values()]
                ics[f"{phi}|{strength}"].append(planted.measured_ic(scores))
            print(f"{phi} {draw + 1}/{draws}", file=sys.stderr, flush=True)
            np.savez(out, **found)
    costs = [f"費用 {cost:g} 倍" for cost in ruler.b0]
    print("B0 だけの超過（年率）:", "、".join(f"{cost} {b0:+.2%}" for cost, b0 in zip(costs, ruler.b0.values())))
    table(["粘り", "仕込んだ IC", "出た IC", "回数", "門を通る率", *(f"{c}: {what}" for c in costs for what in ("増分の平均", "ばらつき", "正の率"))],
          ((*key.split("|"), f"{np.mean(ics[key]):.3f}", len(x), _share((x > 0).all(axis=1)),
            *(cell for one in x.T for cell in (f"{one.mean():+.2%}", f"{one.std(ddof=1):.2%}", f"{(one > 0).mean():.0%}")))
           for key, x in found.items()))


@dataclass(frozen=True)
class Kind:
    ic: float
    spread: float


@dataclass(frozen=True)
class Passers:
    share: float
    spreads: np.ndarray


class Model:
    def __init__(self, spec: EvaluationSpec, planter: Planter, noise: Mapping[str, np.ndarray], still: Mapping[str, np.ndarray],
                 still_strength: float) -> None:
        self.spec = spec
        self.universes = [spec.primary_universe, *(u.name for u in spec.universes if u.name != spec.primary_universe)]
        self.blocks = {stage: len(rows) for stage, rows in planter.rows.items()}
        self.seen = {stage: np.array([np.isfinite(part[:, 0]) for part in (noise[u][self.at(stage)] for u in self.universes)]) for stage in STAGES}
        means = np.array([np.nanmean(still[u]) for u in self.universes])
        self.scale = still_strength / means[0]
        self.response = means / means[0]
        both = np.isfinite(noise[self.universes[1]][:, 0])
        self.floor = np.mean([np.cov(np.stack([noise[u][row] for u in self.universes])) for row in np.flatnonzero(both)], axis=0)
        self.line = cache(lambda days: bonferroni_line(spec.gates.false_positive_rate, VALIDATION_SLOTS, days))
        self.design_line = cache(partial(design_line, spec))

    def at(self, stage: str) -> slice:
        return slice(None, self.blocks["design"]) if stage == "design" else slice(self.blocks["design"], None)

    def wobble(self, spread: float) -> float:
        return float(np.sqrt(max(spread ** 2 - self.floor[0, 0], 0)))

    def series(self, kinds: Sequence[Kind], shared: float, draws: int, stage: str, rng: np.random.Generator) -> np.ndarray:
        shape = (self.blocks[stage], draws)
        common, root = rng.standard_normal(shape), np.linalg.cholesky(self.floor)
        out = np.empty((len(self.universes), len(kinds), *shape))
        for i, kind in enumerate(kinds):
            strength = kind.ic + self.wobble(kind.spread) * (np.sqrt(shared) * common + np.sqrt(1 - shared) * rng.standard_normal(shape))
            luck = np.tensordot(root, rng.standard_normal((2, *shape)), axes=1)
            out[:, i] = self.response[:, None, None] * strength + luck
        out[~np.broadcast_to(self.seen[stage][:, None, :, None], out.shape)] = np.nan
        return out

    def passes_design(self, series: Mapping[str, np.ndarray], trials: int) -> tuple[np.ndarray, np.ndarray]:
        t, days, _ = plain_t(series[self.universes[0]])
        means = np.array([np.nanmean(series[u], axis=0) for u in self.universes])
        spreads = np.array([np.nanstd(series[u], axis=0, ddof=1) for u in self.universes])
        return (t >= self.design_line(trials, int(days[0]))) & (means > 0).all(axis=0), spreads

    def passers(self, kind: Kind, trials: int, wanted: int, rng: np.random.Generator) -> Passers:
        kept, tried, count = [], 0, 0
        while count < wanted:
            drawn = self.series([kind], 0.0, 50_000, "design", rng)[:, 0]
            passed, spreads = self.passes_design(dict(zip(self.universes, drawn)), trials)
            kept.append(spreads[:, passed])
            tried, count = tried + len(passed), count + int(passed.sum())
        return Passers(count / tried, np.concatenate(kept, axis=1))

    def judged(self, blocks: np.ndarray, spreads: np.ndarray, by_count: bool = False) -> np.ndarray:
        pools = {}
        for u, x, s in zip(self.universes, blocks, spreads):
            pools[u] = pooled(x, s)
            if by_count:
                pools[u] = pools[u] * np.sqrt(np.isfinite(x).sum(axis=0))
        return np.array([holds({u: x[:, draw] for u, x in pools.items()}, self.universes[0], self.line, self.spec.gates.newey_west_lags)
                         for draw in range(blocks.shape[-1])])

    def bundles(self, kinds: Sequence[Kind], passers: Sequence[Passers], shared: float, draws: int, rng: np.random.Generator,
                seen: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        blocks = self.series(kinds, shared, draws, "validation", rng)
        if seen is not None:
            blocks = np.where(seen, blocks, np.nan)
        spreads = np.stack([p.spreads[:, rng.integers(p.spreads.shape[1], size=draws)] for p in passers], axis=1)
        return blocks, spreads


class Bundles:
    def __init__(self, panel: Panel, spec: EvaluationSpec, draws: int) -> None:
        self.spec, self.draws = spec, draws
        self.planter = Planter(panel, spec)
        still = self.planter.series(0.1, 0.0, PHI, 4 * BATCH, rng_for(SEED, spec.name, "still"))
        noise = self.planter.series(0.0, 0.0, PHI, 10 * BATCH, rng_for(SEED, spec.name, "floor"))
        self.model = Model(spec, self.planter, noise, still, 0.1)
        self.typical = TYPICAL_SPREAD[spec.name]
        self.passers = cache(lambda kind, trials: self.model.passers(kind, trials, 2000, rng_for(SEED, spec.name, "passers", kind, trials)))

    @cached_property
    def noise(self) -> dict[str, Kind]:
        return {"強さが 0 のまま": Kind(0.0, 0.0), "典型の揺れで平均 0": Kind(0.0, self.typical)}

    def passed(self, kinds: Sequence[Kind], trials: int, shared: float, *label: object, draws: int | None = None) -> np.ndarray:
        rng = rng_for(SEED, self.spec.name, *kinds, trials, shared, *label)
        return self.model.judged(*self.model.bundles(kinds, [self.passers(k, trials) for k in kinds], shared, draws or self.draws, rng))

    def show_model(self) -> None:
        m = self.model
        table(["銘柄群", "主の IC を 1 としたときの IC", "でたらめな案の揺れ", "design の区切り", "validation の区切り"],
              ((u, f"{r:.2f}", f"{np.sqrt(v):.3f}", *(int(m.seen[s][i].sum()) for s in STAGES))
               for i, (u, r, v) in enumerate(zip(m.universes, m.response, np.diag(m.floor)))))
        print(f"2 つの銘柄群のでたらめの相関 {m.floor[0, 1] / np.sqrt(m.floor[0, 0] * m.floor[1, 1]):.2f}")

    def show_planted(self) -> None:
        rows = []
        for ic, trials, shared in product(STRENGTHS, TRIALS, SHARED):
            kind = Kind(ic, self.typical)
            rows.append((ic, trials, shared, f"{self.passers(kind, trials).share:.0%}",
                         *(f"{self.passed([kind] * n, trials, shared).mean():.0%}" for n in SIZES),
                         *(f"{self.passed([kind] * (n // 2) + [self.noise['典型の揺れで平均 0']] * (n // 2), trials, shared, '半分').mean():.0%}"
                           for n in SIZES if n > 1)))
        table(["仕込んだ IC", "試行", "強さの相関", "1 案が design を通る率", *(f"{n} 案の束" for n in SIZES),
               *(f"{n} 案の束、半分は雑音" for n in SIZES if n > 1)], rows)

    def show_noise(self) -> None:
        rows = [(name, shared, *(_share(self.passed([kind] * n, 1, shared, "雑音", draws=4 * self.draws)) for n in SIZES))
                for name, kind in self.noise.items() for shared in (SHARED if kind.spread else SHARED[:1])]
        table(["雑音だけの束", "強さの相関", *(f"{n} 案" for n in SIZES)], rows)

    def show_scarce(self) -> None:
        kind, rows = self.noise["典型の揺れで平均 0"], []
        for (name, (first, second)), n in product(SCARCE.items(), SIZES[1:]):
            rng = rng_for(SEED, self.spec.name, "欠け", name, n)
            shares = np.where(np.arange(n) < n // 2, first, second)[:, None, None]
            seen = rng.random((n, self.model.blocks["validation"], 4 * self.draws)) < shares
            blocks, spreads = self.model.bundles([kind] * n, [self.passers(kind, 1)] * n, 0.0, 4 * self.draws, rng, seen)
            rows.append((name, n, *(_share(self.model.judged(blocks, spreads, by_count)) for by_count in (False, True))))
        table(["雑音の案の値がある区切り", "案の数", "平均（いまの式）", "平均 × √案の数"], rows)

    def _worlds(self, ic: float, shared: float, batches: int) -> Iterator[dict[str, np.ndarray]]:
        rng, model = rng_for(SEED, self.spec.name, "仕込んだ点数", ic, shared), self.model
        months, each = self.planter.month.max() + 1, BATCH // WORLDS_A_BATCH
        for batch in range(batches):
            common = np.repeat(rng.standard_normal((months, WORLDS_A_BATCH)), each, axis=1)
            own = rng.standard_normal((months, BATCH))
            monthly = ic + model.wobble(self.typical) * (np.sqrt(shared) * common + np.sqrt(1 - shared) * own)
            drawn = self.planter.with_monthly(monthly * model.scale, PHI, rng)
            for world in range(WORLDS_A_BATCH):
                yield {u: x[:, world * each:(world + 1) * each] for u, x in drawn.items()}
            print(f"{self.spec.name} {ic} {shared} {batch + 1}/{batches}", file=sys.stderr, flush=True)

    def show_check(self, batches: int) -> None:
        rows, model = [], self.model
        for ic, shared in CHECKED:
            share, found = [], {n: [] for n in SIZES}
            for world in self._worlds(ic, shared, batches):
                passed, spreads = model.passes_design({u: x[model.at("design")] for u, x in world.items()}, 1)
                share.append(passed.mean())
                ours, later = np.flatnonzero(passed), np.stack([world[u][model.at("validation")] for u in model.universes])
                for n in SIZES:
                    groups = ours[:len(ours) // n * n].reshape(-1, n).T
                    if groups.size:
                        found[n].append(model.judged(np.moveaxis(later[:, :, groups], 1, 2), spreads[:, groups]))
            kind = Kind(ic, self.typical)
            rows.append((ic, shared, "点数から", f"{np.mean(share):.0%} ± {np.std(share) / len(share) ** 0.5:.0%}",
                         *(self._by_world(found[n]) for n in SIZES)))
            rows.append((ic, shared, "式から", f"{self.passers(kind, 1).share:.0%}", *(f"{self.passed([kind] * n, 1, shared).mean():.0%}" for n in SIZES)))
        table(["仕込んだ IC", "強さの相関", "系列の作り方", "design を通る率", *(f"{n} 案の束" for n in SIZES)], rows)

    @staticmethod
    def _by_world(found: Sequence[np.ndarray]) -> str:
        hits, sizes = (np.array([f(x) for x in found], dtype=float) for f in (np.sum, len))
        rate = hits.sum() / sizes.sum()
        error = np.sqrt(((hits - rate * sizes) ** 2).sum()) / sizes.sum()
        return f"{rate:.0%} ± {error:.0%}（{int(sizes.sum())} 束）"


def real_noise(spec: EvaluationSpec, path: Path, draws: int) -> None:
    primary, rows = spec.primary_universe, []
    line = cache(lambda days: bonferroni_line(spec.gates.false_positive_rate, VALIDATION_SLOTS, days))
    with np.load(path) as stored:
        for name in dict.fromkeys(key.split("|")[0] for key in stored):
            before, after = (stored[f"{name}|{stage}"][::spec.gates.ic_step_sessions // FINEST_STEP] for stage in STAGES)
            spreads, rng, shares = np.nanstd(before, axis=0, ddof=1), rng_for(SEED, spec.name, "本物の雑音", name), []
            for n in SIZES:
                chosen = rng.integers(after.shape[1], size=(n, draws))
                pools = pooled(np.moveaxis(after[:, chosen], 1, 0), spreads[chosen])
                shares.append(np.array([holds({primary: x}, primary, line, spec.gates.newey_west_lags) for x in pools.T]))
            rows.append((name, *(f"{x.mean():.2%}" for x in shares)))
    table(["行列で作った雑音だけの束（主の銘柄群の t だけ）", *(f"{n} 案" for n in SIZES)], rows)


def main() -> None:
    ap = argparse.ArgumentParser(description="費用のあとの増分の門と、束で受ける validation の校正。本物の案は流さない")
    ap.add_argument("part", choices=("increment", "bundles", "check"))
    ap.add_argument("--panel", type=Path, default=DEFAULT_PANEL)
    ap.add_argument("--spec", choices=SPECS, default=SPEC.name, help="bundles と check で使う")
    ap.add_argument("--draws", type=int, required=True, help="increment は点数の組の数、bundles は束の数、check は 100 案ずつの回数")
    ap.add_argument("--out", type=Path, help="increment の増分を置く .npz")
    ap.add_argument("--nulls", type=Path, help="calibrate_referee.py nulls の --series。bundles で、行列で作った雑音も束ねる")
    args = ap.parse_args()
    if args.part == "increment" and not args.out:
        ap.error("increment には --out が要る")
    panel, spec = load(args.panel), SPECS[args.spec]
    print(f"行列 {panel.digest}")
    if args.part == "increment":
        increments(panel, args.draws, args.out)
        return
    found = Bundles(panel, spec, args.draws if args.part == "bundles" else 20_000)
    print(f"{spec.name} の版 {spec.version}、典型の揺れ {found.typical}")
    found.show_model()
    if args.part == "check":
        found.show_check(args.draws)
        return
    found.show_planted()
    found.show_noise()
    found.show_scarce()
    if args.nulls:
        real_noise(spec, args.nulls, 4 * args.draws)


if __name__ == "__main__":
    main()
