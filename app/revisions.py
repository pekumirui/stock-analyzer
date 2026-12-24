from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .market.analytics import (FORECAST_KEYS, PL_KEYS, SIGNED, calendar_label, growth_cell, period_label,
                               shift_year)

FORECAST = "forecast"
ACTUAL = "actual"
WITHDRAWN = "withdrawn"
WITHDRAWN_ROW = "forecast_withdrawn"
UNCHANGED = "forecast_unchanged"
INITIAL_WITHIN_DAYS = 100


@dataclass(frozen=True)
class RevisionPoint:
    fy_end: date
    kind: str
    disclosed: date
    values: dict
    order: tuple = field(default=())


@dataclass(frozen=True)
class RevisionStep:
    kind: str
    point: RevisionPoint
    prev: dict | None


def revision_cell(cur: float | None, prev: float | None, signed: bool = True) -> dict:
    if cur is not None and prev is not None and cur == prev:
        return {"pct": 0.0, "state": "flat"}
    return growth_cell(cur, prev, signed)


def _changed(a: dict, b: dict) -> bool:
    return any(a.get(k) != b.get(k) for k in PL_KEYS)


def _has_values(v: dict) -> bool:
    return any(v.get(k) is not None for k in PL_KEYS)


def revision_growth(values: dict, prev: dict | None) -> dict | None:
    return None if prev is None else {
        k: revision_cell(values.get(k), prev.get(k), SIGNED[k]) for k in FORECAST_KEYS}


def _row(fy_end: date, step: RevisionStep) -> dict:
    values = {k: step.point.values.get(k) for k in FORECAST_KEYS}
    return {"label": period_label(fy_end), "range": calendar_label(fy_end), "kind": step.kind,
            "fiscal_year_end": fy_end.isoformat(), "period": None,
            "disclosed_date": step.point.disclosed.isoformat(), "values": values,
            "growth": revision_growth(values, step.prev)}


def _year_of(p: RevisionPoint) -> tuple[int, int]:
    return p.fy_end.year, p.fy_end.month


def _year_steps(points: list[RevisionPoint]) -> tuple[date, list[RevisionStep]]:
    key = lambda p: (p.disclosed, p.order)
    actual = min((p for p in points if p.kind == ACTUAL and _has_values(p.values)),
                 key=key, default=None)
    fy_end = actual.fy_end if actual else max(p.fy_end for p in points)
    steps, last = [], None
    shown = [p for p in points if p.kind == WITHDRAWN or (p.kind == FORECAST and _has_values(p.values))]
    for p in sorted(shown, key=key):
        if actual is not None and key(p) >= key(actual):
            break
        if p.kind == WITHDRAWN:
            steps.append(RevisionStep(WITHDRAWN_ROW, p, None))
        elif last is None:
            initial = p.disclosed <= shift_year(fy_end, -1) + timedelta(days=INITIAL_WITHIN_DAYS)
            steps.append(RevisionStep("forecast_initial" if initial else FORECAST, p, None))
        elif not _has_values(last):
            steps.append(RevisionStep(FORECAST, p, None))
        elif _changed(p.values, last):
            steps.append(RevisionStep("forecast_revised", p, last))
        else:
            steps.append(RevisionStep(UNCHANGED, p, last))
            continue
        last = p.values
    if actual is not None:
        steps.append(RevisionStep("actual_fy", actual, last if last and _has_values(last) else None))
    return fy_end, steps


def _year_rows(points: list[RevisionPoint]) -> list[dict]:
    fy_end, steps = _year_steps(points)
    return [_row(fy_end, step) for step in steps if step.kind != UNCHANGED]


def step_of(points: list[RevisionPoint], point: RevisionPoint) -> RevisionStep | None:
    _, steps = _year_steps([p for p in points if _year_of(p) == _year_of(point)])
    return next((step for step in steps if step.point is point), None)


def revision_rows(points: list[RevisionPoint], years: int) -> list[dict]:
    by_year: dict[tuple[int, int], list[RevisionPoint]] = {}
    for p in points:
        by_year.setdefault(_year_of(p), []).append(p)
    groups = [g for g in (_year_rows(by_year[ym]) for ym in sorted(by_year)) if g]
    return [r for g in (groups[-years:] if years > 0 else []) for r in g]
