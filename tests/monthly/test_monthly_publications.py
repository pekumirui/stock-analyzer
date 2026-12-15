from __future__ import annotations

from datetime import date


from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import MonthlyPublication, Statement, Stock
from app.monthly.publications import better, dated, note, unknown


def _fy(code: str) -> None:
    db = SessionLocal()
    try:
        if db.get(Stock, code) is None:
            db.add(Stock(code=code, name="t"))
        db.add(Statement(
            disclosure_no=f"fy-{code}",
            code=code,
            disclosed_date=date(2026, 5, 8),
            fiscal_year_end=date(2026, 3, 31),
        ))
        db.commit()
    finally:
        db.close()


def _rows(code: str) -> dict[tuple[int, int], tuple]:
    db = SessionLocal()
    try:
        found = {}
        for row in db.query(MonthlyPublication).filter_by(code=code):
            on = row.published_on.isoformat() if row.published_on else None
            found[(row.year, row.month)] = (
                row.basis, on, row.published_time, row.unknown_reason, row.confidence,
            )
        return found
    finally:
        db.close()


def _ingest(c: TestClient, code: str, months: list[int], publication: dict | None, *, dry_run: bool = False):
    body = {
        "months": months,
        "rows": [{
            "element": "売上高",
            "unit": "number",
            "values": {str(month): float(month) for month in months},
        }],
        "as_of": "2026-08-05",
    }
    if publication is not None:
        body["publication"] = publication
    if dry_run:
        body["dry_run"] = True
    return c.post(f"/api/v1/tables/{code}/ingest", json=body)


def test_omitted_publication_is_unknown_and_as_of_is_not_copied():
    c = TestClient(app)
    code = "72031"
    _fy(code)
    r = _ingest(c, code, [7], None)
    assert r.status_code == 200, r.text
    assert _rows(code) == {(2026, 7): ("unknown", None, None, "unspecified", "unknown")}


def test_dry_run_does_not_store_a_publication():
    c = TestClient(app)
    code = "72032"
    _fy(code)
    r = _ingest(c, code, [7], {"basis": "tdnet", "on": "2026-08-05", "time": "15:00:00"}, dry_run=True)
    assert r.status_code == 200, r.text
    assert _rows(code) == {}


def test_one_disclosure_dates_only_the_newest_new_month():
    c = TestClient(app)
    code = "72033"
    _fy(code)
    pub = {"basis": "tdnet", "on": "2026-08-05", "time": "15:30", "ref": "aug.pdf"}
    r = _ingest(c, code, [6, 7], pub)
    assert r.status_code == 200, r.text
    assert _rows(code)[2026, 7] == ("tdnet", "2026-08-05", "15:30:00", None, "exact")
    assert _rows(code)[2026, 6] == ("unknown", None, None, "carried_history", "unknown")


def test_revising_an_existing_month_does_not_move_its_date():
    c = TestClient(app)
    code = "72034"
    _fy(code)
    first = _ingest(c, code, [7], {"basis": "first_seen", "on": "2026-08-01"})
    assert first.status_code == 200, first.text
    later = _ingest(c, code, [7], {"basis": "tdnet", "on": "2026-10-01", "time": "15:00:00"})
    assert later.status_code == 200, later.text
    assert _rows(code) == {(2026, 7): ("first_seen", "2026-08-01", None, None, "estimated")}


def test_a_new_month_on_a_later_filing_keeps_the_earlier_month():
    c = TestClient(app)
    code = "72035"
    _fy(code)
    first = _ingest(c, code, [6, 7], {"basis": "tdnet", "on": "2026-08-05"})
    assert first.status_code == 200, first.text
    second = c.post(f"/api/v1/tables/{code}/ingest", json={
        "months": [8],
        "rows": [{"element": "売上高", "unit": "number", "values": {"8": 8.0}}],
        "as_of": "2026-09-10",
        "publication": {"basis": "tdnet", "on": "2026-09-10", "time": "16:00:00"},
    })
    assert second.status_code == 200, second.text
    rows = _rows(code)
    assert rows[2026, 7] == ("tdnet", "2026-08-05", None, None, "exact")
    assert rows[2026, 8] == ("tdnet", "2026-09-10", "16:00:00", None, "exact")
    assert rows[2026, 6][0] == "unknown"


def test_put_on_a_new_month_is_manual_and_clearing_the_month_drops_the_row():
    c = TestClient(app)
    code = "72036"
    _fy(code)
    created = _ingest(c, code, [7], {"basis": "ir_page", "on": "2026-08-04"})
    assert created.status_code == 200, created.text
    added = c.put(
        f"/api/v1/tables/{code}/2026/values",
        json={"element": "売上高", "month": 8, "value": 1.0},
    )
    assert added.status_code == 200, added.text
    assert _rows(code)[2026, 8] == ("unknown", None, None, "manual", "unknown")
    assert _rows(code)[2026, 7][0] == "ir_page"
    cleared = c.put(
        f"/api/v1/tables/{code}/2026/values",
        json={"element": "売上高", "month": 8, "value": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert (2026, 8) not in _rows(code)
    assert (2026, 7) in _rows(code)


def test_open_publications_are_paged_and_a_researched_date_does_not_downgrade_exact():
    c = TestClient(app)
    code = "72041"
    other = "72042"
    _fy(code)
    _fy(other)
    first = _ingest(c, code, [7], {"basis": "tdnet", "on": "2026-08-05", "confidence": "exact", "ref": "kept.pdf"})
    assert first.status_code == 200, first.text
    second = _ingest(c, code, [5, 6], {"basis": "tdnet", "on": "2026-07-06", "confidence": "estimated", "ref": "guess.pdf"})
    assert second.status_code == 200, second.text
    third = _ingest(c, other, [1], None)
    assert third.status_code == 200, third.text

    listed = c.get("/api/v1/tables/publications", params={"code": code, "limit": 1})
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert page["total"] == 2
    assert len(page["rows"]) == 1
    assert page["rows"][0]["confidence"] != "exact"
    assert page["rows"][0]["unknown_reason"] in (None, "carried_history")
    assert page["next_offset"] == 1
    rest = c.get("/api/v1/tables/publications", params={"code": code, "offset": 1, "limit": 1}).json()
    assert rest["next_offset"] is None
    assert {row["month"] for row in page["rows"] + rest["rows"]} == {5, 6}

    only = c.get("/api/v1/tables/publications", params={
        "code": code, "confidence": "estimated", "year_from": 2026, "year_to": 2026,
    })
    assert only.status_code == 200, only.text
    rows = only.json()["rows"]
    assert len(rows) == 1
    assert rows[0]["month"] == 6
    assert rows[0]["published_on"] == "2026-07-06"
    assert rows[0]["unknown_reason"] is None
    assert rows[0]["confidence"] == "estimated"
    hidden = c.get("/api/v1/tables/publications", params={"code": code, "confidence": "exact"})
    assert hidden.status_code == 400, hidden.text

    blocked = c.put(
        f"/api/v1/tables/publications/{code}/2026/7",
        json={"publication": {"basis": "ir_page", "on": "2026-08-01", "confidence": "exact", "ref": "https://ir.example/a"}},
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "kept"
    assert _rows(code)[2026, 7] == ("tdnet", "2026-08-05", None, None, "exact")

    upgraded = c.put(
        f"/api/v1/tables/publications/{code}/2026/6",
        json={
            "publication": {
                "basis": "tdnet", "on": "2026-07-08", "time": "15:00:00",
                "confidence": "exact", "ref": "20260708123456",
            },
        },
    )
    assert upgraded.status_code == 200, upgraded.text
    assert upgraded.json()["status"] == "updated"
    assert _rows(code)[2026, 6] == ("tdnet", "2026-07-08", "15:00:00", None, "exact")
    assert upgraded.json()["source_ref"] == "20260708123456"

    forced = c.put(
        f"/api/v1/tables/publications/{code}/2026/7",
        json={
            "publication": {"basis": "ir_page", "on": "2026-08-01", "confidence": "exact", "ref": "https://ir.example/b"},
            "override": True,
        },
    )
    assert forced.status_code == 200, forced.text
    assert forced.json()["status"] == "updated"
    assert _rows(code)[2026, 7][:2] == ("ir_page", "2026-08-01")

    missing = c.put(
        f"/api/v1/tables/publications/{code}/2026/9",
        json={"publication": {"basis": "tdnet", "on": "2026-10-05", "confidence": "exact"}},
    )
    assert missing.status_code == 404, missing.text


def test_a_dated_estimate_goes_back_to_unknown_only_with_override():
    c = TestClient(app)
    code = "72043"
    _fy(code)
    r = _ingest(c, code, [7], {"basis": "first_seen", "on": "2026-09-13"})
    assert r.status_code == 200, r.text
    assert _rows(code)[2026, 7][-1] == "estimated"
    back = {"publication": {"basis": "unknown", "reason": "no_source"}}

    kept = c.put(f"/api/v1/tables/publications/{code}/2026/7", json=back)
    assert kept.status_code == 200, kept.text
    assert kept.json()["status"] == "kept"
    assert _rows(code)[2026, 7][-1] == "estimated"

    reverted = c.put(f"/api/v1/tables/publications/{code}/2026/7", json={**back, "override": True})
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["status"] == "updated"
    assert _rows(code)[2026, 7] == ("unknown", None, None, "no_source", "unknown")


def test_unknown_with_a_date_is_rejected():
    c = TestClient(app)
    code = "72037"
    _fy(code)
    r = _ingest(c, code, [7], {"basis": "unknown", "on": "2026-08-05", "reason": "unspecified"})
    assert r.status_code == 400, r.text
    assert _rows(code) == {}


def test_note_prefers_exact_over_an_earlier_estimate_and_keeps_the_earlier_exact_date():
    db = SessionLocal()
    try:
        assert note(db, "72038", 2026, 7, dated("tdnet", date(2026, 8, 10), "15:00:00")) == "insert"
        assert note(db, "72038", 2026, 7, dated("first_seen", date(2026, 8, 1))) == "keep"
        assert note(db, "72038", 2026, 7, dated("ir_page", date(2026, 8, 1))) == "replace"
        row = db.get(MonthlyPublication, ("72038", 2026, 7))
        assert row.basis == "ir_page" and row.published_on == date(2026, 8, 1)
        assert row.confidence == "exact"
        assert note(db, "72038", 2026, 7, dated("tdnet", date(2026, 8, 20))) == "keep"
        assert note(db, "72038", 2026, 7, unknown("no_source")) == "keep"
        assert note(db, "72039", 2026, 4, unknown("unspecified")) == "insert"
        assert note(db, "72039", 2026, 4, dated("ir_page", date(2026, 5, 2))) == "replace"
        assert note(db, "72040", 2026, 5, dated("first_seen", date(2026, 6, 5))) == "insert"
        assert note(db, "72040", 2026, 5, dated("tdnet", date(2026, 6, 5), "09:00:00")) == "replace"
        row = db.get(MonthlyPublication, ("72040", 2026, 5))
        assert row.basis == "tdnet" and row.published_time == "09:00:00"
        assert row.confidence == "exact"
        db.rollback()
    finally:
        db.close()


def _month_value(c: TestClient, code: str, as_of: str, month: int = 11) -> float | None:
    res = c.get(f"/api/v1/tables/{code}/2026", params={"as_of": as_of})
    if res.status_code == 404:
        return None
    assert res.status_code == 200, res.text
    sales = next(e for e in res.json()["elements"] if e["element"] == "売上高")
    return sales["values"][str(month)]


def _ingest_month(c: TestClient, code: str, publication: dict):
    return c.post(f"/api/v1/tables/{code}/ingest", json={
        "months": [11],
        "rows": [{"element": "売上高", "unit": "number", "values": {"11": 11.0}}],
        "as_of": "2026-12-15",
        "publication": publication,
    })


def test_a_timeless_exact_on_the_same_day_takes_a_later_clock():
    c = TestClient(app)
    code = "72045"
    _fy(code)
    created = _ingest_month(c, code, {
        "basis": "ir_page", "on": "2026-12-15", "confidence": "exact",
        "ref": "https://ir.example/7649",
    })
    assert created.status_code == 200, created.text
    assert _rows(code)[2026, 11] == ("ir_page", "2026-12-15", None, None, "exact")
    assert _month_value(c, code, "2026-12-15T15:30") is None
    assert _month_value(c, code, "2026-12-15T23:59:59") == 11.0

    filled = c.put(
        f"/api/v1/tables/publications/{code}/2026/11",
        json={"publication": {
            "basis": "tdnet", "on": "2026-12-15", "time": "15:30",
            "confidence": "exact", "ref": "140120261215596924",
        }},
    )
    assert filled.status_code == 200, filled.text
    body = filled.json()
    assert body["status"] == "updated"
    assert body["published_on"] == "2026-12-15"
    assert body["published_time"] == "15:30:00"
    assert body["basis"] == "ir_page"
    assert body["source_ref"] == "https://ir.example/7649"
    assert _rows(code)[2026, 11] == ("ir_page", "2026-12-15", "15:30:00", None, "exact")
    assert _month_value(c, code, "2026-12-15T15:29") is None
    assert _month_value(c, code, "2026-12-15T15:30") == 11.0


def test_an_exact_with_a_clock_or_a_different_day_stays_kept():
    c = TestClient(app)
    timed = "72046"
    other_day = "72047"
    _fy(timed)
    _fy(other_day)
    assert _ingest_month(c, timed, {
        "basis": "tdnet", "on": "2026-12-15", "time": "09:00:00", "confidence": "exact",
        "ref": "morning.pdf",
    }).status_code == 200
    kept_clock = c.put(
        f"/api/v1/tables/publications/{timed}/2026/11",
        json={"publication": {
            "basis": "tdnet", "on": "2026-12-15", "time": "15:30",
            "confidence": "exact", "ref": "140120261215596924",
        }},
    )
    assert kept_clock.status_code == 200, kept_clock.text
    assert kept_clock.json()["status"] == "kept"
    assert _rows(timed)[2026, 11] == ("tdnet", "2026-12-15", "09:00:00", None, "exact")

    assert _ingest_month(c, other_day, {
        "basis": "ir_page", "on": "2026-12-15", "confidence": "exact",
        "ref": "https://ir.example/oct",
    }).status_code == 200
    kept_day = c.put(
        f"/api/v1/tables/publications/{other_day}/2026/11",
        json={"publication": {
            "basis": "tdnet", "on": "2026-12-16", "time": "15:30",
            "confidence": "exact", "ref": "next-day.pdf",
        }},
    )
    assert kept_day.status_code == 200, kept_day.text
    assert kept_day.json()["status"] == "kept"
    assert _rows(other_day)[2026, 11] == ("ir_page", "2026-12-15", None, None, "exact")
    assert _month_value(c, other_day, "2026-12-15T15:30") is None


def test_a_date_researched_from_news_is_manual_and_ranks_below_ir_page_on_the_same_day():
    c = TestClient(app)
    code = "72044"
    _fy(code)
    assert _ingest(c, code, [5, 6], None).status_code == 200
    put = c.put(f"/api/v1/tables/publications/{code}/2026/5",
                json={"publication": {"basis": "manual", "on": "2026-06-02", "confidence": "exact"}})
    assert put.status_code == 200, put.text
    assert _rows(code)[2026, 5] == ("manual", "2026-06-02", None, None, "exact")
    researched = dated("manual", date(2026, 6, 2))
    assert researched.confidence == "exact"
    assert better(researched, dated("ir_page", date(2026, 6, 2))).basis == "ir_page"
    assert better(researched, dated("first_seen", date(2026, 6, 1))) == researched
