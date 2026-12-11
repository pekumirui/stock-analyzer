from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import SessionLocal
from app.main import app
from app.monthly import list_cache

A = "99990"
B = "99980"
FAR = "2100-01-01T00:00"
SALES = "全店 売上高(前年比)"
NEW_STORE = "新店 売上高"


def _exec(sql: str, rows: list[dict]) -> None:
    db = SessionLocal()
    try:
        for row in rows:
            db.execute(text(sql), row)
        db.commit()
    finally:
        db.close()


def _seed(code: str, last_ingested_at: str, values: dict[tuple[int, int], float],
          pubs: dict[tuple[int, int], tuple[str, str | None, str | None]]) -> None:
    _exec("INSERT INTO stocks (code, name, market, sector33) VALUES (:c, :c, 'プライム', '小売業')",
          [{"c": code}])
    _exec("INSERT INTO monthly_issuers (code, industry, last_ingested_at) VALUES (:c, 'その他', :t)",
          [{"c": code, "t": last_ingested_at}])
    years = sorted({y for y, _ in values})
    _exec("INSERT INTO monthly_tables (code, year) VALUES (:c, :y)", [{"c": code, "y": y} for y in years])
    _exec("INSERT INTO monthly_elements (code, year, element, sort_order, unit) "
          "VALUES (:c, :y, :e, 1, 'yoy_index')", [{"c": code, "y": y, "e": SALES} for y in years])
    _exec("INSERT INTO monthly_values (code, year, element, month, value) VALUES (:c, :y, :e, :m, :v)",
          [{"c": code, "y": y, "m": m, "e": SALES, "v": v} for (y, m), v in values.items()])
    _exec(
        "INSERT INTO monthly_publications "
        "(code, year, month, published_on, published_time, basis, unknown_reason, confidence, recorded_at) "
        "VALUES (:c, :y, :m, :on, :t, :b, :r, :conf, '2026-01-01 00:00:00')",
        [{
            "c": code, "y": y, "m": m, "on": on, "t": t, "b": basis,
            "r": "manual" if basis == "unknown" else None,
            "conf": "unknown" if basis == "unknown" else "exact",
        } for (y, m), (basis, on, t) in pubs.items()],
    )


@pytest.fixture(scope="module")
def client() -> TestClient:
    _seed(A, "2026-06-05 10:00:00",
          {**{(2025, m): 100.0 + m for m in range(1, 13)},
           (2026, 3): 103.0, (2026, 4): 104.0, (2026, 5): 105.0, (2026, 6): 106.0, (2026, 7): 107.0,
           (2027, 1): 201.0},
          {**{(2025, m): ("ir_page", f"{2025 + m // 12}-{m % 12 + 1:02d}-05", None) for m in range(1, 13)},
           (2026, 3): ("tdnet", "2026-04-08", "15:00:00"),
           (2026, 4): ("tdnet", "2026-05-08", "15:00:00"),
           (2026, 5): ("ir_page", "2026-06-05", None),
           (2026, 6): ("unknown", None, None),
           (2027, 1): ("tdnet", "2027-02-08", "15:00:00")})
    _exec("INSERT INTO monthly_elements (code, year, element, sort_order, unit) "
          "VALUES (:c, 2026, :e, 2, 'number')", [{"c": A, "e": NEW_STORE}])
    _exec("INSERT INTO monthly_values (code, year, element, month, value) VALUES (:c, 2026, :e, 6, 5)",
          [{"c": A, "e": NEW_STORE}])
    _seed(B, "2025-01-10 08:00:00",
          {(2025, 1): 98.0, (2025, 2): 99.0, (2026, 1): 101.0},
          {(2025, 1): ("ir_page", "2025-02-05", None),
           (2025, 2): ("tdnet", "2025-03-07", "15:30:00"),
           (2026, 1): ("tdnet", "2026-02-06", "16:00:00")})
    list_cache.clear()
    return TestClient(app)


def _listed(client: TestClient, as_of: str | None = None) -> dict[str, dict]:
    res = client.get("/api/v1/tables", params={"as_of": as_of} if as_of else None)
    assert res.status_code == 200, res.text
    return {row["code"]: row for row in res.json()}


def _get(client: TestClient, year: int, as_of: str | None = None, code: str = A):
    return client.get(f"/api/v1/tables/{code}/{year}", params={"as_of": as_of} if as_of else None)


def _month(client: TestClient, as_of: str, month: int, year: int = 2026) -> float | None:
    res = _get(client, year, as_of)
    assert res.status_code == 200, res.text
    sales = next(e for e in res.json()["elements"] if e["element"] == SALES)
    return sales["values"][str(month)]


def test_far_future_as_of_matches_no_as_of(client: TestClient) -> None:
    assert _listed(client, FAR)[B] == _listed(client)[B]
    for year in (2025, 2026):
        plain = _get(client, year, code=B)
        assert plain.status_code == 200
        assert _get(client, year, FAR, code=B).content == plain.content


def test_month_appears_at_its_publication_time(client: TestClient) -> None:
    assert _month(client, "2026-05-08T14:59", 4) is None
    assert _month(client, "2026-05-08T15:00", 4) == 104.0
    assert _month(client, "2026-05-08T06:00:00+00:00", 4) == 104.0
    assert _month(client, "2026-05-08T15:00+09:00", 3) == 103.0


def test_month_without_time_waits_for_end_of_day(client: TestClient) -> None:
    assert _month(client, "2026-06-05", 5) is None
    assert _month(client, "2026-06-05T23:59:58", 5) is None
    assert _month(client, "2026-06-05T23:59:59", 5) == 105.0


def test_missing_publication_stays_masked(client: TestClient) -> None:
    plain = _get(client, 2026).json()
    assert {e["element"] for e in plain["elements"]} == {SALES, NEW_STORE}
    assert plain["elements"][0]["values"]["6"] == 106.0 and plain["elements"][0]["values"]["7"] == 107.0
    assert "assumed_months" not in plain
    res = _get(client, 2026, FAR).json()
    assert res["elements"][0]["values"]["7"] is None


def test_unknown_month_waits_the_longest_known_delay_plus_margin(client: TestClient) -> None:
    before = _get(client, 2026, "2026-07-11T23:59:59").json()
    assert [e["element"] for e in before["elements"]] == [SALES]
    assert before["elements"][0]["values"]["6"] is None
    assert "assumed_months" not in before
    after = _get(client, 2026, "2026-07-12T00:00").json()
    assert {e["element"] for e in after["elements"]} == {SALES, NEW_STORE}
    assert after["elements"][0]["values"]["6"] == 106.0
    assert after["assumed_months"] == [6]
    assert _listed(client, "2026-07-12T00:00")[A]["latest_publication"]["month"] == 5


def test_future_year_is_not_found(client: TestClient) -> None:
    res = _get(client, 2027, "2026-12-31T23:59")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "TABLE_NOT_FOUND"
    assert _get(client, 2027, "2027-02-08T15:00").status_code == 200
    assert _listed(client, "2026-12-31T23:59")[A]["years"] == [2025, 2026]
    assert _listed(client)[A]["years"] == [2025, 2026, 2027]
    assert A not in _listed(client, "2025-02-05T23:59")
    assert _listed(client, "2025-02-05T23:59:59")[A]["years"] == [2025]


def test_list_fields_follow_as_of(client: TestClient) -> None:
    before = _listed(client, "2026-05-08T14:59")[A]
    assert before["all_store_yoy"] == 103.0
    assert before["latest_publication"] == {"date": "2026-04-08", "confidence": "exact", "year": 2026, "month": 3}
    assert before["last_ingested_at"] is None
    assert (before["is_new"], before["ingested_today"]) == (False, False)
    at = _listed(client, "2026-05-08T15:00")[A]
    assert at["all_store_yoy"] == 104.0
    assert at["latest_publication"]["month"] == 4
    same_day = _listed(client, "2026-06-05T12:00")[A]
    assert same_day["last_ingested_at"] == "2026-06-05T10:00:00"
    assert (same_day["is_new"], same_day["ingested_today"]) == (True, True)
    next_day = _listed(client, "2026-06-06T12:00")[A]
    assert (next_day["is_new"], next_day["ingested_today"]) == (True, False)


def test_bad_as_of_is_invalid_param(client: TestClient) -> None:
    for res in (client.get("/api/v1/tables", params={"as_of": "2026-13-01"}),
                _get(client, 2026, "yesterday")):
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "INVALID_PARAM"


def test_as_of_list_leaves_process_cache_alone(client: TestClient) -> None:
    list_cache.clear()
    _listed(client, "2026-05-08T15:00")
    assert list_cache._cache == {}
    latest = _listed(client)
    cached = dict(list_cache._cache)
    assert len(cached) == 1
    _listed(client, "2025-02-05T23:59:59")
    assert list_cache._cache == cached
    assert all(a is b for a, b in zip(list_cache._cache.values(), cached.values()))
    assert _listed(client) == latest


@pytest.mark.parametrize("as_of", [None, "2026-06-05T12:00"])
def test_code_filter_returns_the_same_row_as_the_full_list(client: TestClient, as_of: str | None) -> None:
    full = _listed(client, as_of)
    for code in (A, A[:4]):
        params = {"code": code, **({"as_of": as_of} if as_of else {})}
        for _ in range(2):
            res = client.get("/api/v1/tables", params=params)
            assert res.status_code == 200, res.text
            assert res.json() == [full[A]]
    res = client.get("/api/v1/tables", params={"code": "99970"})
    assert res.status_code == 200 and res.json() == []
    res = client.get("/api/v1/tables", params={"code": "99/9"})
    assert res.status_code == 400 and res.json()["error"]["code"] == "INVALID_PARAM"
