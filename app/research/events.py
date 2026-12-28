from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import NamedTuple

import numpy as np

from app.research.ledger import MISSING, Snapshot
from app.research.lookahead import Score, ever_entered
from app.research.panel import Known, Panel
from app.research.scoring import axes, exposures, members
from app.research.spec import EvaluationSpec

HOLDS = (20, 60)
MIN_HELD = 5
MIN_BLOCKS = 11
MAX_HELD_SHARE = 0.5
HELD_SHADE = 253
USABLE = f"1 区切りに、保有中の銘柄が 1 日平均 {MIN_HELD} 以上要る。{MAX_HELD_SHARE:.0%} を超える銘柄が保有中の日は数えない"


def flagged(score: Score) -> Score:
    def flags(known: Known) -> np.ndarray:
        return np.isfinite(np.asarray(score(known), dtype=float)).astype(float)
    return flags


def block_sessions(spec: EvaluationSpec) -> int:
    return min(spec.gates.ic_step_sessions, spec.horizon_sessions)


def sessions_read(spec: EvaluationSpec, rows: Sequence[int], hold: int) -> range:
    return range(max(rows[0] - hold + 1, 0), rows[-1] + block_sessions(spec))


def within(happened: np.ndarray, hold: int) -> np.ndarray:
    day = np.arange(len(happened))[:, None]
    return day - np.maximum.accumulate(np.where(happened, day, -hold), axis=0) < hold


def readable(known: Known, flags: np.ndarray) -> np.ndarray:
    return (flags == 1) & ever_entered(known, len(flags))


def filled(panel: Panel, spec: EvaluationSpec, happened: np.ndarray) -> np.ndarray:
    entry = slice(spec.entry_lag_sessions, spec.entry_lag_sessions + len(happened))
    return happened & (panel.outcomes["buyable"][entry] == 1) & (panel.outcomes["sellable"][entry] == 1)


def settled(known: Known, universe: str, days: int, hold: int) -> np.ndarray:
    return ~within(known[f"in_{universe}"][:days] == 0, hold)


class HeldDay(NamedTuple):
    day: int
    columns: np.ndarray
    held: np.ndarray


def held_days(panel: Panel, spec: EvaluationSpec, universe: str, rows: Sequence[int], held: np.ndarray,
              hold: int) -> Iterator[tuple[int, list[HeldDay]]]:
    comparable = settled(panel.known, universe, len(held), hold) & np.isfinite(
        panel.outcomes["return_open"][spec.entry_lag_sessions:][:len(held)])
    for row in rows:
        found = []
        for day in range(row, row + block_sessions(spec)):
            inside = members(panel.known, universe, day)
            if inside is None:
                continue
            columns = inside[comparable[day, inside]]
            mine = held[day, columns]
            if mine.any() and mine.mean() <= MAX_HELD_SHARE:
                found.append(HeldDay(day, columns, mine))
        yield row, found


def usable_blocks(panel: Panel, spec: EvaluationSpec, universe: str, rows: Sequence[int], held: np.ndarray, hold: int) -> int:
    return sum(sum(int(d.held.sum()) for d in days) >= MIN_HELD * block_sessions(spec)
               for _, days in held_days(panel, spec, universe, rows, held, hold))


def abnormal(moves: np.ndarray, explained_by: np.ndarray, held: np.ndarray) -> np.ndarray:
    others = explained_by[~held]
    on = axes(others)
    return moves[held] - explained_by[held] @ (on @ (on.T @ (others.T @ moves[~held])))


def abnormal_series(panel: Panel, spec: EvaluationSpec, universe: str, rows: Sequence[int], held: np.ndarray,
                    hold: int) -> dict[int, float]:
    out = {}
    for row, days in held_days(panel, spec, universe, rows, held, hold):
        each = np.concatenate([np.empty(0), *(
            abnormal(panel.outcomes["return_open"][day + spec.entry_lag_sessions, columns].astype(float),
                     exposures(panel.known, day, columns, spec.gates.neutralizers), mine) for day, columns, mine in days)])
        out[row] = float(each.mean() * spec.horizon_sessions) if len(each) >= MIN_HELD * block_sessions(spec) else float("nan")
    return out


def held_snapshot(panel: Panel, spec: EvaluationSpec, rows: Sequence[int], held: np.ndarray) -> Snapshot:
    days, out = [], []
    for row in rows:
        inside = members(panel.known, spec.primary_universe, row)
        if inside is None or not len(inside):
            continue
        shades = np.full(len(panel.codes), MISSING, dtype=np.uint8)
        shades[inside] = np.where(held[row, inside], HELD_SHADE, 0)
        days.append(str(panel.sessions[row]))
        out.append(shades)
    return Snapshot(tuple(days), np.array(out, dtype=np.uint8).reshape(-1, len(panel.codes)))
