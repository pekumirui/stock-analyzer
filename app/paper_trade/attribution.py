from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from statistics import fmean, stdev

MIN_VOLATILITY_DAYS = 20
SESSIONS_PER_YEAR = 245


@dataclass(frozen=True)
class SettledDay:
    nav: int
    net: int
    benchmark_close: float | None


@dataclass(frozen=True)
class Attribution:
    days: int
    exposure: float
    selection: float
    average_net_ratio: float | None
    selection_volatility: float | None


def attribute(initial_cash: int, base_close: float | None, settled: Sequence[SettledDay]) -> Attribution | None:
    if base_close is None or not settled or settled[-1].benchmark_close is None:
        return None
    points = [(1.0, 1.0, 0.0)] + [(d.nav / initial_cash, d.benchmark_close / base_close, d.net / initial_cash)
                                  for d in settled if d.benchmark_close is not None]
    exposed, selected = [], []
    for (wealth, bench, net), (next_wealth, next_bench, _) in pairwise(points):
        bench_return = next_bench / bench - 1
        exposed.append((net - bench) * bench_return)
        selected.append(next_wealth - wealth - net * bench_return)
    solvent = all(d.nav > 0 for d in settled)
    volatility = None
    if solvent and len(selected) >= MIN_VOLATILITY_DAYS:
        volatility = stdev(gain / wealth for gain, (wealth, _, _) in zip(selected, points)) * math.sqrt(SESSIONS_PER_YEAR)
    return Attribution(
        days=len(settled), exposure=sum(exposed), selection=sum(selected),
        average_net_ratio=fmean(d.net / d.nav for d in settled) if solvent else None, selection_volatility=volatility,
    )
