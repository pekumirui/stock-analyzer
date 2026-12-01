from __future__ import annotations

import os
from datetime import date, timedelta
from itertools import combinations, product

import pytest

os.environ.setdefault("JQUANTS_API_KEY", "test-key")

from app.db import SessionLocal
from app.models import EarningsDatePub, Statement

TODAY = date(2026, 11, 13)
YESTERDAY = TODAY - timedelta(days=1)
THIS_FY = date(2027, 3, 31)
LAST_FY = date(2026, 3, 31)
FQS = ("1Q", "2Q", "3Q", "FY")
PERIODS = ("1Q", "2Q", "3Q", "4Q", "5Q", "FY")
DOCUMENTS = (
    "1QFinancialStatements_Consolidated_JP",
    "2QFinancialStatements_Consolidated_JP",
    "3QFinancialStatements_Consolidated_JP",
    "FYFinancialStatements_Consolidated_JP",
    "OtherPeriodFinancialStatements_Consolidated_JP",
    "EarnForecastRevision",
    "DividendForecastRevision",
)
PAIR_DOCS = (
    ("1Q", "1QFinancialStatements_Consolidated_JP"),
    ("2Q", "2QFinancialStatements_Consolidated_JP"),
    ("3Q", "3QFinancialStatements_Consolidated_JP"),
    ("FY", "FYFinancialStatements_Consolidated_JP"),
    ("FY", "EarnForecastRevision"),
)


def _disclosure_sets():
    yield ()
    for period, document, fy_end, day in product(PERIODS, DOCUMENTS, (THIS_FY, LAST_FY), (TODAY, YESTERDAY)):
        yield ((period, document, fy_end, day),)
    for a, b in combinations(PAIR_DOCS, 2):
        yield ((*a, THIS_FY, TODAY), (*b, THIS_FY, TODAY))


def _schedule_sets():
    for n in range(1, len(FQS) + 1):
        yield from combinations(FQS, n)


def _is_report(document: str) -> bool:
    return "FinancialStatements" in document


def _reports_quarter(fq: str, period: str, document: str, day: date) -> bool:
    if day != TODAY or not _is_report(document):
        return False
    return document.startswith(fq + "FinancialStatements") or period == fq


CASES = [
    (f"{1000 + i:04d}0", fqs, docs)
    for i, (fqs, docs) in enumerate(product(_schedule_sets(), _disclosure_sets()))
]


def _expected():
    pending: dict[str, list[str]] = {}
    reported: set[str] = set()
    for code, fqs, docs in CASES:
        left = [fq for fq in fqs if not any(_reports_quarter(fq, *doc[:2], doc[3]) for doc in docs)]
        if left:
            pending[code] = left
        if any(day == TODAY and _is_report(document) for _, document, _, day in docs):
            reported.add(code)
    return pending, reported


@pytest.fixture(scope="module")
def seeded():
    db = SessionLocal()
    try:
        for code, fqs, docs in CASES:
            for fq in fqs:
                db.add(EarningsDatePub(code=code, fq_name=fq, pub_date=date(2026, 9, 30),
                                       sch_date=TODAY, fye="0331", co_name=code))
            for k, (period, document, fy_end, day) in enumerate(docs):
                sales = 1_000_000 * (k + 1) if _is_report(document) else None
                db.add(Statement(
                    disclosure_no=f"{code}-{k}", code=code, disclosed_date=day, disclosed_time="15:00",
                    type_of_period=period, type_of_document=document, fiscal_year_end=fy_end,
                    net_sales=sales, operating_profit=sales, ordinary_profit=sales, profit=sales,
                    fy_net_sales=None if sales else 9_000_000, is_revision=False,
                ))
        db.commit()
    finally:
        db.close()
    return _expected()


def test_the_list_keeps_a_scheduled_quarter_until_that_quarter_is_reported(c, seeded) -> None:
    pending, reported = seeded
    body = c.get("/api/earnings", params={"date": TODAY.isoformat(), "today": TODAY.isoformat()}).json()
    got = {row["code"]: [p["fq"] for p in row["periods"]] for row in body["scheduled"]}
    wrong = sorted(
        (code, fqs, docs, pending.get(code), got.get(code))
        for code, fqs, docs in CASES if pending.get(code) != got.get(code)
    )
    assert wrong == []
    assert {row["code"] for row in body["actuals"]} == reported
    assert body["kind"] == "mixed"


def test_the_calendar_counts_the_same_pending_issuers(c, seeded) -> None:
    pending, reported = seeded
    body = c.get("/api/earnings/calendar", params={"month": "2026-11", "today": TODAY.isoformat()}).json()
    assert body[TODAY.isoformat()] == {"kind": "mixed", "n": len(reported), "pending": len(pending)}


def test_the_cases_cover_the_mislabeled_and_the_other_quarter_reports(seeded) -> None:
    pending, _ = seeded
    by_docs = {(fqs, docs): code for code, fqs, docs in CASES}
    other_quarter = by_docs[(("2Q",), (("1Q", "1QFinancialStatements_Consolidated_JP", THIS_FY, TODAY),))]
    period_wrong = by_docs[(("3Q",), (("2Q", "3QFinancialStatements_Consolidated_JP", THIS_FY, TODAY),))]
    head_wrong = by_docs[(("2Q",), (("2Q", "3QFinancialStatements_Consolidated_JP", THIS_FY, TODAY),))]
    revision = by_docs[(("FY",), (("FY", "EarnForecastRevision", THIS_FY, TODAY),))]
    transition = by_docs[(("FY",), (("4Q", "OtherPeriodFinancialStatements_Consolidated_JP", THIS_FY, TODAY),))]
    assert pending.get(other_quarter) == ["2Q"]
    assert period_wrong not in pending
    assert head_wrong not in pending
    assert pending.get(revision) == ["FY"]
    assert pending.get(transition) == ["FY"]
    assert len(CASES) == 15 * (1 + len(PERIODS) * len(DOCUMENTS) * 2 * 2 + 10)
