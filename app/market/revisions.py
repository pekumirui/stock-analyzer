from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Session

from ..config import EARNINGS_PARAMS as EP
from ..models import FORECAST_ITEMS, Statement
from ..revisions import ACTUAL, FORECAST, WITHDRAWN, RevisionPoint
from .analytics import FORECAST_KEYS, _scale_eps, is_actual, metrics, next_year_end, statement_history
from .forecasts import (CORRECTION, IGNORED, REPORT, ForecastPoint, Sourced, current_forecast, forecast_points,
                        next_forecast)
from .withdrawals import Withdrawn, withdrawn_items

ANNUAL_REPORT_PERIODS = ("FY", "4Q")


def _is_next_year(p: ForecastPoint) -> bool:
    return p.role in (REPORT, CORRECTION) and (p.statement.type_of_document or "").startswith("FY")


def forecast_year(p: ForecastPoint) -> date | None:
    s = p.statement
    return next_year_end(p.raw, s.fiscal_year_end) if _is_next_year(p) else s.fiscal_year_end


def stated_eps(p: ForecastPoint, withdrawn: frozenset[str]) -> Sourced:
    stated = next_forecast(p.raw) if _is_next_year(p) else current_forecast(p.statement)
    value = None if "eps" in withdrawn else stated["eps"]
    return Sourced(value, p.stated["eps"].disclosure_no, p.stated["eps"].disclosed_date)


def _year_values(state: dict[str, Sourced], by_no: dict) -> dict[str, float | None]:
    out = {k: state[k].value if k in state else None for k in FORECAST_KEYS}
    eps = state.get("eps")
    if eps is not None and eps.value is not None:
        source = by_no.get(eps.disclosure_no)
        _scale_eps(out, getattr(source, "fc_eps_scale", 1.0))
    return out


def statement_points(hist: list[Statement], withdrawn: Withdrawn = withdrawn_items) -> list[RevisionPoint]:
    by_no = {s.disclosure_no: s for s in hist}
    years: dict[date, dict[str, Sourced]] = {}
    points = []
    for p in forecast_points(hist, withdrawn):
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
            state["eps"] = stated_eps(p, gone)
        kind = WITHDRAWN if gone else FORECAST
        points.append(RevisionPoint(fy_end, kind, s.disclosed_date, _year_values(state, by_no), order))
    return points


def jquants_points(db: Session, stmt: Statement, as_of: datetime | None = None,
                   upto: date | None = None) -> list[RevisionPoint]:
    hist = statement_history(db, stmt.code, upto or stmt.disclosed_date,
                             366 * (EP["revision_history_years"] + 1), with_raw_json=True, as_of=as_of)
    return statement_points(hist)
