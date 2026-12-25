from datetime import date
from itertools import combinations, permutations
from types import SimpleNamespace

import pytest

from app.api.earnings import _latest_statement
from app.fin_model.actuals import _latest_actual
from app.market.analytics import PL_KEYS, report_order
from app.market.reported import latest_reported


def _doc(no: str, day: date, period: str, period_end: date, fy_end: date, clock: str | None = "15:30:00",
         kind: str = "FinancialStatements_Consolidated_JP"):
    return SimpleNamespace(
        disclosure_no=no, disclosed_date=day, disclosed_time=clock, type_of_period=period, period_end=period_end,
        fiscal_year_end=fy_end, type_of_document=f"{period}{kind}", raw_json=f'{{"BPS": "{int(no)}"}}',
        **dict.fromkeys(PL_KEYS, float(no)))


Q3 = _doc("1", date(2024, 6, 12), "3Q", date(2024, 4, 30), date(2024, 7, 31))
SHORT_FY = _doc("2", date(2024, 8, 9), "FY", date(2024, 6, 30), date(2024, 6, 30))
Q3_CORRECTED = _doc("3", date(2024, 9, 2), "3Q", date(2024, 4, 30), date(2024, 7, 31))
FY_CORRECTED_LATER_THAT_DAY = _doc("4", date(2024, 8, 9), "FY", date(2024, 6, 30), date(2024, 6, 30), "17:00:00")
NEXT_Q1 = _doc("5", date(2024, 11, 14), "1Q", date(2024, 9, 30), date(2025, 6, 30))
OLD_FY_CORRECTED = _doc("6", date(2024, 12, 2), "FY", date(2023, 7, 31), date(2023, 7, 31))
NEWEST_LAST = (OLD_FY_CORRECTED, Q3, Q3_CORRECTED, SHORT_FY, FY_CORRECTED_LATER_THAT_DAY, NEXT_Q1)


@pytest.mark.parametrize("size", range(1, len(NEWEST_LAST) + 1))
def test_every_reader_picks_the_same_latest_report_in_any_order(size):
    for docs in combinations(NEWEST_LAST, size):
        want = docs[-1].disclosure_no
        for hist in map(list, permutations(docs)):
            assert _latest_statement(hist).disclosure_no == want
            assert _latest_actual(hist).disclosure_no == want
            assert latest_reported(hist, lambda raw: float(raw["BPS"])).disclosure_no == want


def test_report_without_dates_comes_first():
    undated = _doc("9", date(2025, 1, 1), "FY", None, None)
    assert max([undated, Q3], key=report_order) is Q3
