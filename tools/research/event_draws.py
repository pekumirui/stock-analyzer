from __future__ import annotations

import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import product
from typing import NamedTuple

import numpy as np

from app.research import events
from app.research.panel import Known, Panel
from app.research.referee import scored_rows
from app.research.scoring import RANKED, Slate, correlation, exposures, members, neutral_ranks, slates
from app.research.spec import EvaluationSpec

STAGES = ("design", "validation")
HELD = (3, 7, 30, 200)
STYLE_SHARE = 0.2
MAX_POOL_SHARE = 0.45
MAX_CHANCE = 0.9
BATCH = 250
RIDGE = 1e-5
CHECKED_EVERY = 7
AGREES = 1e-5
OLD_EFFECT = 0.0266
EFFECT_SESSIONS = 60
SAMPLE_DAYS = 50
ANYWHERE, SEASON = "どこでも", "決算の月に集中"
STYLES: Mapping[str, tuple[str, int]] = {"割安 2 割だけ": ("value", 1), "小さい 2 割だけ": ("size", -1), "値上がり 2 割だけ": ("momentum", 1)}


class Cell(NamedTuple):
    where: str
    held: int
    hold: int

    @property
    def name(self) -> str:
        return "|".join(map(str, self))


def _pool(known: Known, where: str, day: int, inside: np.ndarray) -> np.ndarray:
    if where not in STYLES:
        return inside
    style, sign = STYLES[where]
    with np.errstate(invalid="ignore", divide="ignore"):
        value = sign * np.asarray(RANKED[style](known, day), dtype=float)[inside]
    seen = np.isfinite(value)
    return inside[seen][value[seen] >= np.quantile(value[seen], 1 - STYLE_SHARE)] if seen.any() else inside[:0]


def _season(panel: Panel, universe: str, days: Sequence[int]) -> dict[int, float]:
    equity = panel.known["equity"]
    share = np.array([np.mean(equity[d, inside] != equity[d - 1, inside]) if d and len(inside := members(panel.known, universe, d)) else 0.0
                      for d in days])
    return dict(zip(days, share / share.mean()))


def cells_of(panel: Panel, spec: EvaluationSpec, days: Sequence[int]) -> list[Cell]:
    size = np.median([len(members(panel.known, spec.primary_universe, d)) for d in days[::SAMPLE_DAYS]])
    room = {where: size * (STYLE_SHARE if where in STYLES else 1.0) for where in (ANYWHERE, SEASON, *STYLES)}
    return [Cell(where, held, hold) for where, held, hold in product(room, HELD, events.HOLDS) if held <= MAX_POOL_SHARE * room[where]]


class DayFit(NamedTuple):
    x: np.ndarray
    y: np.ndarray
    gram: np.ndarray
    moment: np.ndarray
    unscaled: np.ndarray

    @classmethod
    def of(cls, x: np.ndarray, y: np.ndarray) -> DayFit:
        gram = x.T @ x + RIDGE * np.eye(x.shape[1])
        return cls(np.vstack([x, np.zeros(x.shape[1])]), np.append(y, 0.0), gram, x.T @ y, np.linalg.inv(gram))

    def abnormal_sums(self, held: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        counts = held.sum(axis=1)
        draws = np.flatnonzero((counts > 0) & (counts <= events.MAX_HELD_SHARE * held.shape[1]))
        if not len(draws):
            return draws, counts[draws], np.empty(0)
        at, column = np.nonzero(held[draws])
        first = np.cumsum(counts[draws]) - counts[draws]
        places = np.full((len(draws), counts[draws].max()), len(self.y) - 1)
        places[at, np.arange(len(at)) - first[at]] = column
        x, y = self.x[places], self.y[places]
        turned = x.transpose(0, 2, 1)
        if places.shape[1] < x.shape[2]:
            left = (y - x @ (self.unscaled @ self.moment))[:, :, None]
            return draws, counts[draws], np.linalg.solve(np.eye(places.shape[1]) - x @ self.unscaled @ turned, left).sum(axis=(1, 2))
        on = np.linalg.solve(self.gram - turned @ x, (self.moment - (turned @ y[:, :, None])[:, :, 0])[:, :, None])[:, :, 0]
        return draws, counts[draws], y.sum(axis=1) - (x.sum(axis=1) * on).sum(axis=1)


class Totals:
    def __init__(self, blocks: int, draws: int) -> None:
        self.total, self.stock_days, self.daily, self.days = (np.zeros((blocks, draws), np.float32) for _ in range(4))

    def add(self, block: int, draws: np.ndarray, counts: np.ndarray, sums: np.ndarray) -> None:
        self.total[block, draws] += sums
        self.stock_days[block, draws] += counts
        self.daily[block, draws] += sums / counts
        self.days[block, draws] += 1


def _old_way(slate: Slate, flags: np.ndarray, held_days: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    score = neutral_ranks(flags, slate.exposures)
    helped = slate.outcome[:, None] + OLD_EFFECT / EFFECT_SESSIONS * held_days
    return (correlation(score, neutral_ranks(slate.outcome[:, None], slate.exposures)),
            correlation(score, neutral_ranks(helped, slate.exposures)))


def _batch(panel: Panel, spec: EvaluationSpec, cells: Sequence[Cell], rows: Sequence[int], old: Mapping[int, Slate],
           rngs: Mapping[Cell, np.random.Generator], season: Mapping[int, float]) -> Iterator[tuple[str, np.ndarray]]:
    primary, length, lag = spec.primary_universe, events.block_sessions(spec), spec.entry_lag_sessions
    block_of = {row + n: i for i, row in enumerate(rows) for n in range(length)}
    moves, buyable, sellable = (panel.outcomes[k] for k in ("return_open", "buyable", "sellable"))
    codes = len(panel.codes)
    last = {c: np.full((BATCH, codes), -max(events.HOLDS), np.int16) for c in cells}
    totals = {(c, u.name): Totals(len(rows), BATCH) for c in cells for u in spec.universes}
    old_ic = {c: np.full((2, len(rows), BATCH), np.nan, np.float32) for c in cells}
    flags: dict[Cell, np.ndarray] = {}
    held_days: dict[Cell, np.ndarray] = {}
    marked = {c: np.zeros((max(block_of) + 1, codes)) for c in cells[::CHECKED_EVERY]}
    settled = {(u.name, hold): events.settled(panel.known, u.name, max(block_of) + 1, hold)
               for u in spec.universes for hold in events.HOLDS}
    for day in season:
        inside = members(panel.known, primary, day)
        pools = {where: _pool(panel.known, where, day, inside) for where in {c.where for c in cells}}
        fillable = (buyable[day + lag] == 1) & (sellable[day + lag] == 1)
        fits = {}
        for (name, hold), comparable in settled.items() if day in block_of else ():
            if (listed := members(panel.known, name, day)) is not None:
                columns = listed[np.isfinite(moves[day + lag, listed]) & comparable[day, listed]]
                fits[name, hold] = columns, DayFit.of(exposures(panel.known, day, columns, spec.gates.neutralizers),
                                                      moves[day + lag, columns].astype(float))
        for c in cells:
            pool, rng = pools[c.where], rngs[c]
            chance = c.held / c.hold / max(len(pool), 1) * (season[day] if c.where == SEASON else 1.0)
            spots = rng.integers(BATCH * max(len(pool), 1), size=rng.binomial(BATCH * len(pool), min(chance, MAX_CHANCE)))
            draw, column = spots // max(len(pool), 1), pool[spots % max(len(pool), 1)]
            if c in marked:
                marked[c][day, column[draw == 0]] = 1
            filled = fillable[column]
            last[c][draw[filled], column[filled]] = day
            if day not in block_of:
                continue
            held, block = day - last[c] < c.hold, block_of[day]
            for (name, hold), (columns, fit) in fits.items():
                if hold == c.hold:
                    totals[c, name].add(block, *fit.abnormal_sums(held[:, columns]))
            if day == rows[block]:
                flags[c], held_days[c] = held, np.zeros((BATCH, codes), np.int8)
            held_days[c] += held
            if day == rows[block] + length - 1:
                slate = old[rows[block]]
                old_ic[c][:, block] = _old_way(slate, *(x[:, slate.columns].T.astype(float) for x in (flags[c], held_days[c])))
    for c, happened in marked.items():
        _refuse_other_numbers(panel, spec, c, rows, happened, totals[c, primary])
    for c in cells:
        for u in spec.universes:
            for stat, values in vars(totals[c, u.name]).items():
                yield f"{c.name}|{u.name}|{stat}", values
        for stat, values in zip(("old", "old_helped"), old_ic[c]):
            yield f"{c.name}|{primary}|{stat}", values


def _refuse_other_numbers(panel: Panel, spec: EvaluationSpec, cell: Cell, rows: Sequence[int], flags: np.ndarray, got: Totals) -> None:
    held = events.within(events.filled(panel, spec, events.readable(panel.known, flags)), cell.hold)
    expected = np.array(list(events.abnormal_series(panel, spec, spec.primary_universe, rows, held, cell.hold).values()))
    with np.errstate(invalid="ignore", divide="ignore"):
        ours = spec.horizon_sessions * got.total[:, 0] / got.stock_days[:, 0]
    seen = np.isfinite(expected)
    off = float(np.abs(ours - expected)[seen].max(initial=0.0))
    if off > AGREES:
        raise SystemExit(f"{cell}: まとめて計算した値が採点機と {off:.2g} ちがう")
    print(f"{cell.name}: 採点機と一致（{seen.sum()} 区切り、差は最大 {off:.1g}）", file=sys.stderr, flush=True)


def event_series(panel: Panel, spec: EvaluationSpec, draws: int, rng_of: Callable[..., np.random.Generator],
                 done: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    rows = [r for stage in STAGES for r in scored_rows(panel, spec, stage)]
    days = range(max(rows[0] - max(events.HOLDS), 0), rows[-1] + events.block_sessions(spec))
    cells = [c for c in cells_of(panel, spec, days) if f"{c.name}|{spec.primary_universe}|total" not in done]
    if not cells:
        return dict(done)
    season = _season(panel, spec.primary_universe, days)
    old = {s.row: s for s in slates(panel, spec, spec.primary_universe, rows)}
    parts: dict[str, list[np.ndarray]] = {}
    for batch in range(draws // BATCH):
        for name, values in _batch(panel, spec, cells, rows, old, {c: rng_of(c.name, batch) for c in cells}, season):
            parts.setdefault(name, []).append(values)
        print(f"batch {batch} done", file=sys.stderr, flush=True)
    return {**done, **{name: np.concatenate(values, axis=1) for name, values in parts.items()}}
