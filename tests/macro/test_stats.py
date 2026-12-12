from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert

from app import macro, stats
from app.api import stats as stats_api
from app.db import SessionLocal
from app.main import app
from app.models import FredObservation, FredSeries, JmtbaRelease, JmtbaValue

SEEN = datetime(2026, 12, 10, 14, 58)
BEFORE_NEXT = datetime(2026, 12, 10, 18, 0)

FRED = {
    "DGS10": ("Daily", [
        (date(2025, 12, 5), date(2025, 12, 8), 4.17),
        (date(2026, 12, 4), date(2026, 12, 7), 5.01),
        (date(2026, 12, 7), date(2026, 12, 8), 5.01),
        (date(2026, 12, 8), date(2026, 12, 9), 5.08),
    ]),
    "PAYEMS": ("Monthly", [
        (date(2025, 11, 1), date(2025, 12, 16), 158449.0),
        (date(2026, 9, 1), date(2026, 10, 2), 159044.0),
        (date(2026, 9, 1), date(2026, 11, 6), 159128.0),
        (date(2026, 9, 1), date(2026, 12, 4), 159071.0),
        (date(2026, 10, 1), date(2026, 11, 6), 159293.0),
        (date(2026, 10, 1), date(2026, 12, 4), 159215.0),
        (date(2026, 11, 1), date(2026, 12, 4), 159209.0),
    ]),
    "CPIAUCSL": ("Monthly", [
        (date(2025, 9, 1), date(2025, 10, 24), 324.368),
        (date(2026, 9, 1), date(2026, 10, 14), 336.298),
        (date(2026, 10, 1), date(2026, 11, 10), 337.476),
    ]),
}

RELEASES = [
    ("sokuhou", "2026-09", datetime(2026, 10, 8, 13, 22), datetime(2026, 11, 11, 15, 0)),
    ("sokuhou", "2026-10", datetime(2026, 11, 10, 11, 6), datetime(2026, 12, 9, 15, 0)),
    ("sokuhou", "2026-11", datetime(2026, 12, 9, 9, 59), datetime(2027, 1, 13, 15, 0)),
    ("kakuhou", "2026-09", datetime(2026, 10, 26, 11, 35), datetime(2026, 12, 2, 23, 59, 59)),
    ("kakuhou", "2026-10", datetime(2026, 12, 2, 8, 30), None),
]

VALUES = [
    ("jmtba.orders.total", "2026-09", "sokuhou", 223209, 112.8, 160.4),
    ("jmtba.orders.total", "2026-09", "kakuhou", 223205, 112.8, 160.4),
    ("jmtba.orders.total", "2026-10", "sokuhou", 204377, 91.6, 142.5),
    ("jmtba.orders.total", "2026-10", "kakuhou", 204378, 91.6, 142.5),
    ("jmtba.orders.total", "2026-11", "sokuhou", 200309, 98.0, 146.2),
    ("jmtba.orders.domestic", "2026-09", "sokuhou", 63930, 124.1, 146.5),
    ("jmtba.orders.domestic", "2026-09", "kakuhou", 63929, 124.1, 146.5),
    ("jmtba.orders.domestic", "2026-10", "sokuhou", 52290, 81.8, 146.5),
    ("jmtba.orders.domestic", "2026-10", "kakuhou", 52293, 81.8, 146.5),
    ("jmtba.orders.domestic", "2026-11", "sokuhou", 55137, 105.4, 172.4),
    ("jmtba.orders.foreign", "2026-09", "sokuhou", 159279, 108.8, 166.8),
    ("jmtba.orders.foreign", "2026-09", "kakuhou", 159276, 108.8, 166.8),
    ("jmtba.orders.foreign", "2026-10", "sokuhou", 152087, 95.5, 141.1),
    ("jmtba.orders.foreign", "2026-10", "kakuhou", 152085, 95.5, 141.1),
    ("jmtba.orders.foreign", "2026-11", "sokuhou", 145172, 95.5, 138.2),
    ("jmtba.backlog", "2026-09", "kakuhou", 1098219, 103.6, 149.8),
    ("jmtba.backlog", "2026-10", "kakuhou", 1139730, 103.8, 150.7),
    ("jmtba.orders.domestic.general", "2026-10", "kakuhou", 22372, 98.0, 154.4),
    ("jmtba.orders.domestic.auto", "2026-10", "kakuhou", 7340, 91.0, 89.3),
    ("jmtba.orders.foreign.china", "2026-10", "kakuhou", 40129, 90.0, 126.2),
    ("jmtba.orders.foreign.usa", "2026-10", "kakuhou", 52604, 110.0, 185.9),
]


@pytest.fixture(scope="module", autouse=True)
def seeded():
    with SessionLocal() as db:
        for table in (FredObservation, FredSeries, JmtbaValue, JmtbaRelease):
            db.execute(delete(table))
        for sid, (freq, rows) in FRED.items():
            db.add(FredSeries(series_id=sid, title=f"{sid} title", units="u", frequency=freq, fetched_at=SEEN))
            db.execute(insert(FredObservation), [
                {"series_id": sid, "date": d, "realtime_start": rs, "value": v} for d, rs, v in rows])
        db.execute(insert(JmtbaRelease), [
            {"month": m, "stage": st, "source_url": f"https://example.invalid/{st}{m}.pdf", "sha256": "0" * 64,
             "pdf_created_at": pdf, "next_scheduled_at": nxt, "first_seen_at": SEEN}
            for st, m, pdf, nxt in RELEASES])
        db.execute(insert(JmtbaValue), [
            {"series_id": sid, "month": m, "stage": st, "value": v, "mom": mom, "yoy": yoy}
            for sid, m, st, v, mom, yoy in VALUES])
        db.commit()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(stats_api, "_now", lambda: BEFORE_NEXT)
    return TestClient(app)


def _rows(client) -> dict[str, dict]:
    body = client.get("/api/stats").json()
    return {r["id"]: r for r in body["rows"]}


def test_daily_row_compares_with_the_previous_day_and_the_last_day_on_or_before_a_year_ago(client) -> None:
    row = _rows(client)["DGS10"]
    p = row["point"]
    assert (row["freq"], row["unit"], row["depth"]) == ("daily", "%", 0)
    assert (p["period"], p["value"], p["published"], p["badge"], p["first"]) == ("2026-12-08", 5.08, "2026-12-09", None, None)
    assert p["change"] == {"value": pytest.approx(0.07), "unit": "pt", "published": False}
    assert p["yoy"] == {"value": pytest.approx(0.91), "unit": "pt", "published": False}


def test_revised_monthly_row_shows_the_first_release_and_compares_latest_with_latest(client) -> None:
    rows = _rows(client)
    p = rows["PAYEMS"]["point"]
    assert (p["period"], p["value"], p["badge"], p["first"]) == ("2026-11-01", 159209, None, None)
    assert p["change"] == {"value": -6, "unit": "千人", "published": False}
    assert p["yoy"] == {"value": 760, "unit": "千人", "published": False}
    page = client.get("/api/stats/PAYEMS").json()
    oct_ = page["recent"][1]
    assert (oct_["period"], oct_["value"], oct_["badge"]) == ("2026-10-01", 159215, "改定")
    assert oct_["first"] == {"label": "初回", "value": 159293, "published": "2026-11-06"}
    assert oct_["change"]["value"] == 159215 - 159071
    sep = next(r for r in page["revisions"] if r["period"] == "2026-09-01")
    assert (sep["first"]["value"], sep["latest"]["value"], sep["diff"], sep["count"]) == (159044, 159071, 27, 2)


def test_missing_year_ago_value_gives_no_yoy(client) -> None:
    p = _rows(client)["CPIAUCSL"]["point"]
    assert p["period"] == "2026-10-01"
    assert p["yoy"] is None
    assert p["change"]["value"] == pytest.approx((337.476 / 336.298 - 1) * 100)


def test_machine_tools_list_total_with_domestic_and_foreign_children_and_published_ratios(client) -> None:
    body = client.get("/api/stats").json()
    ids = [r["id"] for r in body["rows"] if r["group"] == "工作機械受注"]
    assert ids == ["jmtba.orders.total", "jmtba.orders.domestic", "jmtba.orders.foreign", "jmtba.backlog"]
    rows = {r["id"]: r for r in body["rows"]}
    assert [rows[i]["depth"] for i in ids] == [0, 1, 1, 0]
    total = rows["jmtba.orders.total"]["point"]
    assert (total["period"], total["value"], total["badge"], total["published"]) == ("2026-11-01", 200309, "速報", "2026-12-09")
    assert total["yoy"] == {"value": pytest.approx(46.2), "unit": "%", "published": True}
    assert total["change"] == {"value": pytest.approx(-2.0), "unit": "%", "published": True}
    backlog = rows["jmtba.backlog"]["point"]
    assert (backlog["period"], backlog["value"], backlog["badge"]) == ("2026-10-01", 1139730, "確報")
    assert "jmtba.orders.domestic.general" not in rows


def test_final_release_carries_the_revision_from_the_preliminary(client) -> None:
    news = client.get("/api/stats").json()["news"]
    final = next(n for n in news if n["series_id"] == "jmtba.orders.total" and n["release"] == "確報")
    assert (final["date"], final["period"], final["point"]["value"]) == ("2026-12-02", "2026-10-01", 204378)
    assert final["revisions"][0] == {"label": "受注総額", "period": "2026-10-01", "before": 204377, "after": 204378,
                                     "since": "速報"}
    assert {r["label"] for r in final["revisions"]} == {"受注総額", "内需", "外需"}
    page = client.get("/api/stats/jmtba.orders.total").json()
    oct_ = page["revisions"][0]
    assert (oct_["period"], oct_["first"]["label"], oct_["first"]["value"], oct_["latest"]["label"],
            oct_["latest"]["value"], oct_["diff"]) == ("2026-10-01", "速報", 204377, "確報", 204378, 1)


def test_news_skips_dailies_and_lists_the_announced_next_release_first(client) -> None:
    news = client.get("/api/stats").json()["news"]
    assert "DGS10" not in {n["series_id"] for n in news}
    head = news[0]
    assert (head["kind"], head["series_id"], head["period"], head["release"], head["at"]) == (
        "scheduled", "jmtba.orders.total", "2026-12-01", "速報", "2027-01-13T15:00:00")
    released = [n for n in news if n["kind"] == "release"]
    assert [n["date"] for n in released] == sorted((n["date"] for n in released), reverse=True)
    payems = next(n for n in released if n["series_id"] == "PAYEMS")
    assert [(r["period"], r["before"], r["after"]) for r in payems["revisions"]] == [
        ("2026-10-01", 159293, 159215), ("2026-09-01", 159128, 159071)]


def test_a_passed_schedule_is_not_listed(client, monkeypatch) -> None:
    monkeypatch.setattr(stats_api, "_now", lambda: datetime(2027, 1, 13, 15, 0))
    news = client.get("/api/stats").json()["news"]
    assert all(n["kind"] == "release" for n in news)
    assert client.get("/api/stats/jmtba.orders.total").json()["next"] is None


def test_machine_tools_page_has_parts_breakdowns_and_marks_the_preliminary_month(client) -> None:
    page = client.get("/api/stats/jmtba.orders.total").json()
    assert page["next"] == {"at": "2027-01-13T15:00:00", "release": "速報", "period": "2026-12-01"}
    assert [(p["label"], p["point"]["value"]) for p in page["parts"]] == [("内需", 55137), ("外需", 145172)]
    main, *parts = page["chart"]
    assert main["points"][-1] == ["2026-11-01", 200309] and main["provisional"] == ["2026-11-01"]
    assert [c["id"] for c in parts] == ["jmtba.orders.domestic", "jmtba.orders.foreign"]
    tables = {b["title"]: b for b in page["breakdowns"]}
    domestic = tables["内需 業種別"]
    assert (domestic["period"], domestic["badge"]) == ("2026-10-01", "確報")
    assert [(r["label"], r["point"]["value"], r["point"]["yoy"]["value"]) for r in domestic["rows"]] == [
        ("一般機械", 22372, pytest.approx(54.4)), ("自動車", 7340, pytest.approx(-10.7))]
    assert [r["label"] for r in tables["外需 国・地域別（主な国）"]["rows"]] == ["アメリカ", "中国"]
    assert page["recent"][1]["first"] == {"label": "速報", "value": 204377, "published": "2026-11-11"}


def test_series_without_children_has_one_chart_line_and_no_breakdowns(client) -> None:
    page = client.get("/api/stats/dgs10").json()
    assert page["id"] == "DGS10" and page["source"] == "FRED DGS10: DGS10 title"
    assert len(page["chart"]) == 1 and page["parts"] == [] and page["breakdowns"] == [] and page["revisions"] == []


def test_unknown_series_is_404(client) -> None:
    r = client.get("/api/stats/NOPE")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_registry_views_name_known_series_and_known_change_rules() -> None:
    with SessionLocal() as db:
        cat = macro.catalog(db)
    ids = {s.id for s in cat}
    for s in cat:
        assert s.view.change in stats.COMPUTED or s.view.change == "published", s.id
        named = [*s.view.parts, *(c for b in s.view.breakdowns for c in b.series)]
        assert set(named) <= ids, (s.id, set(named) - ids)
    assert sum(s.view.listed for s in cat) == 25
