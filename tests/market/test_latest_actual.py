from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from app.api.earnings import _latest_statement

LAST_FY, THIS_FY = date(2026, 5, 31), date(2027, 5, 31)


def _st(no: str, day: str, period: str, fy_end: date, sales: float = 100.0) -> SimpleNamespace:
    return SimpleNamespace(
        disclosure_no=no, disclosed_date=date.fromisoformat(day), disclosed_time="15:30:00", type_of_period=period,
        type_of_document=f"{period}FinancialStatements_Consolidated_JP", fiscal_year_end=fy_end,
        net_sales=sales, operating_profit=sales, ordinary_profit=sales, profit=sales)


ANNUAL = _st("1", "2026-07-16", "FY", LAST_FY)
FIRST_QUARTER = _st("2", "2026-10-15", "1Q", THIS_FY, 30.0)


@pytest.mark.parametrize("later,want", [
    ([], "2"),
    ([_st("3", "2026-11-16", "FY", LAST_FY, 90.0)], "2"),
    ([_st("3", "2026-11-16", "1Q", THIS_FY, 28.0)], "3"),
    ([_st("3", "2026-11-16", "1Q", THIS_FY, 30.0)], "2"),
    ([_st("3", "2026-11-16", "1Q", THIS_FY, 28.0), _st("4", "2026-11-16", "FY", LAST_FY, 90.0)], "3"),
    ([_st("3", "2027-01-14", "2Q", THIS_FY, 60.0), _st("4", "2027-01-20", "1Q", THIS_FY, 28.0)], "3"),
])
def test_latest_report_is_the_newest_period_not_the_newest_filing(later, want) -> None:
    assert _latest_statement([ANNUAL, FIRST_QUARTER, *later]).disclosure_no == want
