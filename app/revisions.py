from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .market.analytics import (FORECAST_KEYS, PL_KEYS, SIGNED, calendar_label, growth_cell, period_label,
                               shift_year)

FORECAST = "forecast"
ACTUAL = "actual"
WITHDRAWN = "withdrawn"
WITHDRAWN_ROW = "forecast_withdrawn"
INITIAL_WITHIN_DAYS = 100


@dataclass(frozen=True)
class RevisionPoint:
    fy_end: date
    kind: str
    disclosed: date
    values: dict
    order: tuple = field(default=())


def revision_cell(cur: float | None, prev: float | None, signed: bool = True) -> dict:
    if cur is not None and prev is not None and cur == prev:
        return {"pct": 0.0, "state": "flat"}
    return growth_cell(cur, prev, signed)


def _changed(a: dict, b: dict) -> bool:
    return any(a.get(k) != b.get(k) for k in PL_KEYS)


def _has_values(v: dict) -> bool:
    return any(v.get(k) is not None for k in PL_KEYS)


def _row(fy_end: date, kind: str, p: RevisionPoint, prev: dict | None) -> dict:
    values = {k: p.values.get(k) for k in FORECAST_KEYS}
    growth = None if prev is None else {
        k: revision_cell(values[k], prev.get(k), SIGNED[k]) for k in FORECAST_KEYS}
    return {"label": period_label(fy_end), "range": calendar_label(fy_end), "kind": kind,
            "fiscal_year_end": fy_end.isoformat(), "period": None,
            "disclosed_date": p.disclosed.isoformat(), "values": values, "growth": growth}


def _year_rows(points: list[RevisionPoint]) -> list[dict]:
    key = lambda p: (p.disclosed, p.order)
    actual = min((p for p in points if p.kind == ACTUAL and _has_values(p.values)),
                 key=key, default=None)
    fy_end = actual.fy_end if actual else max(p.fy_end for p in points)
    rows, last = [], None
    shown = [p for p in points if p.kind == WITHDRAWN or (p.kind == FORECAST and _has_values(p.values))]
    for p in sorted(shown, key=key):
        if actual is not None and key(p) >= key(actual):
            break
        if p.kind == WITHDRAWN:
            rows.append(_row(fy_end, WITHDRAWN_ROW, p, None))
        elif last is None:
            initial = p.disclosed <= shift_year(fy_end, -1) + timedelta(days=INITIAL_WITHIN_DAYS)
            rows.append(_row(fy_end, "forecast_initial" if initial else FORECAST, p, None))
        elif not _has_values(last):
            rows.append(_row(fy_end, FORECAST, p, None))
        elif _changed(p.values, last):
            rows.append(_row(fy_end, "forecast_revised", p, last))
        else:
            continue
        last = p.values
    if actual is not None:
        rows.append(_row(fy_end, "actual_fy", actual, last if last and _has_values(last) else None))
    return rows


def revision_rows(points: list[RevisionPoint], years: int) -> list[dict]:
    by_year: dict[tuple[int, int], list[RevisionPoint]] = {}
    for p in points:
        by_year.setdefault((p.fy_end.year, p.fy_end.month), []).append(p)
    groups = [g for g in (_year_rows(by_year[ym]) for ym in sorted(by_year)) if g]
    return [r for g in (groups[-years:] if years > 0 else []) for r in g]
