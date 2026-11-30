from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from itertools import combinations_with_replacement

import pytest

from app.db import SessionLocal
from app.holders import holder_page, stock_holders
from app.models import LargeHolding, LargeHoldingReport

POINTS = (None, date(2026, 1, 10), date(2026, 3, 10))
FILINGS = (
    (date(2026, 4, 1), None),
    (date(2026, 5, 1), None),
    (date(2026, 5, 1), datetime(2026, 5, 1, 9)),
    (date(2026, 5, 1), datetime(2026, 5, 1, 15)),
)
INVALID = ({"is_latest": False}, {"withdrawn": True}, {"parse_status": "failed"})
SPECS = [(p, f, ok) for p in POINTS for f in FILINGS for ok in (True, False)]
MAX_REPORTS = 3
FILERS = 80
TODAY = date(2026, 6, 1)
FETCHED = datetime(2026, 6, 1, 12)


@dataclass(frozen=True)
class Report:
    doc_id: str
    point: date | None
    file_date: date
    submitted: datetime | None
    ok: bool
    ratio: float


@dataclass(frozen=True)
class Case:
    code: str
    filer: str
    reports: tuple[Report, ...]


def _cases() -> list[Case]:
    cases = []
    n = 0
    k = 0
    for size in range(1, MAX_REPORTS + 1):
        for combo in combinations_with_replacement(SPECS, size):
            reports = []
            for point, (filed, submitted), ok in combo:
                n += 1
                reports.append(Report(f"T{n:07d}", point, filed, submitted, ok, n / 100_000))
            cases.append(Case(f"{1000 + k // FILERS:04d}0", f"E{10000 + k % FILERS}", tuple(reports)))
            k += 1
    return cases


def current_holding(reports: tuple[Report, ...]) -> set[str]:
    valid = [r for r in reports if r.ok]
    if not valid:
        return set()
    dated = [r for r in valid if r.point is not None]
    if dated:
        newest = max(r.point for r in dated)
        valid = [r for r in dated if r.point == newest]
    last_day = max(r.file_date for r in valid)
    valid = [r for r in valid if r.file_date == last_day]
    timed = [r for r in valid if r.submitted is not None]
    if timed:
        last_time = max(r.submitted for r in timed)
        valid = [r for r in timed if r.submitted == last_time]
    return {r.doc_id for r in valid}


def _seed(cases: list[Case]) -> None:
    db = SessionLocal()
    try:
        for case in cases:
            for i, r in enumerate(case.reports):
                row = {
                    "doc_id": r.doc_id, "file_date": r.file_date, "submit_datetime": r.submitted,
                    "doc_type_code": "350", "form_code": "010002", "original_doc_id": r.doc_id,
                    "is_latest": True, "withdrawn": False, "parse_status": "parsed",
                    "fetched_at": FETCHED, "is_amendment": False, "code": case.code,
                    "filer_edinet_code": case.filer, "filer_name": case.filer,
                    "obligation_date": r.point, "holding_ratio": r.ratio,
                    "holding_ratio_prev": r.ratio / 2, "shares_held": int(r.ratio * 100_000),
                }
                if not r.ok:
                    row.update(INVALID[i % len(INVALID)])
                db.add(LargeHoldingReport(**row))
                db.add(LargeHolding(
                    doc_id=r.doc_id, holder_no=1, edinet_code=case.filer, name=case.filer,
                    holding_ratio=r.ratio, holding_ratio_prev=r.ratio / 2,
                    shares_held=int(r.ratio * 100_000), purpose=r.doc_id,
                ))
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module")
def cases() -> list[Case]:
    built = _cases()
    _seed(built)
    return built


def _shown(case: Case, row: dict) -> Report:
    by_ratio = {r.ratio: r for r in case.reports}
    assert row["holding_ratio"] in by_ratio, (case, row)
    return by_ratio[row["holding_ratio"]]


def _same_report(case: Case, row: dict, pick: Report) -> list[str]:
    bad = []
    if row["obligation_date"] != (pick.point.isoformat() if pick.point else None):
        bad.append("obligation_date")
    if row["file_date"] != pick.file_date.isoformat():
        bad.append("file_date")
    if row["holding_ratio_prev"] != pick.ratio / 2:
        bad.append("holding_ratio_prev")
    if row["purpose"] != pick.doc_id:
        bad.append("purpose")
    if not row["history"] or row["history"][-1]["ratio"] != pick.ratio:
        bad.append("history")
    return bad


def test_case_count_is_bounded(cases) -> None:
    assert 2_000 < len(cases) < 5_000


def test_stock_tab_shows_the_report_with_the_newest_point(cases) -> None:
    db = SessionLocal()
    try:
        by_code: dict[str, list[Case]] = {}
        for case in cases:
            by_code.setdefault(case.code, []).append(case)
        wrong = []
        for code, group in by_code.items():
            shown = {x["filer_edinet_code"]: x for x in stock_holders(db, code, today=TODAY)["large_holders"]}
            for case in group:
                want = current_holding(case.reports)
                row = shown.get(case.filer)
                if not want:
                    if row is not None:
                        wrong.append((case, "shown"))
                    continue
                if row is None:
                    wrong.append((case, "missing"))
                    continue
                pick = _shown(case, row)
                if pick.doc_id not in want:
                    wrong.append((case, pick.doc_id))
                    continue
                bad = _same_report(case, row, pick)
                if bad:
                    wrong.append((case, bad))
    finally:
        db.close()
    assert wrong == []


def test_holder_page_shows_the_report_with_the_newest_point(cases) -> None:
    db = SessionLocal()
    try:
        by_filer: dict[str, list[Case]] = {}
        for case in cases:
            by_filer.setdefault(case.filer, []).append(case)
        wrong = []
        for filer, group in by_filer.items():
            page = holder_page(db, filer, today=TODAY)
            shown = {x["code"]: x for x in (page["holdings"] if page else [])}
            for case in group:
                want = current_holding(case.reports)
                row = shown.get(case.code)
                if not want:
                    if row is not None:
                        wrong.append((case, "shown"))
                    continue
                if row is None:
                    wrong.append((case, "missing"))
                    continue
                pick = _shown(case, row)
                if pick.doc_id not in want:
                    wrong.append((case, pick.doc_id))
                    continue
                if row["shares_held"] != int(pick.ratio * 100_000):
                    wrong.append((case, ["shares_held"]))
                bad = _same_report(case, row, pick)
                if bad:
                    wrong.append((case, bad))
    finally:
        db.close()
    assert wrong == []
