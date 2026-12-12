from __future__ import annotations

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
