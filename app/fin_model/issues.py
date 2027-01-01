from __future__ import annotations

import difflib
from collections.abc import Iterable
from dataclasses import dataclass, replace

ERROR = "error"
WARNING = "warning"

SCHEMA = "SCHEMA"
UNKNOWN_ROW = "UNKNOWN_ROW"
UNKNOWN_PERIOD = "UNKNOWN_PERIOD"
SYNTAX = "SYNTAX"
CYCLE = "CYCLE"
DIV_ZERO = "DIV_ZERO"
NOT_FINITE = "NOT_FINITE"
NULL_FORECAST = "NULL_FORECAST"
RULER_FORMULA = "RULER_FORMULA"
FORECAST_JUMP = "FORECAST_JUMP"
HAND_RATIO = "HAND_RATIO"
HAND_RATIO_TOLERANCE = 0.005
FORECAST_JUMP_ANCHORS = ("net_sales", "gross_profit", "sga")
FORECAST_JUMP_BOUNDS = (0.5, 2.0)


@dataclass(frozen=True)
class Issue:
    level: str
    code: str
    message: str
    row_id: str | None = None
    period_id: str | None = None
    scenario_id: str | None = None
    save_only: bool = False

    def to_dict(self) -> dict[str, str]:
        out = {"level": self.level, "code": self.code, "message": self.message}
        if self.row_id is not None:
            out["rowId"] = self.row_id
        if self.period_id is not None:
            out["periodId"] = self.period_id
        if self.scenario_id is not None:
            out["scenarioId"] = self.scenario_id
        return out

    def in_scenario(self, scenario_id: str | None) -> Issue:
        return replace(self, scenario_id=scenario_id)

    def for_trial(self) -> Issue:
        return replace(self, level=WARNING) if self.save_only else self


def error(code: str, message: str, row_id: str | None = None, period_id: str | None = None) -> Issue:
    return Issue(ERROR, code, message, row_id, period_id)


def save_error(code: str, message: str, row_id: str | None = None) -> Issue:
    return Issue(ERROR, code, message, row_id, save_only=True)


def warning(code: str, message: str, row_id: str | None = None, period_id: str | None = None) -> Issue:
    return Issue(WARNING, code, message, row_id, period_id)


def close_names(word: str, choices: Iterable[str]) -> list[str]:
    options = sorted(set(choices))
    lowered = word.lower()
    near = [c for c in options if c.lower().startswith(lowered) or lowered.startswith(c.lower())]
    near += [c for c in difflib.get_close_matches(word, options, n=3, cutoff=0.6) if c not in near]
    near.sort(key=lambda c: -difflib.SequenceMatcher(None, lowered, c.lower()).ratio())
    return near[:3]
