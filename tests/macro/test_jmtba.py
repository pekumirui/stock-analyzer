from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m

from app import jmtba
from app.db import SessionLocal
from app.models import JmtbaRelease, JmtbaValue
from jobs import jmtba as jmtba_job

DATA = Path(__file__).parent / "testdata" / "jmtba"
BASE = "https://jmtba.test/wjmtbap/wp-content/uploads"
INDEX = "https://jmtba.test/statistics/"
NOW = datetime(2026, 12, 10, 16, 20)
CREATED = {
    "sokuhou2610": datetime(2026, 10, 8, 13, 22, 36),
    "sokuhou2611": datetime(2026, 11, 10, 11, 6, 36),
    "sokuhou2612": datetime(2026, 12, 9, 9, 59, 33),
    "kakuhou2609": datetime(2026, 10, 26, 11, 35, 32),
    "kakuhou2610": datetime(2026, 12, 2, 8, 30, 30),
}
REG = jmtba.load_registry()


def _text(name: str) -> str:
    return (DATA / f"{name}.txt").read_text(encoding="utf-8")


def _parse(name: str, text: str | None = None) -> jmtba.Report:
    return jmtba.parse(_text(name) if text is None else text, name[:7], REG)


def test_preliminary_report_reads_total_domestic_foreign_and_next_date() -> None:
    r = _parse("sokuhou2612")
    assert r.month == "2026-11"
    assert r.cells["jmtba.orders.total"] == jmtba.Cell(200309, 98.0, 146.2)
    assert (r.cells["jmtba.orders.domestic"].value, r.cells["jmtba.orders.foreign"].value) == (55137, 145172)
    assert r.next_scheduled_at == datetime(2027, 1, 13, 15, 0)
    assert _parse("sokuhou2611").cells["jmtba.orders.total"].value == 204377


def test_final_report_reads_both_pages() -> None:
    r = _parse("kakuhou2610")
    c = r.cells
    assert r.month == "2026-10" and r.next_scheduled_at is None
    assert c["jmtba.orders.total"] == jmtba.Cell(204378, 91.6, 142.5)
    assert (c["jmtba.orders.domestic"].value, c["jmtba.orders.foreign"].value) == (52293, 152085)
    assert c["jmtba.orders.domestic.general"].value == 22372
    assert c["jmtba.backlog"] == jmtba.Cell(1139730, 103.8, 150.7)
    assert c["jmtba.sales"] == jmtba.Cell(162867, 88.2, 135.8)
    assert c["jmtba.orders.foreign.china"] == jmtba.Cell(40129, 82.3, 126.2)
    assert c["jmtba.orders.foreign.east_asia_other"] == jmtba.Cell(0, None, None)
    assert c["jmtba.orders.foreign.uk"].value == 2587
    assert c["jmtba.orders.foreign.eu"].value == 14842


def test_2009_report_has_no_country_page_and_a_late_month_schedule() -> None:
    r = _parse("kakuhou0901")
    assert r.month == "2009-01"
    assert r.cells["jmtba.orders.total"] == jmtba.Cell(19037, 51.6, 15.9)
    assert r.cells["jmtba.orders.domestic.transport"] == jmtba.Cell(0, None, None)
    assert "jmtba.orders.foreign.china" not in r.cells and "jmtba.orders.domestic.construction" not in r.cells
    assert r.next_scheduled_at == datetime(2009, 3, 31, 23, 59, 59)


def test_label_split_over_lines_and_negative_values() -> None:
    old = _parse("kakuhou0907").cells
    assert old["jmtba.orders.foreign.singapore"].value == 119
    assert old["jmtba.orders.foreign.india"].value == 660
    assert old["jmtba.orders.foreign.russia"].value > 0 and "jmtba.orders.foreign.russia_other" not in old
    mid = _parse("kakuhou1501").cells
    assert mid["jmtba.orders.foreign.taiwan"].value == 2887
    assert mid["jmtba.orders.foreign.oceania_other"] == jmtba.Cell(-2, None, None)
    assert mid["jmtba.orders.domestic.construction"].value > 0


@pytest.mark.parametrize(("name", "uk_in_eu"), [("kakuhou1501", True), ("kakuhou2101", False)])
def test_uk_moves_from_eu_to_other_western_europe_in_2021(name: str, uk_in_eu: bool) -> None:
    c = _parse(name).cells
    eu_parts = ["germany", "italy", "france", "central_europe", "eu_other"] + (["uk"] if uk_in_eu else [])
    assert c["jmtba.orders.foreign.eu"].value == sum(c[f"jmtba.orders.foreign.{p}"].value for p in eu_parts)


def test_unknown_label_fails_the_report() -> None:
    with pytest.raises(jmtba.JmtbaError, match="ベトナム"):
        _parse("kakuhou2610", _text("kakuhou2610").replace("ベ ト ナ ム", "ミャンマー"))


def test_extra_row_fails_the_report() -> None:
    text = re.sub(r"(?m)^(\s*合\s+計)", "  ト ン ガ     5    1.0    1.0     5   1.0\n\\1", _text("kakuhou2610"), count=1)
    with pytest.raises(jmtba.JmtbaError, match="行数"):
        _parse("kakuhou2610", text)


def test_parts_that_do_not_add_up_fail_the_report() -> None:
    text = _text("kakuhou2610").replace("4,019      51.2", "4,018      51.2")
    with pytest.raises(jmtba.JmtbaError, match="east_asia"):
        _parse("kakuhou2610", text)


def test_listed_misprint_is_fixed_only_when_the_printed_value_matches() -> None:
    assert _parse("kakuhou1202").cells["jmtba.orders.foreign"] == jmtba.Cell(72019, 103.6, 95.2)
    other = _text("kakuhou1202").replace("72,019     103.8", "72,019     103.9")
    with pytest.raises(jmtba.JmtbaError, match="ページによって違う"):
        _parse("kakuhou1202", other)


def test_pdfinfo_creation_date_is_read_in_jst() -> None:
    assert jmtba.pdf_created_at("Title: x\nCreationDate:    2026-12-02T08:30:30+09\n") == datetime(2026, 12, 2, 8, 30, 30)
    assert jmtba.pdf_created_at("CreationDate:    2009-08-11T04:35:08Z\n") == datetime(2009, 8, 11, 13, 35, 8)
    assert jmtba.pdf_created_at("Producer: x\n") is None


SEEN = datetime(2026, 12, 10, 16, 20)
AT3 = datetime(2026, 11, 11, 15, 0)


@pytest.mark.parametrize(("created", "scheduled", "seen", "expected"), [
    (datetime(2026, 11, 10, 11, 6), AT3, SEEN, AT3),
    (datetime(2026, 11, 11, 15, 0), AT3, SEEN, AT3),
    (datetime(2026, 11, 11, 15, 30), AT3, SEEN, datetime(2026, 11, 11, 23, 59, 59)),
    (datetime(2026, 11, 20, 9, 0), AT3, SEEN, datetime(2026, 11, 20, 23, 59, 59)),
    (None, AT3, SEEN, AT3),
    (datetime(2026, 11, 10, 11, 6), None, SEEN, SEEN),
    (datetime(2026, 11, 10, 11, 6), AT3, datetime(2026, 11, 10, 17, 0), datetime(2026, 11, 10, 17, 0)),
])
def test_readable_from_is_never_earlier_than_the_evidence(created, scheduled, seen, expected) -> None:
    assert jmtba.readable_from(seen, created, scheduled) == expected


KAKUHOU_FOLDERS = {"kakuhou2610": "2026/12", "kakuhou2609": "2026/10"}


def _url(name: str, folder: str | None = None) -> str:
    return f"{BASE}/{folder or f'20{name[-4:-2]}/{name[-2:]}'}/{name}.pdf"


class FakeSite:
    def __init__(self) -> None:
        self.listed = [_url("sokuhou2612"), *(_url(n, folder) for n, folder in KAKUHOU_FOLDERS.items())]
        self.files = {_url(n, KAKUHOU_FOLDERS.get(n)): _text(n) for n in CREATED}
        self.fetched: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        assert "Mozilla" in request.headers["User-Agent"]
        if url == INDEX:
            body = "".join(f'<a href="{u}">x</a>' for u in self.listed)
            return httpx.Response(200, text=f'<html>{body}<a href="{BASE}/2026/12/syuyoutoukei2610.pdf">y</a></html>')
        self.fetched.append(url)
        if url in self.files:
            return httpx.Response(200, content=self.files[url].encode("utf-8"))
        return httpx.Response(404)

    def client(self) -> jmtba.JmtbaClient:
        return jmtba.JmtbaClient(INDEX, transport=httpx.MockTransport(self.handler), sleep=lambda _s: None)


def _read(data: bytes) -> jmtba.Pdf:
    text = data.decode("utf-8")
    return jmtba.Pdf(text, next((at for n, at in CREATED.items() if _text(n) == text), None))


def _reset() -> None:
    with SessionLocal() as db:
        db.execute(delete(JmtbaValue))
        db.execute(delete(JmtbaRelease))
        db.commit()


def _run(site: FakeSite, *, backfill: bool, now: datetime = NOW, archive_root: Path | None = None) -> list[str]:
    with SessionLocal() as db, site.client() as client:
        return jmtba.ingest(db, client, REG, backfill=backfill, now=now, read=_read, archive_root=archive_root)


def _stored() -> dict[tuple[str, str, str], float]:
    with SessionLocal() as db:
        return {(r.series_id, r.month, r.stage): r.value for r in db.execute(select(JmtbaValue)).scalars()}


@pytest.fixture
def site() -> FakeSite:
    _reset()
    return FakeSite()


def test_backfill_reads_listed_reports_and_recent_preliminaries_then_daily_run_is_idempotent(site, tmp_path) -> None:
    assert _run(site, backfill=True, archive_root=tmp_path) == []
    stored = _stored()
    assert stored[("jmtba.orders.total", "2026-10", "sokuhou")] == 204377
    assert stored[("jmtba.orders.total", "2026-10", "kakuhou")] == 204378
    assert stored[("jmtba.orders.total", "2026-09", "sokuhou")] > 0
    assert ("jmtba.orders.domestic.general", "2026-10", "sokuhou") not in stored
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(f"{n}.pdf" for n in CREATED)
    site.fetched.clear()
    assert _run(site, backfill=False, now=datetime(2026, 12, 11, 16, 20)) == []
    assert site.fetched == [] and _stored() == stored
    assert _run(site, backfill=True, now=datetime(2026, 12, 11, 16, 20)) == [] and _stored() == stored
    with SessionLocal() as db:
        assert db.get(JmtbaRelease, ("2026-10", "kakuhou")).first_seen_at == NOW


def test_daily_run_takes_only_unseen_reports(site) -> None:
    assert _run(site, backfill=False) == []
    assert {(mo, st) for _, mo, st in _stored()} == {("2026-11", "sokuhou"), ("2026-10", "kakuhou"), ("2026-09", "kakuhou")}
    assert not any("sokuhou2611" in u for u in site.fetched)


def test_listed_pdf_that_is_gone_or_misnamed_is_a_failure(site) -> None:
    gone, misnamed = _url("kakuhou2608", "2026/10"), _url("kakuhou2611", "2026/12")
    site.listed = [gone, misnamed]
    site.files[misnamed] = _text("kakuhou2610")
    assert _run(site, backfill=False) == ["kakuhou2608.pdf", "kakuhou2611.pdf"]
    assert _stored() == {}


def test_reupload_with_different_values_fails_loudly_and_keeps_the_stored_version(site, capsys) -> None:
    assert _run(site, backfill=False) == []
    before = _stored()
    moved = _url("kakuhou2610", "2027/01")
    site.listed = [_url("sokuhou2612"), moved]
    site.files[moved] = _text("kakuhou2610").replace("（うち建設機械）                       1,063",
                                                     "（うち建設機械）                       1,064")
    assert _run(site, backfill=False) == ["kakuhou2610.pdf"]
    assert "持っている版と値が違う" in capsys.readouterr().out
    assert _stored() == before


def test_reupload_with_the_same_values_only_moves_the_source(site) -> None:
    assert _run(site, backfill=False) == []
    moved = _url("kakuhou2610", "2027/01")
    site.listed = [moved]
    site.files[moved] = _text("kakuhou2610") + "\n"
    assert _run(site, backfill=False) == []
    with SessionLocal() as db:
        assert db.get(JmtbaRelease, ("2026-10", "kakuhou")).source_url == moved


def test_job_exit_code_follows_failures(site, monkeypatch) -> None:
    monkeypatch.setattr(jmtba_job, "JmtbaClient", lambda: site.client())
    monkeypatch.setattr(jmtba_job, "ingest",
                        lambda *a, **k: jmtba.ingest(*a, **{**k, "read": _read, "now": NOW, "archive_root": None}))
    assert jmtba_job.main([]) == 0
    bad = _url("kakuhou2611", "2026/12")
    site.listed = [bad]
    site.files[bad] = _text("kakuhou2610").replace("ベ ト ナ ム", "ミャンマー").replace("2026年10月分", "2026年11月分")
    assert jmtba_job.main([]) == 1


def _value(args: dict) -> dict:
    text, is_error = m.call_tool("macro_value", args)
    assert not is_error, text
    return json.loads(text)


@pytest.mark.parametrize(("as_of", "value", "release", "versions"), [
    ("2026-11-11T15:00:00+09:00", 204377, "速報", 1),
    ("2026-12-02T23:59:58+09:00", 204377, "速報", 1),
    ("2026-12-02T23:59:59+09:00", 204378, "確報", 2),
    (None, 204378, "確報", 2),
])
def test_macro_value_serves_the_version_visible_at_as_of(site, as_of, value, release, versions) -> None:
    _run(site, backfill=True)
    args = {"series_id": "JMTBA.orders.total", "date": "2026-10-31"} | ({"as_of": as_of} if as_of else {})
    body = _value(args)
    assert (body["date"], body["value"], body["release"], body["versions"]) == ("2026-10-01", value, release, versions)
    assert (body["first_release"], body["first_value"]) == ("速報", 204377)
    assert body["units"] == "百万円"


def test_before_the_scheduled_time_the_month_is_not_visible(site) -> None:
    _run(site, backfill=True)
    text, is_error = m.call_tool("macro_value", {"series_id": "jmtba.orders.total", "date": "2026-10-31",
                                                 "as_of": "2026-11-11T14:59:59+09:00"})
    assert is_error and "no jmtba.orders.total value" in text


def test_macro_series_and_list_include_jmtba(site) -> None:
    _run(site, backfill=True)
    text, is_error = m.call_tool("macro_series", {"series_id": "jmtba.orders.total", "from": "2026-01-01",
                                                  "to": "2026-12-31", "as_of": "2026-12-09T15:00:00+09:00"})
    assert not is_error, text
    assert "2026-10-01\t204378\t確報\t91.6\t142.5" in text
    assert "2026-11-01\t200309\t速報\t98\t146.2" in text
    breakdown, _ = m.call_tool("macro_series", {"series_id": "jmtba.orders.domestic.general", "from": "2026-01-01",
                                                "to": "2026-12-31"})
    assert "2026-10-01\t22372\t確報" in breakdown and "速報" not in breakdown.split("\n\n", 1)[1]
    listed, _ = m.call_tool("macro_list", {"as_of": "2026-12-09T14:59:59+09:00"})
    row = next(line for line in listed.splitlines() if line.startswith("jmtba.orders.total\t"))
    assert row.endswith("\t2026-10-01\t204378")
