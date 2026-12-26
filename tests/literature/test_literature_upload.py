from __future__ import annotations

import io

import pypdfium2 as pdfium
import pytest

from app import cf_access
from app.api import literature_upload
from app.literature import db, pdf_file, store
from app.literature.db import IdKind, State, TextSource
from app.literature.markdown import Section
from app.literature.pdf_file import names_the_paper
from app.literature.store import Record

from tests.market.test_briefing_index import _build_pdf

TITLE = "Momentum and Reversal in Stock Returns"
PDF = _build_pdf([{"lines": [TITLE, "Hanako Yamada"]}, {"lines": ["Two"]}])
OWNER = {"Cf-Access-Jwt-Assertion": "good", "Host": "kabukpi.com", "Origin": "https://kabukpi.com", "Sec-Fetch-Site": "same-origin",
         "X-Literature-Upload": "1", "X-Real-IP": "203.0.113.5", "Content-Type": "application/pdf"}


@pytest.fixture(autouse=True)
def _login(monkeypatch):
    monkeypatch.setattr(cf_access, "verify", lambda token: token == "good")


def _paper(engine, relevance: float | None = 0.3, number: str = "2612.00001", title: str = TITLE) -> int:
    work_id = store.put_record(engine, Record({IdKind.ARXIV: number}, title, ("Hanako Yamada",), "We rank stocks.", "2026-12-01", "arxiv")).work_id
    if relevance is not None:
        store.save_judgement(engine, work_id, relevance, {}, question_set="q", model="m")
    return work_id


def _put(c, work_id: int, body=PDF, headers=OWNER, query: str = ""):
    return c.put(f"/api/literature/{work_id}/upload{query}", content=body, headers=headers)


def _refused(c, work_id: int, status: int, code: str, **sent) -> None:
    r = _put(c, work_id, **sent)
    assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text


def _state(engine, work_id: int) -> tuple[State, bool]:
    detail = store.work(engine, work_id)
    return detail.work.state, detail.has_original_pdf


def _leftovers(engine) -> list[str]:
    return [p.name for p in db.db_path().parent.rglob("*.part")]


def test_the_owner_attaches_a_pdf_and_it_waits_for_conversion(c, engine) -> None:
    unsure, no_text = _paper(engine), _paper(engine, 0.9, "2612.00002", TITLE + " Again")
    store.mark_no_text(engine, no_text, "404")
    for work_id in (unsure, no_text):
        r = _put(c, work_id)
        assert (r.status_code, r.json()) == (200, {"work_id": work_id, "state": "has_pdf"})
        assert _state(engine, work_id) == (State.HAS_PDF, True)
        assert c.get(f"/api/literature/{work_id}/pdf").content == PDF
    assert _leftovers(engine) == []


def test_the_same_pdf_twice_gives_the_same_result_and_keeps_the_converted_text(c, engine) -> None:
    work_id = _paper(engine)
    assert _put(c, work_id).json() == _put(c, work_id).json()
    store.save_text(engine, work_id, [Section("1", "body", "x")], TextSource.PDF_AI)
    assert _put(c, work_id).json()["state"] == "ready" and _state(engine, work_id) == (State.READY, True)
    other = _build_pdf([{"lines": [TITLE, "Second edition"]}])
    assert _put(c, work_id, other).json()["state"] == "has_pdf"
    assert c.get(f"/api/literature/{work_id}/pdf").content == other


@pytest.mark.parametrize("token", [None, "", "forged"])
@pytest.mark.parametrize("proxied", [True, False])
def test_nobody_gets_in_without_the_login_even_from_the_machine_itself(c, engine, token, proxied) -> None:
    work_id = _paper(engine)
    headers = {k: v for k, v in OWNER.items() if k != "Cf-Access-Jwt-Assertion" and (proxied or k != "X-Real-IP")}
    _refused(c, work_id, 403, "LOGIN_REQUIRED", headers=headers | ({} if token is None else {"Cf-Access-Jwt-Assertion": token}))
    assert _state(engine, work_id) == (State.BORDERLINE, False)


@pytest.mark.parametrize(("name", "value"), [
    ("Origin", "https://evil.example"), ("Origin", "https://kabukpi.com.evil.example"), ("Origin", "null"), ("Origin", None),
    ("Sec-Fetch-Site", "cross-site"), ("Sec-Fetch-Site", "same-site"), ("Sec-Fetch-Site", None), ("X-Literature-Upload", None),
])
def test_another_site_cannot_send_with_the_owners_login(c, engine, name, value) -> None:
    work_id = _paper(engine)
    headers = {k: v for k, v in OWNER.items() if k != name} | ({} if value is None else {name: value})
    _refused(c, work_id, 403, "CROSS_SITE", headers=headers)
    assert _state(engine, work_id) == (State.BORDERLINE, False)


def _locked() -> bytes:
    secret = b"<" + b"5a" * 32 + b">"
    lock = b"/ID [<00> <00>] /Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O " + secret + b" /U " + secret + b" >> /Root"
    assert PDF.count(b"/Root") == 1
    return PDF.replace(b"/Root", lock)


def _pages(count: int) -> bytes:
    document, out = pdfium.PdfDocument.new(), io.BytesIO()
    for _ in range(count):
        document.new_page(100, 100)
    document.save(out)
    return out.getvalue()


@pytest.mark.parametrize(("body", "code"), [
    (b"", "NOT_PDF"), (b"<html>sign in</html>", "NOT_PDF"), (b"%PDF-1.7 broken", "BROKEN_PDF"), (PDF[:200], "BROKEN_PDF"),
    (_pages(pdf_file.MAX_PAGES + 1), "TOO_MANY_PAGES"),
    (_locked(), "LOCKED_PDF"),
], ids=["empty", "login page", "broken", "cut short", "too long", "password"])
def test_files_we_cannot_read_are_refused(c, engine, body, code) -> None:
    work_id = _paper(engine)
    _refused(c, work_id, 422, code, body=body)
    assert _state(engine, work_id) == (State.BORDERLINE, False) and _leftovers(engine) == []


def test_a_pdf_with_exactly_the_most_pages_is_taken(c, engine) -> None:
    assert _put(c, _paper(engine), _pages(pdf_file.MAX_PAGES), query="?other_title=true").status_code == 200


def test_receiving_stops_at_the_limit_even_when_the_size_is_not_declared(c, engine, monkeypatch) -> None:
    monkeypatch.setattr(literature_upload, "MAX_BYTES", 1000)
    work_id = _paper(engine)
    sent = []

    def endless():
        for n in range(10_000):
            sent.append(n)
            yield b"%PDF-" + b"0" * 495

    _refused(c, work_id, 413, "TOO_LARGE", body=b"%PDF-" + b"0" * 1000)
    _refused(c, work_id, 413, "TOO_LARGE", body=endless())
    assert _state(engine, work_id) == (State.BORDERLINE, False) and _leftovers(engine) == []


def test_a_pdf_of_another_paper_is_saved_only_after_the_owner_says_so(c, engine) -> None:
    work_id = _paper(engine)
    other, blank = _build_pdf([{"lines": ["Volatility of crude oil futures"]}]), _pages(1)
    for body in (other, blank):
        _refused(c, work_id, 409, "TITLE_MISMATCH", body=body)
        assert _state(engine, work_id) == (State.BORDERLINE, False)
    assert _put(c, work_id, other, query="?other_title=true").status_code == 200
    assert _state(engine, work_id) == (State.HAS_PDF, True)


@pytest.mark.parametrize(("title", "page", "same"), [
    ("Empirical Asset Pricing via Machine Learning", "NBER WORKING PAPER SERIES\nEMPIRICAL ASSET PRIC-\nING VIA MACHINE LEARNING", True),
    ("Deﬁning Efﬁcient Portfolios", "Defining efficient portfolios", True),
    ("Empirical Asset Pricing via Machine Learning", "Deep learning for crude oil pricing", False),
    ("深層学習を用いた株価予測", "人工知能学会研究会資料\n深層学習を用いた\n株価予測", True),
    ("深層学習を用いた株価予測", "人工知能学会研究会資料\n企業の設備投資と金融政策", False),
    ("Forecasting Stock Returns with Large Language Models",
     "Agents that Trade\nLarge models of language read news, and forecasting the returns of a stock with them pays.", False),
    ("Q", "Q\nHanako Yamada", True),
])
def test_the_first_page_names_the_paper(title, page, same) -> None:
    assert names_the_paper(title, page) is same


@pytest.mark.parametrize("relevance", [None, 0.05])
def test_papers_left_out_or_waiting_for_the_judge_take_no_pdf(c, engine, relevance) -> None:
    _refused(c, _paper(engine, relevance), 409, "STATE_MISMATCH")


def test_unknown_papers_and_crafted_ids_take_no_pdf(c, engine) -> None:
    _paper(engine)
    _refused(c, 999, 404, "NOT_FOUND")
    for path in ("0/upload", "x/upload", "1e3/upload", "..%2f1/upload", "1/upload/x", "1/pdf"):
        assert c.put(f"/api/literature/{path}", content=PDF, headers=OWNER).status_code in (404, 405, 422)


def test_the_database_is_not_made_by_an_upload(c, world) -> None:
    _refused(c, 1, 404, "NOT_FOUND")
    assert not db.db_path().exists()
