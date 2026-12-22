from __future__ import annotations

import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, insert, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m

from app import config
from app.db import SessionLocal
from app.fred import MAX_VINTAGES, OPEN_END, FredClient, Version, ingest_series
from app.models import FredObservation, FredSeries
from jobs import fred as fred_job

V0 = date(2010, 1, 4)


class FakeFred:
    def __init__(self, truth: list[Version]) -> None:
        self.truth = truth
        self.windows: list[tuple[date, date]] = []

    def vintages(self) -> list[date]:
        return sorted({v.realtime_start for v in self.truth})

    def handler(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params
        assert q["api_key"] == "k"
        path = request.url.path
        if path.endswith("/series"):
            return httpx.Response(200, json={"seriess": [{"id": q["series_id"], "title": "fake", "units": "Percent",
                                                          "frequency": "Daily", "observation_start": "2010-01-01"}]})
        start = date.fromisoformat(q["realtime_start"])
        end = date.fromisoformat(q["realtime_end"])
        inside = [d for d in self.vintages() if start <= d <= end]
        if path.endswith("/vintagedates"):
            page = inside[int(q["offset"]):int(q["offset"]) + int(q["limit"])]
            return httpx.Response(200, json={"count": len(inside), "vintage_dates": [d.isoformat() for d in page]})
        if len(inside) > MAX_VINTAGES:
            return httpx.Response(400, json={"error_code": 400, "error_message": "exceeds maximum 2000 vintage dates"})
        self.windows.append((start, end))
        by_day: dict[date, list[Version]] = {}
        for v in sorted(self.truth):
            by_day.setdefault(v.date, []).append(v)
        rows = []
        for day, versions in by_day.items():
            for i, v in enumerate(versions):
                until = versions[i + 1].realtime_start - timedelta(days=1) if i + 1 < len(versions) else OPEN_END
                if v.realtime_start <= end and until >= start:
                    value = "." if v.value is None else str(v.value)
                    rows.append({"date": day.isoformat(), "realtime_start": max(v.realtime_start, start).isoformat(),
                                 "value": value})
        return httpx.Response(200, json={"count": len(rows), "observations": rows})

    def client(self) -> FredClient:
        return FredClient("k", base_url="https://fred.test/fred", transport=httpx.MockTransport(self.handler),
                          sleep=lambda _s: None)


def _daily_truth(days: int) -> list[Version]:
    vintages = [V0 + timedelta(days=i) for i in range(days)]
    truth = [Version(v - timedelta(days=1), v, float(i)) for i, v in enumerate(vintages)]
    truth[7] = truth[7]._replace(value=None)
    truth.append(Version(truth[5].date, vintages[2300], -5.0))
    return truth


def _stored(series_id: str) -> list[Version]:
    with SessionLocal() as db:
        rows = db.execute(
            select(FredObservation.date, FredObservation.realtime_start, FredObservation.value)
            .where(FredObservation.series_id == series_id)
        ).all()
    return sorted(Version(*r) for r in rows)


def _reset(series_id: str) -> None:
    with SessionLocal() as db:
        db.execute(delete(FredObservation).where(FredObservation.series_id == series_id))
        db.commit()


def test_backfill_over_vintage_windows_keeps_each_real_version_once() -> None:
    _reset("DGS10")
    fake = FakeFred(_daily_truth(2500))
    with SessionLocal() as db, fake.client() as client:
        stats = ingest_series(db, client, "DGS10", backfill=True)
    assert len(fake.windows) == 2 and fake.windows[-1][1] == OPEN_END
    assert stats["fetched"] > len(fake.truth)
    assert _stored("DGS10") == sorted(fake.truth)


def test_incremental_run_adds_only_new_versions_and_is_idempotent() -> None:
    _reset("DGS10")
    fake = FakeFred(_daily_truth(2500))
    with SessionLocal() as db, fake.client() as client:
        ingest_series(db, client, "DGS10", backfill=True)
        last = max(v.realtime_start for v in fake.truth)
        revised = Version(fake.truth[2400].date, last + timedelta(days=1), 99.0)
        new_day = Version(last, last + timedelta(days=1), 3.5)
        fake.truth += [revised, new_day]
        stats = ingest_series(db, client, "DGS10")
        again = ingest_series(db, client, "DGS10")
    assert stats["new"] == 2 and again["new"] == 0
    assert fake.windows[-1][0] >= last - timedelta(days=7)
    assert _stored("DGS10") == sorted(fake.truth)


def test_job_without_key_does_nothing_and_exits_ok(monkeypatch, capsys) -> None:
    monkeypatch.setattr(config, "FRED_API_KEY", "")
    monkeypatch.setattr(fred_job, "FredClient", lambda *a, **k: pytest.fail("no HTTP without a key"))
    assert fred_job.main([]) == 0
    assert "FRED_API_KEY が無い" in capsys.readouterr().out


def test_job_ingests_named_series(monkeypatch) -> None:
    _reset("VIXCLS")
    fake = FakeFred([Version(date(2024, 3, 1), date(2024, 3, 1), 14.2)])
    monkeypatch.setattr(config, "FRED_API_KEY", "k")
    monkeypatch.setattr(fred_job, "FredClient", lambda _key: fake.client())
    assert fred_job.main(["--series", "VIXCLS"]) == 0
    assert _stored("VIXCLS") == fake.truth
    with SessionLocal() as db:
        assert db.get(FredSeries, "VIXCLS").title == "fake"


@pytest.fixture
def seeded():
    with SessionLocal() as db:
        db.execute(delete(FredObservation))
        db.execute(delete(FredSeries))
        db.commit()
        for sid in ("CPIAUCSL", "DGS10"):
            db.add(FredSeries(series_id=sid, title=sid, units="u", frequency="f", fetched_at=V0))
        db.execute(insert(FredObservation), [
            {"series_id": "CPIAUCSL", "date": date(2023, 12, 1), "realtime_start": date(2024, 1, 11), "value": 308.85},
            {"series_id": "CPIAUCSL", "date": date(2024, 1, 1), "realtime_start": date(2024, 2, 13), "value": 309.685},
            {"series_id": "CPIAUCSL", "date": date(2024, 1, 1), "realtime_start": date(2025, 2, 12), "value": 309.794},
            {"series_id": "CPIAUCSL", "date": date(2024, 1, 1), "realtime_start": date(2026, 2, 13), "value": 309.698},
            {"series_id": "DGS10", "date": date(2024, 3, 1), "realtime_start": date(2024, 3, 4), "value": 4.19},
            {"series_id": "DGS10", "date": date(2024, 3, 4), "realtime_start": date(2024, 3, 5), "value": 4.22},
        ])
        db.commit()


def _value(args: dict) -> dict:
    text, is_error = m.call_tool("macro_value", args)
    assert not is_error, text
    return json.loads(text)


@pytest.mark.parametrize(("as_of", "expected_date", "value"), [
    ("2024-03-06T23:59:58+09:00", "2024-03-01", 4.19),
    ("2024-03-06T23:59:59+09:00", "2024-03-04", 4.22),
])
def test_a_version_is_readable_from_the_next_day_2359_59_jst(seeded, as_of, expected_date, value) -> None:
    body = _value({"series_id": "DGS10", "date": "2024-03-04", "as_of": as_of})
    assert (body["date"], body["value"]) == (expected_date, value)
    series, _ = m.call_tool("macro_series", {"series_id": "dgs10", "from": "2024-03-01", "to": "2024-03-08", "as_of": as_of})
    assert ("2024-03-04\t4.22\t2024-03-05" in series) == (expected_date == "2024-03-04")


@pytest.mark.parametrize(("as_of", "value", "versions"), [
    ("2024-02-14T23:59:59+09:00", 309.685, 1),
    ("2025-02-13T23:59:58+09:00", 309.685, 1),
    ("2025-02-13T23:59:59+09:00", 309.794, 2),
    (None, 309.698, 3),
])
def test_revised_value_is_the_one_known_at_as_of(seeded, as_of, value, versions) -> None:
    args = {"series_id": "CPIAUCSL", "date": "2024-01-31"} | ({"as_of": as_of} if as_of else {})
    body = _value(args)
    assert (body["date"], body["value"], body["versions"], body["first_release"]) == (
        "2024-01-01", value, versions, "2024-02-13")


def test_before_first_release_the_previous_month_is_returned(seeded) -> None:
    body = _value({"series_id": "CPIAUCSL", "date": "2024-01-01", "as_of": "2024-02-13T23:00+09:00"})
    assert (body["date"], body["fallback"]) == ("2023-12-01", True)
    listed, _ = m.call_tool("macro_list", {"as_of": "2024-02-13T23:00+09:00"})
    row = next(line for line in listed.splitlines() if line.startswith("CPIAUCSL\t"))
    assert row.endswith("\t2023-12-01\t308.85")


def test_when_a_version_becomes_readable_is_explained_only_by_macro_list(seeded) -> None:
    listed, _ = m.call_tool("macro_list", {})
    series, _ = m.call_tool("macro_series", {"series_id": "DGS10", "from": "2024-03-01", "to": "2024-03-08"})
    value, _ = m.call_tool("macro_value", {"series_id": "DGS10", "date": "2024-03-04"})
    assert "見える時刻" in listed and "見える時刻" not in series + value


def test_unknown_series_is_an_error(seeded) -> None:
    text, is_error = m.call_tool("macro_value", {"series_id": "SP500", "date": "2024-01-01"})
    assert is_error and "macro_list" in text
