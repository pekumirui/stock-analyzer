from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy.orm import Session

from ..config import EARNINGS_PARAMS as EP
from ..models import FORECAST_ITEMS, Statement
from ..revisions import ACTUAL, FORECAST, WITHDRAWN, RevisionPoint, revision_growth, step_of
from .analytics import (FORECAST_KEYS, MID_PERIODS, _scale_eps, align_eps, current_statement, forecast_bounds,
                        forecast_move, history_rows, is_actual, is_quarter_flash_revision, metrics, next_year_end,
                        progress_map, split_factors, statement_history)
from .forecasts import (CORRECTION, FIRST_HALF, FULL_YEAR, IGNORED, REPORT, ForecastPoint, ForecastSpan, Sourced,
                        current_forecast, forecast_points, next_forecast)
from .withdrawals import Withdrawn, no_withdrawals, withdrawn_items

ANNUAL_REPORT_PERIODS = ("FY", "4Q")
HISTORY_DAYS = 366 * (EP["revision_history_years"] + 1)


def _is_next_year(p: ForecastPoint) -> bool:
    return p.role in (REPORT, CORRECTION) and (p.statement.type_of_document or "").startswith("FY")


def forecast_year(p: ForecastPoint) -> date | None:
    s = p.statement
    return next_year_end(p.raw, s.fiscal_year_end) if _is_next_year(p) else s.fiscal_year_end


def stated_eps(p: ForecastPoint, withdrawn: frozenset[str], span: ForecastSpan = FULL_YEAR) -> Sourced:
    stated = next_forecast(p.raw, span) if _is_next_year(p) else current_forecast(p.statement, span)
    value = None if "eps" in withdrawn else stated["eps"]
    return Sourced(value, p.stated["eps"].disclosure_no, p.stated["eps"].disclosed_date)


def _year_values(state: dict[str, Sourced], by_no: dict) -> dict[str, float | None]:
    out = {k: state[k].value if k in state else None for k in FORECAST_KEYS}
    eps = state.get("eps")
    if eps is not None and eps.value is not None:
        source = by_no.get(eps.disclosure_no)
        _scale_eps(out, getattr(source, "fc_eps_scale", 1.0))
    return out


def statement_points(hist: list[Statement], withdrawn: Withdrawn = withdrawn_items,
                     span: ForecastSpan = FULL_YEAR) -> list[RevisionPoint]:
    by_no = {s.disclosure_no: s for s in hist}
    years: dict[date, dict[str, Sourced]] = {}
    points = []
    for p in forecast_points(hist, withdrawn, span):
        s = p.statement
        order = (s.disclosed_time or "", s.disclosure_no or "")
        if s.type_of_period in ANNUAL_REPORT_PERIODS and is_actual(s) and s.fiscal_year_end:
            points.append(RevisionPoint(s.fiscal_year_end, ACTUAL, s.disclosed_date, metrics(s), order))
        items = p.touched & set(FORECAST_ITEMS)
        fy_end = forecast_year(p)
        if p.role == IGNORED or not items or fy_end is None:
            continue
        state = years.setdefault(fy_end, {})
        if p.role == REPORT:
            state.clear()
        state.update({k: p.stated[k] for k in items})
        gone = withdrawn(s) & items
        if "eps" in items:
            state["eps"] = stated_eps(p, gone, span)
        kind = WITHDRAWN if gone else FORECAST
        points.append(RevisionPoint(fy_end, kind, s.disclosed_date, _year_values(state, by_no), order))
    return points


def jquants_points(db: Session, stmt: Statement, as_of: datetime | None = None,
                   upto: date | None = None) -> list[RevisionPoint]:
    hist = statement_history(db, stmt.code, upto or stmt.disclosed_date,
                             HISTORY_DAYS, with_raw_json=True, as_of=as_of)
    return statement_points(hist)


RevisionScope = Literal["fy", "h"]
RevisionMark = Literal["up", "down", "revised", "withdrawn"]


@dataclass(frozen=True)
class ForecastChange:
    scope: RevisionScope
    mark: RevisionMark
    fy_end: date
    values: dict[str, float | None]
    prev: dict[str, float | None] | None
    growth: dict | None
    op_pct: float | None
    bounds: dict[str, list[float]]


def revision_scope(s) -> RevisionScope | None:
    if s.type_of_document != "EarnForecastRevision" or is_quarter_flash_revision(s):
        return None
    if withdrawn_items(s) & set(FORECAST_ITEMS) or any(v is not None for v in current_forecast(s).values()):
        return "fy"
    return "h" if any(v is not None for v in current_forecast(s, FIRST_HALF).values()) else None


def forecast_change(hist: list, stmt) -> ForecastChange | None:
    scope = revision_scope(stmt)
    if scope is None:
        return None
    span = FULL_YEAR if scope == "fy" else FIRST_HALF
    points = statement_points(hist, withdrawn_items if scope == "fy" else no_withdrawals, span)
    point = next((p for p in points if p.kind != ACTUAL and p.order[1] == stmt.disclosure_no), None)
    if point is None:
        return None
    step = step_of(points, point)
    prev = step.prev if step else None
    move = forecast_move(point.values["operating_profit"], prev["operating_profit"]) if prev else None
    mark = "withdrawn" if point.kind == WITHDRAWN else move["direction"] if move else "revised"
    return ForecastChange(scope, mark, point.fy_end, point.values, prev, revision_growth(point.values, prev),
                          move["pct"] if move else None, forecast_bounds(stmt, span.current_keys))


def revision_progress(hist: list, report, change: ForecastChange) -> dict | None:
    if (change.scope != "fy" or change.mark == "withdrawn" or report is None
            or report.type_of_period not in MID_PERIODS or report.fiscal_year_end != change.fy_end):
        return None
    actual = metrics(current_statement(hist, report))
    return {"cur": progress_map(actual, change.values), "prev": progress_map(actual, change.prev)}


def revision_histories(db: Session, codes, day: date) -> dict[str, list]:
    since = day - timedelta(days=HISTORY_DAYS)
    hist_by_code = history_rows(db, Statement.__table__.columns, Statement.code.in_(codes),
                                Statement.disclosed_date <= day, Statement.disclosed_date >= since)
    splits = split_factors(db, codes, since, day)
    for code, hist in hist_by_code.items():
        align_eps(hist, splits.get(code, []), day)
    return hist_by_code
