from __future__ import annotations

import json
from datetime import date, datetime
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal, engine
from app.main import app
from app.models import (
    MonthlyElement, MonthlyElementSource, MonthlyIssuer, MonthlyPublication, MonthlyTable,
    MonthlyValue, Statement, Stock,
)
from jobs.monthly import publication_claim
from jobs.monthly.ir_monthly_html_ingest import PostOk, Sidecar, post_ingest
from jobs.monthly.publication_claim import sibling_exact_claims

CODE = "65560"
YEAR = 2026
MONTHS = (3, 4, 5)
AS_OF = "2026-07-10"
ELEMENT = "売上高"

PUBLICATIONS: dict[str, tuple[dict | None, tuple]] = {
    "tdnet_exact": (
        {"basis": "tdnet", "on": "2026-07-10", "time": "15:30:00", "ref": "new.pdf"},
        ("tdnet", "2026-07-10", "15:30:00", None, "new.pdf", "exact"),
    ),
    "tdnet_estimated": (
        {"basis": "tdnet", "on": "2026-07-10", "confidence": "estimated", "ref": "new.pdf"},
        ("tdnet", "2026-07-10", None, None, "new.pdf", "estimated"),
    ),
    "first_seen": (
        {"basis": "first_seen", "on": "2026-07-10", "ref": "new.html"},
        ("first_seen", "2026-07-10", None, None, "new.html", "estimated"),
    ),
    "unknown_no_page_date": (
        {"basis": "unknown", "reason": "no_page_date", "ref": "new.html"},
        ("unknown", None, None, "no_page_date", "new.html", "unknown"),
    ),
    "omitted": (None, ("unknown", None, None, "unspecified", None, "unknown")),
}


def _old(month: int) -> tuple:
    return ("tdnet", f"2026-{month + 1:02d}-08", None, None, f"old-{month}.pdf", "exact")


def _subsets(items: tuple[int, ...]) -> list[frozenset[int]]:
    return [frozenset(c) for n in range(len(items) + 1) for c in combinations(items, n)]


MANUAL = ("unknown", None, None, "manual", None, "unknown")


def expected_rows(before: frozenset[int], listed: frozenset[int], pub_key: str) -> dict[int, tuple]:
    dated_row = PUBLICATIONS[pub_key][1]
    history = ("unknown", None, None, "carried_history", dated_row[4], "unknown")
    newest = max(listed)
    rows = {month: _old(month) for month in before}
    for month in listed - before:
        rows[month] = dated_row if month == newest else history
    return rows


def expected_put_rows(before: frozenset[int], listed: frozenset[int], pub_key: str) -> dict[int, tuple]:
    if PUBLICATIONS[pub_key][0] is not None:
        return expected_rows(before, listed, pub_key)
    rows = {month: _old(month) for month in before}
    for month in listed - before:
        rows[month] = MANUAL
    return rows


def _setup(before: frozenset[int]) -> None:
    db = SessionLocal()
    try:
        for model in (MonthlyPublication, MonthlyValue, MonthlyElementSource, MonthlyElement, MonthlyTable):
            db.query(model).filter(model.code == CODE).delete()
        db.query(MonthlyIssuer).filter(MonthlyIssuer.code == CODE).delete()
        if db.get(Stock, CODE) is None:
            db.add(Stock(code=CODE, name="t"))
            db.add(Statement(
                disclosure_no=f"fy-{CODE}", code=CODE,
                disclosed_date=date(2026, 5, 8), fiscal_year_end=date(2026, 3, 31),
            ))
        db.add(MonthlyTable(code=CODE, year=YEAR))
        db.flush()
        db.add(MonthlyElement(code=CODE, year=YEAR, element=ELEMENT, sort_order=1, unit="number"))
        db.flush()
        for month in before:
            db.add(MonthlyValue(code=CODE, year=YEAR, element=ELEMENT, month=month, value=1.0))
            basis, on, clock, reason, ref, confidence = _old(month)
            db.add(MonthlyPublication(
                code=CODE, year=YEAR, month=month,
                published_on=date.fromisoformat(on), published_time=clock, basis=basis,
                unknown_reason=reason, source_ref=ref, confidence=confidence,
                recorded_at=datetime(2026, 7, 1),
            ))
        db.commit()
    finally:
        db.close()


def _stored() -> dict[int, tuple]:
    db = SessionLocal()
    try:
        out = {}
        for row in db.query(MonthlyPublication).filter_by(code=CODE):
            assert row.year == YEAR
            on = row.published_on.isoformat() if row.published_on else None
            out[row.month] = (
                row.basis, on, row.published_time, row.unknown_reason, row.source_ref, row.confidence,
            )
        return out
    finally:
        db.close()


def _with_pub(body: dict, pub_key: str) -> dict:
    raw = PUBLICATIONS[pub_key][0]
    if raw is not None:
        body["publication"] = raw
    return body


def _ingest(c: TestClient, listed: frozenset[int], pub_key: str):
    return c.post(f"/api/v1/tables/{CODE}/ingest", json=_with_pub({
        "months": list(MONTHS),
        "rows": [{"element": ELEMENT, "unit": "number",
                  "values": {str(month): float(month * 10) for month in sorted(listed)}}],
        "as_of": AS_OF,
    }, pub_key))


def _batch(c: TestClient, listed: frozenset[int], pub_key: str, *, newest_first: bool = False):
    return c.put(f"/api/v1/tables/{CODE}/{YEAR}/values/batch", json=_with_pub({
        "element": ELEMENT,
        "values": [{"month": month, "value": float(month * 10)} for month in sorted(listed, reverse=newest_first)],
        "change": {"reason": "misread"},
    }, pub_key))


def _batch_newest_first(c: TestClient, listed: frozenset[int], pub_key: str):
    return _batch(c, listed, pub_key, newest_first=True)


@pytest.fixture
def warm_db():
    with engine.connect(), TestClient(app) as c:
        yield c


def _sweep(c: TestClient, send, expect, pub_key: str) -> tuple[int, list[str]]:
    cases = 0
    wrong: list[str] = []
    for before in _subsets(MONTHS):
        for listed in _subsets(MONTHS):
            if not listed:
                continue
            cases += 1
            _setup(before)
            r = send(c, listed, pub_key)
            assert r.status_code == 200, r.text
            want = expect(before, listed, pub_key)
            got = _stored()
            if got != want:
                wrong.append(f"before={sorted(before)} listed={sorted(listed)} got={got} want={want}")
    return cases, wrong


@pytest.mark.parametrize("pub_key", list(PUBLICATIONS))
def test_ingest_dates_only_the_newest_month_the_document_lists(warm_db, pub_key):
    cases, wrong = _sweep(warm_db, _ingest, expected_rows, pub_key)
    assert cases == 2 ** len(MONTHS) * (2 ** len(MONTHS) - 1)
    assert not wrong, f"{len(wrong)} of {cases}\n" + "\n".join(wrong[:5])


@pytest.mark.parametrize("pub_key", ["tdnet_exact", "omitted"])
@pytest.mark.parametrize("send", [_batch, _batch_newest_first], ids=["oldest_first", "newest_first"])
def test_values_batch_dates_only_the_newest_month_the_request_lists(warm_db, pub_key, send):
    cases, wrong = _sweep(warm_db, send, expected_put_rows, pub_key)
    assert cases == 2 ** len(MONTHS) * (2 ** len(MONTHS) - 1)
    assert not wrong, f"{len(wrong)} of {cases}\n" + "\n".join(wrong[:5])


class _Bridge:
    def __init__(self, c: TestClient) -> None:
        self.c = c

    def post_json(self, url: str, body: Any) -> tuple[int, Any]:
        r = self.c.post(url, json=body)
        return r.status_code, r.json()

    def get_json(self, url: str) -> tuple[int, Any]:
        r = self.c.get(url)
        return r.status_code, r.json()


def _fill_through_july_without_march() -> None:
    _setup(frozenset({4, 5, 6}))
    db = SessionLocal()
    try:
        db.add(MonthlyValue(code=CODE, year=YEAR, element=ELEMENT, month=7, value=1.0))
        db.add(MonthlyPublication(
            code=CODE, year=YEAR, month=7, published_on=date(2026, 8, 3), basis="first_seen",
            source_ref="july.html", confidence="estimated", recorded_at=datetime(2026, 8, 3),
        ))
        db.commit()
    finally:
        db.close()


def _august_sidecar(path: Path, as_of: date) -> Sidecar:
    return Sidecar(
        code=CODE[:4], path=path, filename_date=date(2026, 8, 5), as_of=as_of,
        months=(3, 4, 5, 6, 7),
        rows=({"element": ELEMENT, "unit": "number", "values": {"3": 30.0, "7": 70.0}},),
        sha256="x", columns=("2026-03", "2026-04", "2026-05", "2026-06", "2026-07"),
    )


def _march_and_july() -> tuple[tuple, tuple]:
    rows = _stored()
    return rows[3], rows[7]


def test_tdnet_pdf_sidecar_does_not_date_an_older_month_it_also_lists(tmp_path: Path):
    _fill_through_july_without_march()
    s = _august_sidecar(tmp_path / "20260805_monthly.pdf-ingest.json", date(2026, 8, 5))
    result = post_ingest(_Bridge(TestClient(app)), "", s, source="tdnet")
    assert isinstance(result, PostOk), result
    march, july = _march_and_july()
    assert march == ("unknown", None, None, "carried_history", s.path.name, "unknown")
    assert july == ("first_seen", "2026-08-03", None, None, "july.html", "estimated")


def test_ir_html_does_not_date_an_older_month_it_also_lists(tmp_path: Path):
    _fill_through_july_without_march()
    html = tmp_path / "20260805_monthly.html"
    html.write_text("<p>更新日 2026年8月5日</p>", encoding="utf-8")
    s = _august_sidecar(tmp_path / "20260805_monthly.html.ingest.json", date(2026, 7, 31))
    result = post_ingest(_Bridge(TestClient(app)), "", s, source="ir_html")
    assert isinstance(result, PostOk), result
    march, july = _march_and_july()
    assert march == ("unknown", None, None, "carried_history", s.path.name, "unknown")
    assert july == ("first_seen", "2026-08-03", None, None, "july.html", "estimated")


OCT_PDF = "20261112_6556_会社_2026年10月度売上高.pdf"
NOV_PDF = "20261210_6556_会社_2026年11月度売上高.pdf"
NOV_SIDE = "20261210_6556_会社_2026年11月度売上高.pdf-ingest.json"
OCT_ID = "140120261112575503"
NOV_ID = "140120261210575599"
OCT_LATER_PDF = "20261120_6556_会社_2026年10月度訂正.pdf"
OCT_LATER_ID = "140120261120575504"


def _place_pdf(
    folder: Path, name: str, pubdate: str | None = None, pdf_id: str | None = None,
) -> Path:
    path = folder / name
    path.write_bytes(b"%PDF-1.4")
    if pubdate is None and pdf_id is None:
        return path
    payload: dict[str, str] = {}
    if pubdate is not None:
        payload["pubdate"] = pubdate
    if pdf_id is not None:
        payload["pdf_id"] = pdf_id
    path.with_name(path.name + ".meta.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8",
    )
    return path


def _november_sidecar(path: Path) -> Sidecar:
    return Sidecar(
        code=CODE[:4], path=path, filename_date=date(2026, 12, 10), as_of=date(2026, 12, 10),
        months=(10, 11),
        rows=({"element": ELEMENT, "unit": "number", "values": {"10": 100.0, "11": 110.0}},),
        sha256="nov", columns=("2026-10", "2026-11"),
    )


def _post_tdnet(s: Sidecar) -> None:
    result = post_ingest(_Bridge(TestClient(app)), "", s, source="tdnet")
    assert isinstance(result, PostOk), result


def test_late_back_issue_pdf_dates_its_own_month_and_the_new_month(tmp_path: Path):
    _setup(frozenset({9}))
    _place_pdf(tmp_path, OCT_PDF, "2026-11-12 12:00:00", OCT_ID)
    _place_pdf(tmp_path, OCT_LATER_PDF, "2026-11-20 09:00:00", OCT_LATER_ID)
    _place_pdf(tmp_path, NOV_PDF, "2026-12-10 18:00:00", NOV_ID)
    side = tmp_path / NOV_SIDE
    _post_tdnet(_november_sidecar(side))
    rows = _stored()
    assert rows[9] == _old(9)
    assert rows[10] == ("tdnet", "2026-11-12", "12:00:00", None, OCT_ID, "exact")
    assert rows[11] == ("tdnet", "2026-12-10", "18:00:00", None, side.name, "exact")


def test_back_issue_without_meta_stays_carried_history(tmp_path: Path):
    _setup(frozenset())
    _place_pdf(tmp_path, OCT_PDF)
    _place_pdf(tmp_path, NOV_PDF, "2026-12-10 18:00:00", NOV_ID)
    side = tmp_path / NOV_SIDE
    _post_tdnet(_november_sidecar(side))
    rows = _stored()
    assert rows[10] == ("unknown", None, None, "carried_history", side.name, "unknown")
    assert rows[11] == ("tdnet", "2026-12-10", "18:00:00", None, side.name, "exact")


def test_titleless_pdf_is_not_an_exact_date_for_the_older_month(tmp_path: Path):
    _setup(frozenset())
    _place_pdf(tmp_path, "20261112_6556_会社_売上速報.pdf", "2026-11-12 12:00:00", OCT_ID)
    _place_pdf(tmp_path, NOV_PDF, "2026-12-10 18:00:00", NOV_ID)
    side = tmp_path / NOV_SIDE
    _post_tdnet(_november_sidecar(side))
    rows = _stored()
    assert rows[10] == ("unknown", None, None, "carried_history", side.name, "unknown")
    assert rows[11][0:3] == ("tdnet", "2026-12-10", "18:00:00")


def test_the_document_being_ingested_does_not_date_an_older_month_from_its_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    _setup(frozenset())
    current = "20261210_6556_会社_月次売上.pdf"
    _place_pdf(tmp_path, current, "2026-12-10 18:00:00", NOV_ID)
    monkeypatch.setattr(publication_claim, "pdf_page_text", lambda _path: "10月度の概況")
    side = tmp_path / (current[: -len(".pdf")] + ".pdf-ingest.json")
    _post_tdnet(_november_sidecar(side))
    rows = _stored()
    assert rows[10] == ("unknown", None, None, "carried_history", side.name, "unknown")
    assert rows[11] == ("tdnet", "2026-12-10", "18:00:00", None, side.name, "exact")


def test_gap_month_uses_its_own_pdf_not_the_later_document(tmp_path: Path):
    _fill_through_july_without_march()
    _place_pdf(tmp_path, "20260408_6556_会社_2026年3月度売上高.pdf", "2026-04-08 15:00:00", "march-doc")
    s = _august_sidecar(tmp_path / "20260805_monthly.pdf-ingest.json", date(2026, 8, 5))
    _post_tdnet(s)
    march, july = _march_and_july()
    assert march == ("tdnet", "2026-04-08", "15:00:00", None, "march-doc", "exact")
    assert july == ("first_seen", "2026-08-03", None, None, "july.html", "estimated")


def test_existing_exact_is_not_replaced_by_an_earlier_back_issue_pdf(tmp_path: Path):
    _setup(frozenset())
    db = SessionLocal()
    try:
        db.add(MonthlyValue(code=CODE, year=YEAR, element=ELEMENT, month=10, value=1.0))
        db.add(MonthlyPublication(
            code=CODE, year=YEAR, month=10, published_on=date(2026, 11, 20), basis="tdnet",
            source_ref="kept.pdf", confidence="exact", recorded_at=datetime(2026, 11, 20),
        ))
        db.commit()
    finally:
        db.close()
    _place_pdf(tmp_path, OCT_PDF, "2026-11-12 12:00:00", OCT_ID)
    _place_pdf(tmp_path, NOV_PDF, "2026-12-10 18:00:00", NOV_ID)
    side = tmp_path / NOV_SIDE
    _post_tdnet(_november_sidecar(side))
    rows = _stored()
    assert rows[10] == ("tdnet", "2026-11-20", None, None, "kept.pdf", "exact")
    assert rows[11] == ("tdnet", "2026-12-10", "18:00:00", None, side.name, "exact")


def test_sibling_exact_claims_skip_the_open_pdf_and_estimated(tmp_path: Path):
    opened = _place_pdf(tmp_path, "20261210_6556_会社_2026年10月度売上高.pdf", "2026-12-10 18:00:00", NOV_ID)
    _place_pdf(tmp_path, "20261112_6556_会社_売上速報.pdf", "2026-11-12 12:00:00", "guess")
    _place_pdf(tmp_path, OCT_PDF)
    assert sibling_exact_claims(tmp_path, skip=opened) == {}
    opened_claim = sibling_exact_claims(tmp_path)
    assert opened_claim[2026, 10].on == date(2026, 12, 10)
    assert opened_claim[2026, 10].ref == NOV_ID


def test_doc_put_does_not_date_an_older_month_it_also_lists():
    _fill_through_july_without_march()
    c = TestClient(app)
    doc = c.get(f"/api/v1/tables/{CODE}/{YEAR}/doc").json()
    row = doc["elements"][0]
    row["values"]["3"] = 30.0
    r = c.put(f"/api/v1/tables/{CODE}/{YEAR}/doc", json={
        "version": doc["version"],
        "elements": [{"element": row["element"], "values": row["values"]}],
        "publication": {"basis": "tdnet", "on": "2026-08-05", "ref": "aug.pdf"},
    })
    assert r.status_code == 200, r.text
    march, july = _march_and_july()
    assert march == ("unknown", None, None, "carried_history", "aug.pdf", "unknown")
    assert july == ("first_seen", "2026-08-03", None, None, "july.html", "estimated")
