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
SCALAR_CONTEXT = "SCALAR_CONTEXT"
CYCLE = "CYCLE"
DIV_ZERO = "DIV_ZERO"
NOT_FINITE = "NOT_FINITE"
NULL_FORECAST = "NULL_FORECAST"
CHECK_FAILED = "CHECK_FAILED"
CASH_DATE_MISMATCH = "CASH_DATE_MISMATCH"
STALE_BS = "STALE_BS"
FUTURE_BS = "FUTURE_BS"
VALUATION_MISSING = "VALUATION_MISSING"
FLOW_OVERLAP = "FLOW_OVERLAP"
FLOW_GAP = "FLOW_GAP"
FLOW_MISMATCH = "FLOW_MISMATCH"
FLOW_MISSING = "FLOW_MISSING"
HIGH_TERMINAL_SHARE = "HIGH_TERMINAL_SHARE"
NEGATIVE_PRICE = "NEGATIVE_PRICE"
NEGATIVE_CASH = "NEGATIVE_CASH"


@dataclass(frozen=True)
class Issue:
    level: str
    code: str
    message: str
    row_id: str | None = None
    period_id: str | None = None
    scenario_id: str | None = None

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


def error(code: str, message: str, row_id: str | None = None, period_id: str | None = None) -> Issue:
    return Issue(ERROR, code, message, row_id, period_id)


def warning(code: str, message: str, row_id: str | None = None, period_id: str | None = None) -> Issue:
    return Issue(WARNING, code, message, row_id, period_id)


def close_names(word: str, choices: Iterable[str]) -> list[str]:
    options = sorted(set(choices))
    lowered = word.lower()
    near = [c for c in options if c.lower().startswith(lowered) or lowered.startswith(c.lower())]
    near += [c for c in difflib.get_close_matches(word, options, n=3, cutoff=0.6) if c not in near]
    near.sort(key=lambda c: -difflib.SequenceMatcher(None, lowered, c.lower()).ratio())
    return near[:3]
