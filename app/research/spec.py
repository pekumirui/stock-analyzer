from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, time
from typing import Literal

from app.market.jquants_names import TOPIX_TR_CODE

Feedback = Literal["full", "verdict", "none"]
TOPIX500 = ("TOPIX Core30", "TOPIX Large70", "TOPIX Mid400")


@dataclass(frozen=True)
class Universe:
    name: str
    scale_categories: tuple[str, ...]


@dataclass(frozen=True)
class Stage:
    name: str
    first: date
    last: date
    feedback: Feedback


@dataclass(frozen=True)
class CostTier:
    min_daily_turnover: float
    half_spread_bps: float


@dataclass(frozen=True)
class Gates:
    min_t: float
    false_positive_rate: float
    cost_multiplier: float
    max_similarity: float
    neutralizers: tuple[str, ...]
    ic_step_sessions: int
    newey_west_lags: int


@dataclass(frozen=True)
class EvaluationSpec:
    version: int
    benchmark_code: str
    product_category: str
    universes: tuple[Universe, ...]
    primary_universe: str
    information_cutoff: time
    entry_lag_sessions: int
    entry_price: Literal["open"]
    unfilled: Literal["expire"]
    delisted: Literal["last_close"]
    dividend_credit: Literal["ex_date_gross"]
    horizon_sessions: int
    tranches: int
    cost_tiers: tuple[CostTier, ...]
    impact_coefficient: float
    capitals_yen: tuple[int, ...]
    lot_shares: int
    stages: tuple[Stage, ...]
    gates: Gates
    tunable_gates: tuple[str, ...]

    def stage(self, name: str) -> Stage:
        return next(s for s in self.stages if s.name == name)

    def signal_days(self, name: str, sessions: Sequence[date]) -> tuple[date, ...]:
        stage = self.stage(name)
        closes_after = self.entry_lag_sessions + self.horizon_sessions
        return tuple(day for day, closed in zip(sessions, sessions[closes_after:])
                     if stage.first <= day and closed <= stage.last)

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), default=str, sort_keys=True).encode()).hexdigest()


SPEC = EvaluationSpec(
    version=2,
    benchmark_code=TOPIX_TR_CODE,
    product_category="011",
    universes=(Universe("TOPIX500", TOPIX500), Universe("TOPIX1000", (*TOPIX500, "TOPIX Small 1"))),
    primary_universe="TOPIX500",
    information_cutoff=time(19, 0),
    entry_lag_sessions=1,
    entry_price="open",
    unfilled="expire",
    delisted="last_close",
    dividend_credit="ex_date_gross",
    horizon_sessions=20,
    tranches=4,
    cost_tiers=(
        CostTier(2_000_000_000, 3.0),
        CostTier(500_000_000, 5.0),
        CostTier(300_000_000, 6.1),
        CostTier(100_000_000, 10.5),
        CostTier(0, 18.1),
    ),
    impact_coefficient=1.0,
    capitals_yen=(10_000_000, 100_000_000, 1_000_000_000),
    lot_shares=100,
    stages=(
        Stage("design", date(2017, 1, 1), date(2022, 12, 31), "full"),
        Stage("validation", date(2023, 1, 1), date(2024, 12, 31), "verdict"),
        Stage("sealed", date(2025, 1, 1), date(2026, 12, 31), "none"),
    ),
    gates=Gates(
        min_t=3.0,
        false_positive_rate=0.025,
        cost_multiplier=2.0,
        max_similarity=0.7,
        neutralizers=("value", "size", "sector33", "volatility", "momentum", "liquidity"),
        ic_step_sessions=20,
        newey_west_lags=0,
    ),
    tunable_gates=("min_t", "neutralizers", "ic_step_sessions", "newey_west_lags"),
)
