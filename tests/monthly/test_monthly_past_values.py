from __future__ import annotations

import itertools
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import MonthlyElement, MonthlyPastValue, Statement, Stock
from app.monthly import list_cache
from app.monthly.store import merge_monthly_element_into, rename_monthly_element

SALES = "全店 売上高(前年比)"
COUNT = "全店 客数(前年比)"
AUGUST = {"basis": "tdnet", "on": "2026-09-05", "time": "15:00"}
SEPTEMBER = {"basis": "tdnet", "on": "2026-10-05", "time": "15:00"}
_codes = itertools.count(1)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def code() -> str:
    code = f"97{next(_codes):02d}0"
    db = SessionLocal()
    try:
        db.add(Stock(code=code, name="訂正の多い小売", market="プライム", sector33="小売業"))
        db.add(Statement(disclosure_no=f"mpv-{code}", code=code, disclosed_date=date(2026, 5, 10),
                         fiscal_year_end=date(2026, 3, 31)))
        db.commit()
    finally:
        db.close()
    list_cache.clear()
    return code


def _ingest(client: TestClient, code: str, as_of: str, publication: dict, months: list[int], **rows: list) -> None:
    body = {"months": months, "as_of": as_of, "publication": publication,
            "rows": [{"element": {"sales": SALES, "count": COUNT}[k], "unit": "yoy_index", "values": v}
                     for k, v in rows.items()]}
    res = client.post(f"/api/v1/tables/{code}/ingest", json=body)
    assert res.status_code == 200, res.text


def _august(client: TestClient, code: str, as_of: str | None = None, element: str = SALES) -> float | None:
    res = client.get(f"/api/v1/tables/{code}/2026", params={"as_of": as_of} if as_of else None)
    if res.status_code == 404:
        return None
    row = next((e for e in res.json()["elements"] if e["element"] == element), None)
    return None if row is None else row["values"]["8"]


def _put(client: TestClient, code: str, value: float | None, element: str = SALES, **extra):
    return client.put(f"/api/v1/tables/{code}/2026/values/batch",
                      json={"element": element, "values": [{"month": 8, "value": value}], **extra})


def _revised_in_the_next_table(client: TestClient, code: str) -> None:
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[102.9], count=[97.7])
    _ingest(client, code, "2026-09-30", SEPTEMBER, [8, 9], sales=[97.7, 101.0], count=[97.7, 99.0])


def test_a_revised_month_reads_as_it_was_until_the_revision_came_out(client, code) -> None:
    _revised_in_the_next_table(client, code)
    assert _august(client, code, "2026-09-05T14:59") is None
    assert _august(client, code, "2026-09-05T15:00") == 102.9
    assert _august(client, code, "2026-10-05T14:59") == 102.9
    assert _august(client, code, "2026-10-05T15:00") == 97.7
    assert _august(client, code) == 97.7
    assert _august(client, code, "2026-09-20", COUNT) == 97.7


def test_each_of_several_revisions_is_read_in_its_own_time(client, code) -> None:
    _revised_in_the_next_table(client, code)
    assert _put(client, code, 96.0, change={"reason": "revised", "on": "2026-11-20"}).status_code == 200
    assert [_august(client, code, d) for d in ("2026-09-20", "2026-10-20", "2026-11-20", "2026-11-21")] \
        == [102.9, 97.7, 97.7, 96.0]


def test_the_list_shows_the_value_of_that_time(client, code) -> None:
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[102.9])
    assert _put(client, code, 97.7, change={"reason": "revised", "on": "2026-09-10", "time": "09:00"}).status_code == 200

    def listed(as_of: str | None) -> float:
        rows = client.get("/api/v1/tables", params={"as_of": as_of} if as_of else None).json()
        return next(r for r in rows if r["code"] == code)["all_store_yoy"]

    assert (listed("2026-09-08"), listed("2026-09-10T09:00"), listed(None)) == (102.9, 97.7, 97.7)


def test_overwriting_by_hand_must_say_who_was_wrong(client, code) -> None:
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[102.9])
    res = _put(client, code, 97.7)
    assert (res.status_code, res.json()["error"]["code"]) == (400, "CHANGE_REQUIRED")
    assert _august(client, code) == 102.9
    assert _put(client, code, 102.9).status_code == 200
    assert _put(client, code, 97.7, change={"reason": "revised"}).status_code == 400
    assert _put(client, code, 97.7, change={"reason": "typo"}).status_code == 400


def test_our_own_misreading_leaves_no_past_value(client, code) -> None:
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[126.6])
    assert _put(client, code, 102.0, change={"reason": "misread"}).status_code == 200
    assert _august(client, code, "2026-09-06") == _august(client, code) == 102.0


def test_reingesting_to_fix_our_misreading_leaves_no_past_value(client, code) -> None:
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[126.6])
    res = client.post(f"/api/v1/tables/{code}/ingest", json={
        "months": [8], "as_of": "2026-08-31", "publication": AUGUST, "change": {"reason": "misread"},
        "rows": [{"element": SALES, "unit": "yoy_index", "values": [102.0]}]})
    assert res.status_code == 200, res.text
    assert _august(client, code, "2026-09-06") == 102.0


def test_the_document_edit_follows_the_same_rule(client, code) -> None:
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[102.9])
    url = f"/api/v1/tables/{code}/2026/doc"
    doc = client.get(url).json()
    body = {"version": doc["version"], "elements": [{"element": SALES, "values": {"8": 97.7}}]}
    assert client.put(url, json=body).json()["error"]["code"] == "CHANGE_REQUIRED"
    body["change"] = {"reason": "revised", "on": "2026-10-01"}
    assert client.put(url, json=body).status_code == 200
    assert (_august(client, code, "2026-09-20"), _august(client, code)) == (102.9, 97.7)


def test_rereading_an_older_file_does_not_rewrite_what_was_seen_before(client, code) -> None:
    _revised_in_the_next_table(client, code)
    _ingest(client, code, "2026-08-31", AUGUST, [8], sales=[102.9])
    assert _august(client, code, "2026-09-20") == 102.9
    assert _august(client, code, "2026-10-20") == 97.7
    assert _august(client, code) == 102.9


def test_past_values_follow_a_renamed_row_and_go_with_a_cleared_cell(client, code) -> None:
    _revised_in_the_next_table(client, code)
    new = "全店 売上(前年比)"
    db = SessionLocal()
    try:
        rename_monthly_element(db, code, 2026, SALES, new)
        db.commit()
        assert _august(client, code, "2026-09-20", new) == 102.9
        db.expire_all()
        db.add(MonthlyElement(code=code, year=2026, element="統合先", sort_order=9, unit="yoy_index"))
        db.flush()
        merge_monthly_element_into(db, db.get(MonthlyElement, (code, 2026, new)), db.get(MonthlyElement, (code, 2026, "統合先")))
        db.commit()
        assert _august(client, code, "2026-09-20", "統合先") == 102.9
    finally:
        db.close()
    assert _put(client, code, None, element="統合先").status_code == 200
    db = SessionLocal()
    try:
        assert db.query(MonthlyPastValue).filter_by(code=code).count() == 0
    finally:
        db.close()
