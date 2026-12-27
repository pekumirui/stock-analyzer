from __future__ import annotations

import argparse
import sys
import zlib
from collections.abc import Iterator, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.research.panel import KNOWN, Panel, load
from app.research.scoring import Slate, day_ic, newey_west_t, slates
from app.research.spec import SPEC

SEED = 966
BATCH = 100
PERSISTENCE = (0.0, 0.9, 0.98, 0.995)
STRENGTHS = (0.02, 0.03, 0.05)
TRIALS = (1, 100, 1000)
STEPS = (5, 10, 20)
LAGS = (1, 2, 4, 6, 8, 12, 16, 24)
LABELS = ("scale", "sector33", "adj_factor", *(f"in_{u.name}" for u in SPEC.universes))


def rng_for(seed: int, *parts: object) -> np.random.Generator:
    return np.random.default_rng([seed, *(zlib.crc32(str(p).encode()) for p in parts)])


def scored_rows(panel: Panel, stage: str) -> list[int]:
    at = {d: i for i, d in enumerate(panel.sessions)}
    return [at[d] for d in SPEC.signal_days(stage, panel.sessions)][::SPEC.gates.ic_step_sessions]


def persistent_noise(rows: Sequence[int], shape: tuple[int, int], phi: float, rng: np.random.Generator) -> Iterator[np.ndarray]:
    state = rng.standard_normal(shape)
    for before, row in zip([rows[0], *rows], rows):
        kept = phi ** (row - before)
        state = kept * state + np.sqrt(1 - kept ** 2) * rng.standard_normal(shape)
        yield state


def noise_series(panel: Panel, days: Sequence[Slate], phi: float, draws: int, rng: np.random.Generator) -> np.ndarray:
    parts = []
    for _ in range(draws // BATCH):
        states = persistent_noise([s.row for s in days], (len(panel.codes), BATCH), phi, rng)
        parts.append(np.array([day_ic(s, x[s.columns]) for s, x in zip(days, states)]))
    return np.concatenate(parts, axis=1)


def shuffled_series(panel: Panel, days: Sequence[Slate], draws: int, rng: np.random.Generator) -> np.ndarray:
    items = [i.name for i in KNOWN if i.name not in LABELS]
    inside = np.unique(np.concatenate([s.columns for s in days]))
    sources = np.tile(np.arange(len(panel.codes)), (draws, 1))
    for source in sources:
        source[inside] = rng.permutation(inside)
    out = np.empty((len(days), draws))
    for i, s in enumerate(days):
        values = {name: np.asarray(panel.known[name][s.row]) for name in items}
        out[i] = day_ic(s, np.stack([values[items[b % len(items)]][sources[b][s.columns]] for b in range(draws)], axis=1))
    return out


def t_values(series: np.ndarray, step: int, lags: int) -> np.ndarray:
    thinned = series[::step // SPEC.gates.ic_step_sessions]
    return np.array([newey_west_t(one[np.isfinite(one)], lags) for one in thinned.T])


def nulls(panel: Panel, draws: int, seed: int) -> dict[str, np.ndarray]:
    days = slates(panel, SPEC, SPEC.primary_universe, scored_rows(panel, "design"))
    out = {}
    for phi in PERSISTENCE:
        out[f"noise {phi}"] = noise_series(panel, days, phi, draws, rng_for(seed, "noise", phi))
        print(f"noise {phi} done", file=sys.stderr, flush=True)
    out["shuffled"] = shuffled_series(panel, days, draws, rng_for(seed, "shuffled"))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", type=Path, required=True)
    ap.add_argument("--draws", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--keep", type=Path)
    args = ap.parse_args()
    panel = load(args.panel)
    found = nulls(panel, args.draws, args.seed)
    if args.keep:
        np.savez(args.keep, **found)


if __name__ == "__main__":
    main()
