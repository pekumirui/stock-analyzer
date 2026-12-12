from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.monthly.publications import assumed_months

FY = "99970"
NONE = "99960"


def _exec(sql: str, rows: list[dict]) -> None:
    db = SessionLocal()
    try:
        for row in rows:
            db.execute(text(sql), row)
        db.commit()
    finally:
        db.close()


def _pubs(code: str, rows: dict[tuple[int, int], str | None]) -> None:
    _exec(
        "INSERT INTO monthly_publications "
        "(code, year, month, published_on, published_time, basis, unknown_reason, confidence, recorded_at) "
        "VALUES (:c, :y, :m, :on, NULL, :b, :r, :conf, '2026-01-01 00:00:00')",
        [{"c": code, "y": y, "m": m, "on": on,
          "b": "tdnet" if on else "unknown", "r": None if on else "no_source",
          "conf": "exact" if on else "unknown"} for (y, m), on in rows.items()],
    )


@pytest.fixture(scope="module")
def db():
    _pubs(FY, {(2025, 3): "2025-04-30", (2026, 2): "2026-03-16", (2026, 3): "2026-04-30",
               (2026, 4): "2026-05-20", (2026, 7): "2026-08-17",
               (2025, 9): None, (2026, 8): None, (2026, 9): None, (2027, 3): None})
    _exec("INSERT INTO xbrl_filings (code, source, doc_id, doc_type, period_type, fiscal_year_end, submitted_at, "
          "is_amendment, raw_path, parse_status, created_at) VALUES (:c, 'tdnet', :d, :t, :p, :fy, "
          "'2026-05-01 15:00:00', 0, 'x', 'ok', '2026-05-01 15:00:00')",
          [{"c": FY, "d": "assumed-fy-2026", "t": "annual", "p": "FY", "fy": "2026-03-31"},
           {"c": FY, "d": "assumed-q2-2026", "t": "quarterly", "p": "Q2", "fy": "2026-09-30"}])
    _pubs(NONE, {(2026, 9): None})
    session = SessionLocal()
    yield session
    session.close()


def test_september_waits_twenty_days_the_longest_delay_outside_march_plus_margin(db) -> None:
    assert (FY, 2026, 9) not in assumed_months(db, datetime(2026, 10, 23, 23, 59, 59), [FY])
    assert (FY, 2026, 9) in assumed_months(db, datetime(2026, 10, 24), [FY])
    assert {(FY, 2026, 8), (FY, 2026, 9)} <= set(assumed_months(db, datetime(2026, 10, 29, 15, 29), [FY]))


def test_march_fiscal_year_end_waits_its_own_thirty_days_plus_margin(db) -> None:
    assert (FY, 2027, 3) not in assumed_months(db, datetime(2027, 5, 3, 23, 59, 59), [FY])
    assert (FY, 2027, 3) in assumed_months(db, datetime(2027, 5, 4), [FY])


def test_delays_published_after_as_of_still_count(db) -> None:
    assert (FY, 2025, 9) in assumed_months(db, datetime(2025, 10, 24), [FY])


def test_issuer_without_any_dated_month_stays_masked(db) -> None:
    assert assumed_months(db, datetime(2100, 1, 1), [NONE]) == []
