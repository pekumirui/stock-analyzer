from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.db import SessionLocal
from app.models import Statement, Stock

CODE = "99970"
FIRST, LAST = 2017, 2027
QUARTERS = (("1Q", 6, 30, -1), ("2Q", 9, 30, -1), ("3Q", 12, 31, -1), ("FY", 3, 31, 0))


@pytest.fixture(scope="module", autouse=True)
def _seed(_fresh_db_per_file):
    with SessionLocal() as db:
        db.add(Stock(code=CODE, name="十年電機"))
        for year in range(FIRST, LAST + 1):
            for n, (q, month, day, back) in enumerate(QUARTERS, 1):
                if year == LAST and n > 2:
                    break
                end = date(year + back, month, day)
                db.add(Statement(
                    disclosure_no=f"{year}{q}", code=CODE, disclosed_date=end + timedelta(days=40),
                    disclosed_time="15:30:00", type_of_period=q,
                    type_of_document=f"{q}FinancialStatements_Consolidated_IFRS",
                    fiscal_year_end=date(year, 3, 31), period_end=end, net_sales=1000.0 * n * (year - 2000),
                    operating_profit=100.0 * n * (year - 2000), profit=50.0 * n, eps=5.0 * n,
                    ordinary_profit=90.0 * n if year < 2020 else None, raw_json="{}"))
        db.commit()


def test_history_all_adds_older_periods_and_leaves_the_recent_ones_unchanged(c) -> None:
    recent = c.get(f"/api/earnings/detail/{CODE}").json()
    full = c.get(f"/api/earnings/detail/{CODE}", params={"history": "all"}).json()
    assert (len(recent["quarterly"]), len(recent["progress"])) == (12, 5)
    assert (len(full["quarterly"]), len(full["progress"])) == (42, 11)
    for key in ("quarterly", "cumulative", "progress"):
        n = len(recent[key])
        assert full[key][-n:] == recent[key], key
        ends = [r["disclosed_date"] for r in full[key] if r["kind"] in ("actual", "actual_current", "single")]
        assert ends == sorted(ends)
    assert full["quarterly"][0]["label"].startswith("FY17.3")
    assert recent["notes"] == full["notes"]
    assert recent["notes"]["no_ordinary"]


def test_history_takes_only_the_two_values(c) -> None:
    assert c.get(f"/api/earnings/detail/{CODE}", params={"history": "10"}).status_code == 422
