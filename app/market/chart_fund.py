from __future__ import annotations

from bisect import bisect_right
from datetime import date, timedelta
from math import log

from ..config import EARNINGS_PARAMS as EP
from ..models import Statement
from .analytics import ORDER, disclosure_order, find_statement, is_actual, is_after_close, is_consolidated, shift_year, single_from
from .forecasts import CORRECTION, REPORT, REVISION, Withdrawn, forecast_points
from .reported import ProfitPerShare
from .withdrawals import withdrawn_items


def _ttm_op(hist: list[Statement], s: Statement, tol: int) -> float | None:
    if s.operating_profit is None:
        return None
    if ORDER[s.type_of_period] == 4:
        return s.operating_profit
    prev_fy_end = shift_year(s.fiscal_year_end, -1)
    pfy = find_statement(hist, prev_fy_end, "FY", tol)
    psame = find_statement(hist, prev_fy_end, s.type_of_period, tol)
    if pfy is None or psame is None or pfy.operating_profit is None or psame.operating_profit is None:
        return None
    return s.operating_profit + pfy.operating_profit - psame.operating_profit


def _starts(d: date, t: str | None, days: list[date]) -> date:
    if not is_after_close(d, t):
        return d
    i = bisect_right(days, d)
    return days[i] if i < len(days) else d + timedelta(days=1)


SPLIT_LOOKAHEAD_DAYS = 180
STANDARD_FY_MIN_DAYS = 330
STANDARD_FY_MAX_DAYS = 400


def adjust_per_share(eps: float | None, d: date, days: list[date], factors: list[float],
             prev: float | None) -> float | None:
    if eps is None:
        return None
    after = [(days[i], factors[i]) for i in range(bisect_right(days, d), len(days))
             if factors[i] not in (None, 1.0)]
    full = 1.0
    for _, f in after:
        full *= f
    cands, skip = [eps * full], 1.0
    for ex, f in after:
        if (ex - d).days > SPLIT_LOOKAHEAD_DAYS:
            break
        skip *= f
        cands.append(eps * full / skip)
    if prev and prev > 0 and eps > 0 and len(cands) > 1:
        return round(min(cands, key=lambda x: abs(log(x / prev))), 2)
    return round(cands[0], 2)


def fund_steps(stmts: list[Statement], days: list[date], factors: list[float],
               withdrawn: Withdrawn = withdrawn_items) -> dict:
    tol = EP["fy_match_tol_days"]
    for s in stmts:
        if not hasattr(s, "gross_profit"):
            s.gross_profit = None
    hist: list[Statement] = []
    per_share = ProfitPerShare()
    op_q = op_ttm = None
    out: dict[str, list] = {"t": [], "eps": [], "op_q": [], "op_ttm": []}
    for p in forecast_points(stmts, withdrawn):
        s = p.statement
        hist.append(s)
        per_share.add(s, p.raw)
        if p.role in (REPORT, CORRECTION):
            q = single_from(hist, s, tol)
            op_q = q["operating_profit"] if q else None
            op_ttm = _ttm_op(hist, s, tol)
        elif p.role != REVISION or not p.touched & {"eps", "profit"}:
            continue
        exact = per_share.eps(p.values["profit"])
        start = _starts(s.disclosed_date, s.disclosed_time, days).isoformat()
        if out["t"] and start < out["t"][-1]:
            start = out["t"][-1]
        prev_eps = next((x for x in reversed(out["eps"]) if x is not None), None)
        eps = exact or p.values["eps"]
        adj_eps = adjust_per_share(eps.value, eps.disclosed_date, days, factors, None if exact else prev_eps)
        row = (adj_eps, op_q, op_ttm)
        if out["t"] and out["t"][-1] == start:
            for k, v in zip(("eps", "op_q", "op_ttm"), row):
                out[k][-1] = v
            continue
        if out["t"] and (out["eps"][-1], out["op_q"][-1], out["op_ttm"][-1]) == row:
            continue
        out["t"].append(start)
        for k, v in zip(("eps", "op_q", "op_ttm"), row):
            out[k].append(v)
    return out


def actual_fy_eps(stmts: list[Statement], days: list[date], factors: list[float]) -> list[dict]:
    chosen: dict[date, Statement] = {}
    for s in stmts:
        if not is_actual(s) or ORDER.get(s.type_of_period or "") != 4:
            continue
        if not s.fiscal_year_start or not s.fiscal_year_end or not s.disclosed_date:
            continue
        span = (s.fiscal_year_end - s.fiscal_year_start).days
        if not STANDARD_FY_MIN_DAYS <= span <= STANDARD_FY_MAX_DAYS:
            continue
        prev = chosen.get(s.fiscal_year_end)
        if prev is None or (is_consolidated(s), disclosure_order(s)) > (is_consolidated(prev), disclosure_order(prev)):
            chosen[s.fiscal_year_end] = s
    out = []
    for end in sorted(chosen):
        s = chosen[end]
        out.append({
            "start": s.fiscal_year_start.isoformat(),
            "end": end.isoformat(),
            "disclosed": s.disclosed_date.isoformat(),
            "eps": adjust_per_share(s.eps, s.disclosed_date, days, factors, None),
        })
    return out
