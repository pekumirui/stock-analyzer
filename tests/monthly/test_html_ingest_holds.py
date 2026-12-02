from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

import app.monthly.ingest as monthly_ingest_mod
from app.main import app
from app.monthly.ingest import load_html_ingest_holds
from jobs.monthly.ir_monthly_html_ingest import ingest_body, parse_sidecar

ROOT = Path(__file__).resolve().parents[2]
_SIDECAR = ROOT / "tests" / "monthly" / "testdata" / "20261201_7564_ワークマン_月次.ingest.json"
_WORKMAN = "75640"
_HELD = "全店 客数(前年比)"


def _fail(msg: object) -> None:
    raise SystemExit(str(msg))


def _expect(resp, status: int, label: str) -> None:
    if resp.status_code != status:
        _fail(f"{label}: {resp.status_code} {resp.text[:400]}")


def _add_fy_end(code: str, disclosed: date, fy_end: date, disclosure_no: str) -> None:
    from app.db import SessionLocal
    from app.models import Statement, Stock

    db = SessionLocal()
    try:
        if db.get(Stock, code) is None:
            db.add(Stock(code=code, name=code))
        db.add(Statement(
            disclosure_no=disclosure_no,
            code=code,
            disclosed_date=disclosed,
            fiscal_year_end=fy_end,
        ))
        db.commit()
    finally:
        db.close()


def _values(c: TestClient, code: str, year: int) -> dict[str, dict[str, float | None]]:
    r = c.get(f"/api/v1/tables/{code}/{year}")
    _expect(r, 200, f"GET {code}/{year}")
    return {e["element"]: e["values"] for e in r.json()["elements"]}


def _put(c: TestClient, code: str, year: int, element: str, month: int, value: float | None) -> None:
    r = c.put(
        f"/api/v1/tables/{code}/{year}/values",
        json={"element": element, "month": month, "value": value},
    )
    _expect(r, 200, f"PUT {code} {element} {month}")


def _updated(body: dict) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for item in body.get("updated") or []:
        out.setdefault(item["element"], set()).update(item["months"])
    return out


def _only(by: dict[str, dict[str, float | None]], month: str, value: float) -> str:
    found = [name for name, vals in by.items() if vals.get(month) == value]
    if len(found) != 1:
        _fail(f"month {month} value {value}: {found}")
    return found[0]


def _expect_cells(
    got: dict[str, dict[str, float | None]],
    snapshot: dict[str, dict[str, float | None]],
    held: str,
    april: float | None,
    label: str,
) -> None:
    if set(got) != set(snapshot):
        _fail(f"{label} rows: {sorted(set(got) ^ set(snapshot))}")
    for element, values in snapshot.items():
        for month, val in values.items():
            cur = got[element][month]
            want = april if element == held and month == "4" else val
            if cur != want:
                _fail(f"{label} {element} {month}: {cur} != {want}")


def _posted_months(snapshot: dict[str, dict[str, float | None]], held: str) -> dict[str, set[int]]:
    expect: dict[str, set[int]] = {}
    for element, values in snapshot.items():
        months = {int(month) for month, val in values.items() if val is not None}
        if element == held:
            months.discard(4)
        if months:
            expect[element] = months
    return expect


def test_workman_20261201_sidecar_keeps_corrected_april_customers() -> None:
    saved = monthly_ingest_mod.HTML_INGEST_HOLDS
    try:
        c = TestClient(app)
        _add_fy_end(_WORKMAN, date(2026, 5, 15), date(2026, 3, 31), "75640-fy-2026")
        html_body = ingest_body(parse_sidecar(_SIDECAR, "7564"))
        api_body = dict(html_body)
        api_body["via"] = "api"
        r = c.post(f"/api/v1/tables/{_WORKMAN}/ingest", json=api_body)
        _expect(r, 200, "api ingest")
        body = r.json()
        if body.get("fy_end_month") != 3 or body.get("layout") != "fiscal":
            _fail(f"workman layout: {body!r}")
        if body.get("as_of") != "2026-12-01":
            _fail(f"workman as_of: {body!r}")
        if body.get("mapping") != {str(m): 2026 for m in range(4, 12)}:
            _fail(f"workman mapping: {body.get('mapping')!r}")
        snapshot = _values(c, _WORKMAN, 2026)
        held = _only(snapshot, "4", 112)
        if held != _HELD:
            _fail(f"April 112 stored as {held}")
        if 4 not in _updated(body).get(held, set()):
            _fail("api ingest must still write the held cell")
        sales = _only(snapshot, "4", 132.8)
        stores = _only(snapshot, "4", 1101)
        _put(c, _WORKMAN, 2026, held, 4, 122)
        _put(c, _WORKMAN, 2026, held, 5, 1)
        _put(c, _WORKMAN, 2026, sales, 4, 1)
        _put(c, _WORKMAN, 2026, stores, 4, 1)
        dry = dict(html_body)
        dry["dry_run"] = True
        r = c.post(f"/api/v1/tables/{_WORKMAN}/ingest", json=dry)
        _expect(r, 200, "dry_run")
        if _updated(r.json()) != _posted_months(snapshot, held):
            _fail(f"dry_run updated: {_updated(r.json())}")
        preview = _values(c, _WORKMAN, 2026)
        if preview[held]["4"] != 122 or preview[held]["5"] != 1:
            _fail(f"dry_run wrote the held row: {preview[held]}")
        if preview[sales]["4"] != 1 or preview[stores]["4"] != 1:
            _fail("dry_run wrote other cells")
        r = c.post(f"/api/v1/tables/{_WORKMAN}/ingest", json=html_body)
        _expect(r, 200, "ir_html")
        if _updated(r.json()) != _posted_months(snapshot, held):
            _fail(f"ir_html updated: {_updated(r.json())}")
        _expect_cells(_values(c, _WORKMAN, 2026), snapshot, held, 122, "ir_html")
        forced = copy.deepcopy(html_body)
        for row in forced["rows"]:
            row["force"] = True
        r = c.post(f"/api/v1/tables/{_WORKMAN}/ingest", json=forced)
        _expect(r, 200, "force")
        _expect_cells(_values(c, _WORKMAN, 2026), snapshot, held, 122, "force")
        _put(c, _WORKMAN, 2026, held, 4, None)
        if _values(c, _WORKMAN, 2026)[held]["4"] is not None:
            _fail("PUT null must clear the cell")
        r = c.post(f"/api/v1/tables/{_WORKMAN}/ingest", json=html_body)
        _expect(r, 200, "empty hold")
        _expect_cells(_values(c, _WORKMAN, 2026), snapshot, held, None, "empty hold")
        monthly_ingest_mod.HTML_INGEST_HOLDS = frozenset()
        r = c.post(f"/api/v1/tables/{_WORKMAN}/ingest", json=html_body)
        _expect(r, 200, "no hold")
        _expect_cells(_values(c, _WORKMAN, 2026), snapshot, held, 112, "no hold")
    finally:
        monthly_ingest_mod.HTML_INGEST_HOLDS = saved


def test_html_hold_does_not_cover_other_issuers() -> None:
    c = TestClient(app)
    code = "89010"
    _add_fy_end(code, date(2026, 5, 15), date(2026, 3, 31), f"{code}-fy")
    body = {
        "months": [4, 5],
        "as_of": "2026-12-01",
        "via": "ir_html",
        "rows": [
            {"element": _HELD, "unit": "yoy_index", "values": {"4": 10, "5": 20}},
            {"element": "全店 売上高(前年比)", "unit": "yoy_index", "values": {"4": 30}},
        ],
    }
    r = c.post(f"/api/v1/tables/{code}/ingest", json=body)
    _expect(r, 200, "other first")
    _put(c, code, 2026, _HELD, 4, 99)
    _put(c, code, 2026, "全店 売上高(前年比)", 4, 1)
    body["rows"][0]["values"] = {"4": 11, "5": 21}
    body["rows"][1]["values"] = {"4": 31}
    r = c.post(f"/api/v1/tables/{code}/ingest", json=body)
    _expect(r, 200, "other second")
    got = _values(c, code, 2026)
    if got[_HELD]["4"] != 11 or got[_HELD]["5"] != 21:
        _fail(f"other issuer customers: {got[_HELD]}")
    if got["全店 売上高(前年比)"]["4"] != 31:
        _fail(f"other issuer sales: {got['全店 売上高(前年比)']}")


def test_listed_cell_is_skipped_for_ir_html_only() -> None:
    saved = monthly_ingest_mod.HTML_INGEST_HOLDS
    code = "89020"
    name = _HELD
    monthly_ingest_mod.HTML_INGEST_HOLDS = frozenset({(code, 2026, 4, name)})
    try:
        c = TestClient(app)
        _add_fy_end(code, date(2026, 5, 15), date(2026, 3, 31), f"{code}-fy")
        html = {
            "months": [4, 5],
            "as_of": "2026-12-01",
            "via": "ir_html",
            "rows": [
                {"element": name, "unit": "yoy_index", "values": {"4": 112, "5": 126.3}},
                {"element": "全店 売上高(前年比)", "unit": "yoy_index", "values": {"4": 40}},
            ],
        }
        r = c.post(f"/api/v1/tables/{code}/ingest", json=html)
        _expect(r, 200, "skip missing")
        if 4 in _updated(r.json()).get(name, set()) or 5 not in _updated(r.json()).get(name, set()):
            _fail(f"skip missing updated: {_updated(r.json())}")
        got = _values(c, code, 2026)
        if got[name]["4"] is not None or got[name]["5"] != 126.3:
            _fail(f"missing held cell was written: {got[name]}")
        if got["全店 売上高(前年比)"]["4"] != 40:
            _fail(f"neighbor: {got['全店 売上高(前年比)']}")
        _put(c, code, 2026, name, 4, 122)
        html["rows"][0]["values"] = {"4": 112, "5": 130}
        forced = copy.deepcopy(html)
        for row in forced["rows"]:
            row["force"] = True
        r = c.post(f"/api/v1/tables/{code}/ingest", json=forced)
        _expect(r, 200, "skip existing")
        got = _values(c, code, 2026)
        if got[name]["4"] != 122 or got[name]["5"] != 130:
            _fail(f"existing held cell: {got[name]}")
        api = dict(html)
        api["via"] = "api"
        api["rows"] = [
            {"element": name, "unit": "yoy_index", "values": {"4": 50, "5": 130}},
        ]
        r = c.post(f"/api/v1/tables/{code}/ingest", json=api)
        _expect(r, 200, "api bypass")
        if _values(c, code, 2026)[name]["4"] != 50:
            _fail("via=api must still overwrite a held cell")
    finally:
        monthly_ingest_mod.HTML_INGEST_HOLDS = saved


def test_load_html_ingest_holds_reads_cells(tmp: Path) -> None:
    path = tmp / "holds.json"
    path.write_text(json.dumps({"cells": [{
        "code": "89010", "year": 2026, "month": 4, "element": " 全店 客数(前年比) ",
    }]}, ensure_ascii=False), encoding="utf-8")
    got = load_html_ingest_holds(path)
    if got != {("89010", 2026, 4, "全店 客数(前年比)")}:
        _fail(got)


def test_load_html_ingest_holds_rejects_bad_month(tmp: Path) -> None:
    path = tmp / "holds.json"
    path.write_text(json.dumps({"cells": [{
        "code": "89010", "year": 2026, "month": 13, "element": "全店 客数(前年比)",
    }]}), encoding="utf-8")
    try:
        load_html_ingest_holds(path)
    except ValueError as exc:
        if "month" not in str(exc):
            _fail(exc)
        return
    _fail("month 13 must fail")
