from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from app.api.earnings import _latest_statement
from app.db import SessionLocal
from app.models import Statement, Stock

LAST_FY, THIS_FY = date(2026, 5, 31), date(2027, 5, 31)


PERIOD_ENDS = {("FY", LAST_FY): LAST_FY, ("1Q", THIS_FY): date(2026, 8, 31), ("2Q", THIS_FY): date(2026, 11, 30)}


def _st(no: str, day: str, period: str, fy_end: date, sales: float = 100.0, period_end: date | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        period_end=period_end or PERIOD_ENDS[(period, fy_end)],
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


def test_shortened_fiscal_year_is_newer_than_the_quarter_before_it() -> None:
    third = _st("1", "2024-06-12", "3Q", date(2024, 7, 31), 70.0, date(2024, 4, 30))
    annual = _st("2", "2024-08-09", "FY", date(2024, 6, 30), 90.0, date(2024, 6, 30))
    assert _latest_statement([third, annual]).disclosure_no == "2"


def _row(code: str, no: str, day: str, period: str, start: date, end: date, fy_end: date, sales: float) -> Statement:
    return Statement(code=code, disclosure_no=no, disclosed_date=date.fromisoformat(day), disclosed_time="15:30:00",
                     type_of_period=period, type_of_document=f"{period}FinancialStatements_Consolidated_JP",
                     period_start=start, period_end=end, fiscal_year_start=start, fiscal_year_end=fy_end,
                     net_sales=sales, operating_profit=sales / 10, ordinary_profit=sales / 10, profit=sales / 20,
                     is_revision=False, raw_json="{}")


def _seed(code: str, *rows: Statement) -> None:
    db = SessionLocal()
    try:
        db.add(Stock(code=code, name="訂正の後の工業"))
        db.add_all(rows)
        db.commit()
    finally:
        db.close()


def _corrected(code: str) -> list[Statement]:
    last, this = date(2025, 6, 1), date(2026, 6, 1)
    return [_row(code, f"{code}-1", "2026-07-16", "FY", last, LAST_FY, LAST_FY, 100e6),
            _row(code, f"{code}-2", "2026-10-15", "1Q", this, date(2026, 8, 31), THIS_FY, 30e6),
            _row(code, f"{code}-3", "2026-11-16", "FY", last, LAST_FY, LAST_FY, 90e6)]


def test_detail_opens_the_newest_period_and_uses_later_corrections(c) -> None:
    _seed("98810", *_corrected("98810"))
    d = c.get("/api/earnings/detail/98810").json()
    assert (d["disclosure_no"], d["period"]) == ("98810-2", "1Q")
    assert [r["values"]["net_sales"] for r in d["cumulative"] if r["kind"] == "actual_fy_prev"] == [90e6]


def test_detail_of_a_chosen_disclosure_stays_as_of_that_day(c) -> None:
    _seed("98820", *_corrected("98820"))
    d = c.get("/api/earnings/detail/98820?disclosure_no=98820-2").json()
    assert [r["values"]["net_sales"] for r in d["cumulative"] if r["kind"] == "actual_fy_prev"] == [100e6]
    assert c.get("/api/earnings/detail/98820?disclosure_no=98820-3").json()["period"] == "FY"


def test_detail_ignores_corrections_after_as_of(c) -> None:
    _seed("98830", *_corrected("98830"))
    d = c.get("/api/earnings/detail/98830?as_of=2026-11-01").json()
    assert d["disclosure_no"] == "98830-2"
    assert [r["values"]["net_sales"] for r in d["cumulative"] if r["kind"] == "actual_fy_prev"] == [100e6]


def _revised_after_the_third_quarter(code: str) -> list[Statement]:
    last, this, end = date(2025, 1, 1), date(2026, 1, 1), date(2026, 12, 31)
    annual = _row(code, f"{code}-1", "2026-02-13", "FY", last, date(2025, 12, 31), date(2025, 12, 31), 851e6)
    annual.raw_json = json.dumps({"NxFSales": "1080000000", "NxFOP": "161000000"})
    third = _row(code, f"{code}-2", "2026-11-12", "3Q", this, date(2026, 9, 30), end, 490e6)
    third.fy_net_sales, third.fy_operating_profit = 1080e6, 161e6
    third.raw_json = json.dumps({"FSales": "1080000000", "FOP": "161000000"})
    revision = Statement(code=code, disclosure_no=f"{code}-3", disclosed_date=date(2026, 12, 23), disclosed_time="16:30:00",
                         type_of_period="FY", type_of_document="EarnForecastRevision", fiscal_year_start=this,
                         fiscal_year_end=end, period_end=end, fy_net_sales=852e6, fy_operating_profit=37e6,
                         is_revision=True, raw_json=json.dumps({"FSales": "852000000", "FOP": "37000000"}))
    return [annual, third, revision]


@pytest.mark.parametrize("code,as_of,revised", [
    ("98840", None, [161e6, 37e6]),
    ("98850", "2026-12-23T16:29", [161e6]),
    ("98860", "2026-12-23T16:30", [161e6, 37e6]),
])
def test_revision_after_the_last_report_is_in_the_history_but_not_in_the_report_rows(c, code, as_of, revised) -> None:
    _seed(code, *_revised_after_the_third_quarter(code))
    d = c.get(f"/api/earnings/detail/{code}", params={"as_of": as_of} if as_of else {}).json()
    assert d["disclosure_no"] == f"{code}-2"
    assert [r["values"]["operating_profit"] for r in d["revisions"] if r["kind"].startswith("forecast")] == revised
    assert [r["values"]["operating_profit"] for r in d["cumulative"] if r["kind"] == "forecast_fy"] == [161e6]
