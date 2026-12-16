from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.api.stats as stats_api
from app import boj, macro
from app.db import Base, get_session
from app.main import app as fastapi_app
from app.models import BojObservation, BojSeries


def _db(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'boj.db'}", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def test_parse_period_and_safe_published() -> None:
    assert boj.parse_period(202611, "Monthly") == date(2026, 11, 1)
    assert boj.parse_period(202604, "Quarterly") == date(2026, 10, 1)
    assert boj.parse_period(2026, "Annual") == date(2026, 4, 1)

    assert boj.safe_published(date(2026, 11, 1), "Monthly") == date(2026, 12, 31)
    assert boj.safe_published(date(2026, 12, 1), "Monthly") == date(2027, 1, 31)
    assert boj.safe_published(date(2026, 1, 1), "Quarterly") == date(2026, 4, 30)
    assert boj.safe_published(date(2026, 10, 1), "Quarterly") == date(2026, 12, 31)
    assert boj.safe_published(date(2026, 4, 1), "Annual", "mar") == date(2026, 4, 30)
    assert boj.safe_published(date(2026, 4, 1), "Annual", "dec") == date(2026, 12, 31)
    assert boj.safe_published(date(2026, 4, 1), "Annual", "est") == date(2027, 4, 30)
    assert boj.safe_published(date(2026, 4, 1), "Annual", "act") == date(2027, 7, 31)

    assert boj.initial_published(date(2026, 11, 1), "Monthly", "", date(2026, 12, 2)) == date(2026, 12, 2)
    assert boj.initial_published(date(2026, 10, 1), "Monthly", "", date(2026, 12, 2)) == date(2026, 11, 30)
    assert boj.initial_published(date(2026, 4, 1), "Annual", "dec", date(2026, 12, 15)) == date(2026, 12, 15)
    assert boj.initial_published(date(2025, 4, 1), "Annual", "dec", date(2026, 12, 15)) == date(2025, 12, 31)

    with pytest.raises(boj.BojError):
        boj.parse_period(202605, "Quarterly")


def test_ingest_idempotent_and_records_revisions(tmp_path: Path) -> None:
    session_factory = _db(tmp_path)
    entries = [
        {
            "id": "boj.cgpi.domestic",
            "db": "PR01",
            "code": "PRCG20_2200000000",
            "frequency": "Monthly",
            "label": "国内企業物価指数（総平均）",
            "short": "国内企業物価",
            "group": "日銀・マネー・物価",
            "unit": "",
            "digits": 1,
            "change": "pct",
            "list": True,
        }
    ]
    payloads = [
        {
            "STATUS": 200, "MESSAGEID": "M181000I", "NEXTPOSITION": None,
            "RESULTSET": [{
                "SERIES_CODE": "PRCG20_2200000000",
                "NAME_OF_TIME_SERIES_J": "[国内企業物価指数] 総平均",
                "UNIT_J": "2020年=100",
                "FREQUENCY": "MONTHLY",
                "LAST_UPDATE": 20261210,
                "VALUES": {"SURVEY_DATES": [202610, 202611], "VALUES": [137.2, 138.0]},
            }],
        },
        {
            "STATUS": 200, "MESSAGEID": "M181000I", "NEXTPOSITION": None,
            "RESULTSET": [{
                "SERIES_CODE": "PRCG20_2200000000",
                "NAME_OF_TIME_SERIES_J": "[国内企業物価指数] 総平均",
                "UNIT_J": "2020年=100",
                "FREQUENCY": "MONTHLY",
                "LAST_UPDATE": 20261210,
                "VALUES": {"SURVEY_DATES": [202610, 202611], "VALUES": [137.2, 138.0]},
            }],
        },
        {
            "STATUS": 200, "MESSAGEID": "M181000I", "NEXTPOSITION": None,
            "RESULTSET": [{
                "SERIES_CODE": "PRCG20_2200000000",
                "NAME_OF_TIME_SERIES_J": "[国内企業物価指数] 総平均",
                "UNIT_J": "2020年=100",
                "FREQUENCY": "MONTHLY",
                "LAST_UPDATE": 20270114,
                "VALUES": {"SURVEY_DATES": [202610, 202611, 202612], "VALUES": [137.2, 138.4, 139.0]},
            }],
        },
    ]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = payloads[calls["n"]]
        calls["n"] += 1
        return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

    with session_factory() as db, boj.BojClient(transport=httpx.MockTransport(handler), sleep=lambda _: None) as client:
        assert boj.ingest(db, client, entries, backfill=True, now=datetime(2026, 12, 16, 9, 10)) == []
        assert db.query(BojObservation).count() == 2

        assert boj.ingest(db, client, entries, backfill=False, now=datetime(2026, 12, 17, 9, 10)) == []
        assert db.query(BojObservation).count() == 2

        assert boj.ingest(db, client, entries, backfill=False, now=datetime(2027, 1, 14, 9, 10)) == []
        rows = db.query(BojObservation).order_by(BojObservation.date, BojObservation.published).all()
        assert [(r.date, r.published, r.value) for r in rows] == [
            (date(2026, 10, 1), date(2026, 11, 30), 137.2),
            (date(2026, 11, 1), date(2026, 12, 10), 138.0),
            (date(2026, 11, 1), date(2027, 1, 14), 138.4),
            (date(2026, 12, 1), date(2027, 1, 14), 139.0),
        ]
        series = db.get(BojSeries, "boj.cgpi.domestic")
        assert series is not None and series.last_updated == date(2027, 1, 14)


def test_boj_client_pagination_and_retry() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503, text="busy")
        pos = request.url.params.get("startPosition")
        if pos is None:
            body = {
                "STATUS": 200, "MESSAGEID": "M181000I", "NEXTPOSITION": 2,
                "RESULTSET": [{
                    "SERIES_CODE": "MABS1AN11", "NAME_OF_TIME_SERIES_J": "MB",
                    "UNIT_J": "億円", "FREQUENCY": "MONTHLY", "LAST_UPDATE": 20261202,
                    "VALUES": {"SURVEY_DATES": [202610], "VALUES": [5325717]},
                }],
            }
        else:
            body = {
                "STATUS": 200, "MESSAGEID": "M181000I", "NEXTPOSITION": None,
                "RESULTSET": [{
                    "SERIES_CODE": "MABS1AN11", "NAME_OF_TIME_SERIES_J": "MB",
                    "UNIT_J": "億円", "FREQUENCY": "MONTHLY", "LAST_UPDATE": 20261202,
                    "VALUES": {"SURVEY_DATES": [202611], "VALUES": [5308554]},
                }],
            }
        return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

    with boj.BojClient(transport=httpx.MockTransport(handler), sleep=lambda _: None) as client:
        out = client.fetch_codes("MD01", ["MABS1AN11"], "Monthly", "202610")
    assert out["MABS1AN11"].points == [(date(2026, 10, 1), 5325717.0), (date(2026, 11, 1), 5308554.0)]


def test_boj_stats_page_monetary_base_and_tankan_annual(tmp_path: Path, monkeypatch) -> None:
    session_factory = _db(tmp_path)

    def add_obs(db, sid: str, d: date, stage: str, pub: date, val: float) -> None:
        db.add(BojObservation(
            series_id=sid, date=d, stage=stage, published=pub,
            readable_from=boj.readable_from(pub), value=val,
        ))

    now = datetime(2026, 12, 16, 15, 0)
    with session_factory() as db:
        for sid, db_name, title, units, freq in [
            ("boj.mb.total", "MD01", "マネタリーベース平均残高", "億円", "Monthly"),
            ("boj.mb.banknotes", "MD01", "日本銀行券発行高", "億円", "Monthly"),
            ("boj.mb.coins", "MD01", "貨幣流通高", "億円", "Monthly"),
            ("boj.mb.current_deposits", "MD01", "日銀当座預金", "億円", "Monthly"),
            ("boj.tankan.fx.large_mfg", "CO", "短観 想定為替レート", "円/ドル", "Annual"),
        ]:
            db.add(BojSeries(
                series_id=sid, db_name=db_name, title=title, units=units,
                frequency=freq, last_updated=date(2026, 12, 15), fetched_at=now,
            ))
        add_obs(db, "boj.mb.total", date(2026, 11, 1), "", date(2026, 12, 2), 5308554)
        add_obs(db, "boj.mb.banknotes", date(2026, 11, 1), "", date(2026, 12, 2), 1141821)
        add_obs(db, "boj.mb.coins", date(2026, 11, 1), "", date(2026, 12, 2), 45737)
        add_obs(db, "boj.mb.current_deposits", date(2026, 11, 1), "", date(2026, 12, 2), 4120996)

        add_obs(db, "boj.tankan.fx.large_mfg", date(2025, 4, 1), "act", date(2026, 7, 2), 149.32)
        add_obs(db, "boj.tankan.fx.large_mfg", date(2026, 4, 1), "mar", date(2026, 4, 2), 148.91)
        add_obs(db, "boj.tankan.fx.large_mfg", date(2026, 4, 1), "dec", date(2026, 12, 15), 155.68)
        db.commit()

        s_fx = macro.find(db, "boj.tankan.fx.large_mfg")
        hist_may = macro.history(db, s_fx, as_of=datetime(2026, 5, 1, 0, 0))
        assert [(p.date, p.latest.release, p.latest.value) for p in hist_may] == [
            (date(2026, 4, 1), "3月調査", 148.91),
        ]

    def override_session():
        with session_factory() as db:
            yield db

    fastapi_app.dependency_overrides[get_session] = override_session
    monkeypatch.setattr(stats_api, "_now", lambda: now)
    try:
        client = TestClient(fastapi_app)
        mb = client.get("/api/stats/boj.mb.total").json()
        assert mb["freq"] == "monthly"
        assert mb["latest"]["value"] == pytest.approx(530.8554)
        assert [p["id"] for p in mb["parts"]] == ["boj.mb.banknotes", "boj.mb.coins", "boj.mb.current_deposits"]
        assert len(mb["chart"]) == 4
        assert [r["id"] for r in mb["breakdowns"][0]["rows"]] == [
            "boj.mb.current_deposits", "boj.mb.banknotes", "boj.mb.coins",
        ]

        fx = client.get("/api/stats/boj.tankan.fx.large_mfg").json()
        assert fx["freq"] == "annual"
        assert fx["latest"]["badge"] == "12月調査"
        assert fx["latest"]["value"] == pytest.approx(155.68)
        assert fx["latest"]["first"] == {"label": "3月調査", "value": 148.91, "published": "2026-04-02"}
        assert fx["chart"][0]["provisional"] == ["2026-04-01"]
        assert len(fx["revisions"]) == 1 and fx["revisions"][0]["diff"] == pytest.approx(6.77)
    finally:
        fastapi_app.dependency_overrides.clear()


def test_boj_job_main_runs_with_mocked_client(tmp_path: Path, monkeypatch) -> None:
    import jobs.boj as boj_job

    session_factory = _db(tmp_path)
    body = {
        "STATUS": 200, "MESSAGEID": "M181000I", "NEXTPOSITION": None,
        "RESULTSET": [{
            "SERIES_CODE": "PRCG20_2200000000",
            "NAME_OF_TIME_SERIES_J": "[国内企業物価指数] 総平均",
            "UNIT_J": "2020年=100",
            "FREQUENCY": "MONTHLY",
            "LAST_UPDATE": 20261210,
            "VALUES": {"SURVEY_DATES": [202611], "VALUES": [138.0]},
        }],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

    monkeypatch.setattr(boj_job, "SessionLocal", session_factory)
    monkeypatch.setattr(boj_job, "BojClient", lambda: boj.BojClient(transport=httpx.MockTransport(handler)))
    assert boj_job.main(["--series", "boj.cgpi.domestic"]) == 0
    with session_factory() as db:
        assert db.query(BojObservation).count() == 1
