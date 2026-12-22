from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..models import DIVIDEND_ITEM
from .chart_fund import adjust_per_share, fund_steps
from .forecasts import Withdrawn, forecast_points, latest_forecast, num
from .reported import latest_book_value, latest_reported, newest_full_year
from .withdrawals import withdrawn_items


@dataclass(frozen=True)
class Valuation:
    eps: float | None
    dividend: float | None
    per: float | None
    pbr: float | None
    dividend_yield: float | None
    roe: float | None
    equity_ratio: float | None


def _per_share_now(value: float | None, disclosed: date | None, days: list[date],
                   factors: list[float]) -> float | None:
    if value is None or disclosed is None:
        return value
    return adjust_per_share(value, disclosed, days, factors, None)


def dividend_forecast(stmts: list, days: list[date], factors: list[float],
                      withdrawn: Withdrawn = withdrawn_items) -> float | None:
    div = latest_forecast(forecast_points(stmts, withdrawn), DIVIDEND_ITEM)
    return _per_share_now(div.value, div.disclosed_date, days, factors)


def _forward_eps(stmts: list, days: list[date], factors: list[float]) -> float | None:
    steps = fund_steps(stmts, days, factors)["eps"]
    return steps[-1] if steps else None


def _ratio(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b else None


def valuation(stmts: list, days: list[date], factors: list[float], close: float | None) -> Valuation:
    eps = _forward_eps(stmts, days, factors)
    dividend = dividend_forecast(stmts, days, factors)
    book = latest_book_value(stmts)
    bps = _per_share_now(book.value, book.disclosed_date, days, factors)
    return Valuation(
        eps=eps,
        dividend=dividend,
        per=_ratio(close, eps) if eps and eps > 0 else None,
        pbr=_ratio(close, bps) if bps and bps > 0 else None,
        dividend_yield=_ratio(dividend, close),
        roe=newest_full_year(stmts, "ROE").value,
        equity_ratio=latest_reported(stmts, lambda raw: num(raw, "EqAR")).value,
    )
