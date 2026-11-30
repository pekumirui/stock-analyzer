from __future__ import annotations

import itertools
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from fastapi.testclient import TestClient

from app.main import app
from app.monthly.ingest import plan_column_years

ELEMENT = "売上高"
MAX_COLUMNS = 13
DISCLOSED = date(2020, 6, 1)


@dataclass(frozen=True)
class Table:
    as_of: date
    fy_end_month: int
    columns: tuple[tuple[int, int], ...]
    last_value: int

    @property
    def months(self) -> list[int]:
        return [m for _y, m in self.columns]

    @property
    def years(self) -> list[int]:
        return [y for y, _m in self.columns]

    def __str__(self) -> str:
        return (f"fy_end={self.fy_end_month} as_of={self.as_of} months={self.months} "
                f"values_to_col={self.last_value}")


def _shift(year: int, month: int, by: int) -> tuple[int, int]:
    n = year * 12 + month - 1 + by
    return n // 12, n % 12 + 1


def tables(lags: tuple[int, ...], widths: tuple[int, ...]) -> Iterator[Table]:
    for as_of_month, lag, n, fiscal in itertools.product(range(1, 13), lags, widths, (True, False)):
        as_of = date(2026, as_of_month, 10)
        latest = _shift(as_of.year, as_of.month, -lag)
        for last_value in range(n):
            columns = tuple(_shift(*latest, i - last_value) for i in range(n))
            start = columns[0][1]
            fy_end_month = (start - 2) % 12 + 1 if fiscal else (start + 4) % 12 + 1
            yield Table(as_of, fy_end_month, columns, last_value)


def _code(fy_end_month: int) -> str:
    return f"{87000 + fy_end_month * 10:05d}"


def _setup_stocks() -> None:
    from app.db import SessionLocal
    from app.models import Statement, Stock

    db = SessionLocal()
    try:
        for fy_end_month in range(1, 13):
            code = _code(fy_end_month)
            if db.get(Stock, code) is None:
                db.add(Stock(code=code, name=f"決算{fy_end_month}月"))
                db.add(Statement(
                    disclosure_no=f"fy-{code}", code=code, disclosed_date=DISCLOSED,
                    fiscal_year_end=date(2020, fy_end_month, 1),
                ))
        db.commit()
    finally:
        db.close()


def _body(t: Table, null_tail: bool) -> dict:
    months = t.months
    if null_tail:
        values: object = [100.0 + i if i <= t.last_value else None for i in range(len(months))]
    else:
        unique = len(set(months)) == len(months)
        values = {str(months[i] if unique else i): 100.0 + i for i in range(t.last_value + 1)}
    return {
        "months": months,
        "rows": [{"element": ELEMENT, "unit": "number", "values": values}],
        "as_of": t.as_of.isoformat(),
        "dry_run": True,
    }


def _mapped_years(body: dict, months: list[int]) -> list[int]:
    mapping = body["mapping"]
    if isinstance(mapping, dict):
        return [mapping[str(m)] for m in months]
    return [item["year"] for item in mapping]


def _expected_updated(t: Table, null_tail: bool) -> list[dict]:
    written = len(t.columns) if null_tail else t.last_value + 1
    by_year: dict[int, list[int]] = defaultdict(list)
    for year, month in t.columns[:written]:
        by_year[year].append(month)
    return [{"year": y, "element": ELEMENT, "months": by_year[y]} for y in sorted(by_year)]


def _report(bad: list[str], limit: int = 5) -> list[str]:
    return bad[:limit] + ([f"... {len(bad)} cases"] if len(bad) > limit else [])


def api_mismatches(cases: list[Table]) -> list[str]:
    _setup_stocks()
    bad: list[str] = []
    with TestClient(app) as client:
        for t, null_tail in itertools.product(cases, (True, False)):
            r = client.post(f"/api/v1/tables/{_code(t.fy_end_month)}/ingest", json=_body(t, null_tail))
            if r.status_code == 200:
                body = r.json()
                got_years = _mapped_years(body, t.months)
                if got_years == t.years and body["updated"] == _expected_updated(t, null_tail):
                    continue
                got = f"years={got_years}"
            else:
                got = f"{r.status_code} {r.json()['error']['code']}"
            bad.append(f"{t} {'null-tail' if null_tail else 'keyed'}: want years={t.years} got {got}")
    return _report(bad)


def plan_mismatches(cases: list[Table]) -> list[str]:
    bad: list[str] = []
    for t in cases:
        _layout, mapping = plan_column_years(t.months, t.fy_end_month, t.as_of, last_value_col=t.last_value)
        got = [y for _m, y in mapping]
        if got != t.years:
            bad.append(f"{t}: want years={t.years} got {got}")
    return _report(bad)


def test_every_table_takes_its_years_from_the_rightmost_column_with_a_value() -> None:
    cases = list(tables(lags=(0, 1, 2), widths=tuple(range(1, MAX_COLUMNS + 1))))
    assert len(cases) == 12 * 3 * 2 * sum(range(1, MAX_COLUMNS + 1))
    assert plan_mismatches(cases) == []


def test_an_ingested_full_table_takes_its_years_from_the_rightmost_column_with_a_value() -> None:
    cases = list(tables(lags=(1,), widths=(12, 13)))
    assert len(cases) == 12 * 2 * 25
    assert api_mismatches(cases) == []


def test_an_ingested_table_without_any_value_is_rejected() -> None:
    _setup_stocks()
    r = TestClient(app).post(f"/api/v1/tables/{_code(3)}/ingest", json={
        "months": [4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3],
        "rows": [{"element": ELEMENT, "unit": "number", "values": [None] * 12}],
        "as_of": "2025-12-05",
        "dry_run": True,
    })
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "INVALID_PARAM"
