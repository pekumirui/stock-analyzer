from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.monthly._common import _ensure_element
from app.db import SessionLocal, insert_absent, run_sqlite_write
from app.main import app
from app.models import MonthlyElement, MonthlyIssuer, MonthlyTable, Statement, Stock

YEAR = 2026
_synth = 60720


def _unique_code() -> str:
    global _synth
    code = f"{_synth:05d}"
    _synth += 10
    return code


def _fail(msg: object) -> None:
    raise SystemExit(str(msg))


def _expect(resp, status: int, label: str) -> None:
    if resp.status_code != status:
        _fail(f"{label}: {resp.status_code} {resp.text[:400]}")


def _ensure_stock(code: str, name: str | None = None) -> None:
    db = SessionLocal()
    try:
        if db.get(Stock, code) is None:
            db.add(Stock(code=code, name=name or code))
            db.commit()
    finally:
        db.close()


def _add_fy_end(code: str, disclosed: date, fy_end: date, disclosure_no: str) -> None:
    _ensure_stock(code)
    db = SessionLocal()
    try:
        db.add(Statement(
            disclosure_no=disclosure_no,
            code=code,
            disclosed_date=disclosed,
            fiscal_year_end=fy_end,
        ))
        db.commit()
    finally:
        db.close()


def _ingest_body(element: str, value: float) -> dict:
    return {
        "months": [11],
        "as_of": "2026-12-01",
        "rows": [{"element": element, "unit": "number", "values": {"11": value}}],
    }


def test_insert_absent_monthly_table_is_idempotent() -> None:
    code = _unique_code()
    _ensure_stock(code)
    db = SessionLocal()
    try:
        first = insert_absent(db, MonthlyTable, {"code": code, "year": YEAR})
        second = insert_absent(db, MonthlyTable, {"code": code, "year": YEAR})
        db.commit()
        if not first:
            _fail("first insert_absent must insert")
        if second:
            _fail("second insert_absent must no-op")
        n = db.query(MonthlyTable).filter_by(code=code, year=YEAR).count()
        if n != 1:
            _fail(f"monthly_tables rows: {n}")
    finally:
        db.close()


def test_ensure_element_when_get_misses_existing_table() -> None:
    code = _unique_code()
    _ensure_stock(code)
    db = SessionLocal()
    try:
        db.add(MonthlyTable(code=code, year=YEAR))
        db.commit()
        db.expire_all()
        real_get = Session.get

        def fake_get(self, entity, ident=None, **kwargs):
            if entity is MonthlyTable:
                return None
            if ident is None:
                return real_get(self, entity, **kwargs)
            return real_get(self, entity, ident, **kwargs)

        with patch.object(Session, "get", fake_get):
            created = _ensure_element(db, code, YEAR, "全店 売上高", False, "number")
            db.commit()
        if not created:
            _fail("ensure_element must still create the row")
        if db.get(MonthlyTable, (code, YEAR)) is None:
            _fail("table must stay a single row")
        if db.get(MonthlyElement, (code, YEAR, "全店 売上高")) is None:
            _fail("element must be created")
        n = db.query(MonthlyTable).filter_by(code=code, year=YEAR).count()
        if n != 1:
            _fail(f"monthly_tables rows after missed get: {n}")
    finally:
        db.close()


def test_ensure_element_concurrent_new_table() -> None:
    code = _unique_code()
    _ensure_stock(code)
    errors: list[str] = []

    def worker(element: str) -> None:
        db = SessionLocal()
        try:
            run_sqlite_write(
                db,
                lambda el=element: _ensure_element(db, code, YEAR, el, False, "number"),
            )
        except Exception as exc:
            errors.append(f"{element}: {type(exc).__name__}: {exc}")
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(worker, "全店 売上高"),
            pool.submit(worker, "全店 客数"),
            pool.submit(worker, "全店 売上高"),
        ]
        for fut in as_completed(futs):
            fut.result()
    if errors:
        _fail(f"concurrent ensure_element: {errors}")
    db = SessionLocal()
    try:
        n_tables = db.query(MonthlyTable).filter_by(code=code, year=YEAR).count()
        n_sales = db.query(MonthlyElement).filter_by(
            code=code, year=YEAR, element="全店 売上高",
        ).count()
        n_cust = db.query(MonthlyElement).filter_by(
            code=code, year=YEAR, element="全店 客数",
        ).count()
        if n_tables != 1 or n_sales != 1 or n_cust != 1:
            _fail(f"rows tables={n_tables} sales={n_sales} customers={n_cust}")
    finally:
        db.close()


def test_concurrent_ingest_same_new_table() -> None:
    code = _unique_code()
    _add_fy_end(code, date(2026, 5, 15), date(2026, 3, 31), f"{code}-fy-2026")
    errors: list[str] = []

    def worker(element: str, value: float) -> int:
        c = TestClient(app)
        r = c.post(f"/api/v1/tables/{code}/ingest", json=_ingest_body(element, value))
        if r.status_code != 200:
            errors.append(f"{element}: {r.status_code} {r.text[:300]}")
        return r.status_code

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(worker, "全店 売上高", 10.0),
            pool.submit(worker, "全店 客数", 20.0),
            pool.submit(worker, "全店 売上高", 11.0),
        ]
        codes = [fut.result() for fut in as_completed(futs)]
    if errors:
        _fail(f"concurrent ingest: {errors}")
    if codes != [200, 200, 200]:
        _fail(f"status codes: {codes}")
    c = TestClient(app)
    r = c.get(f"/api/v1/tables/{code}/{YEAR}/doc")
    _expect(r, 200, "GET doc after concurrent ingest")
    body = r.json()
    names = {el["element"] for el in body["elements"]}
    if names != {"全店 客数", "全店 売上高"}:
        _fail(f"elements: {sorted(names)}")
    db = SessionLocal()
    try:
        n_tables = db.query(MonthlyTable).filter_by(code=code, year=YEAR).count()
        n_issuers = db.query(MonthlyIssuer).filter_by(code=code).count()
        if n_tables != 1 or n_issuers != 1:
            _fail(f"tables={n_tables} issuers={n_issuers}")
    finally:
        db.close()
