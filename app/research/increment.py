from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache

import numpy as np

from app.research.baseline import B0, score
from app.research.panel import Panel
from app.research.portfolio import SESSIONS_A_YEAR, Market, Picks, combine, simulate
from app.research.spec import COMBINED, EvaluationSpec

FIRST = date(2018, 1, 4)
CAPITAL = 30_000_000
STYLE = Picks(50, 0.5, 3)


@dataclass(frozen=True)
class YearlyExcess:
    b0: float
    with_idea: float

    @property
    def added(self) -> float:
        return self.with_idea - self.b0


class Yardstick:
    def __init__(self, panel: Panel, spec: EvaluationSpec) -> None:
        self.spec = spec
        self.market = Market(panel, COMBINED)
        self.score = score(panel.known, B0, COMBINED)
        self.b0 = {cost: self._yearly_excess([self.score], cost) for cost in (1.0, spec.gates.cost_multiplier)}

    def _yearly_excess(self, parts: Sequence[np.ndarray], cost: float) -> float:
        record = simulate(self.market, combine(self.market, parts), STYLE, CAPITAL, first=FIRST, last=self.market.sessions[-1],
                          spec=self.spec, cost_multiplier=cost)
        return float(record.excess.mean()) * SESSIONS_A_YEAR

    def adding(self, idea: np.ndarray) -> dict[str, YearlyExcess]:
        return {f"{cost:g}": YearlyExcess(b0, self._yearly_excess([self.score, idea], cost)) for cost, b0 in self.b0.items()}


@lru_cache(maxsize=1)
def _yardstick(panel: Panel, spec: EvaluationSpec, days: int) -> Yardstick:
    return Yardstick(panel.head(days), spec)


def yardstick(panel: Panel, spec: EvaluationSpec, days: int) -> Yardstick:
    return _yardstick(panel, replace(spec, name="", version=0, universes=(), primary_universe=""), days)
