from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

import httpx
import pytest
from sqlalchemy import delete

from app import corpus, irbank_api
from app.api.stock_filings import filing_rows
from app.corpus import JST, Source, timely, timely_pdf
from app.db import SessionLocal
from app.models import (
    BriefingDocument, Statement, Stock, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling,
)
from app.xbrl import disclosures
from jobs.corpus import timely as timely_job
from jobs.corpus import timely_pdf as job
from tests.xbrl.test_tdnet_pdf import make_pdf
from tools.corpus import timely_pdf_irbank as tool

CODE = "98280"
SINCE = date(2024, 12, 22)
NOW = datetime.now(JST).replace(tzinfo=None, second=0, microsecond=0)
MODELS = (XbrlDocument, XbrlFiling, TdnetDisclosure, Statement, TdnetPdfDocument, BriefingDocument)


@pytest.fixture(autouse=True)
def _tables():
    with SessionLocal() as db:
        for model in MODELS:
            db.execute(delete(model))
        for code, category in ((CODE, "011"), ("98285", "011"), ("13060", "014")):
            db.merge(Stock(code=code, name=code, product_category=category))
        db.commit()
    yield
    with SessionLocal() as db:
        for model in MODELS:
            db.execute(delete(model))
        db.execute(delete(Stock).where(Stock.code.in_((CODE, "98285", "13060"))))
        db.commit()


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    return tmp_path / "timely"


def _listed(no: str, title: str | None = "自己株式の取得状況に関するお知らせ", *, at: datetime = datetime(2026, 2, 13, 15),
            code: str = CODE, on_tdnet: bool = False) -> None:
    with SessionLocal() as db:
        disclosures.store(db, [disclosures.disclosure(no, code, at, title, "tdnet_list",
                                                      pdf_name=f"1401{no}" if on_tdnet else None)])
        db.commit()


def _unsaved(dest: Path, since: date = SINCE) -> list[str]:
    with SessionLocal() as db:
        return [n.no for n in timely_pdf.unsaved(db, dest, since)]


def _put(dest: Path, no: str, code4: str = "9828") -> None:
    timely.save(dest / code4 / f"{no}.pdf", make_pdf())


def test_unsaved_is_every_kind_of_japanese_disclosure_of_ordinary_shares_newest_first(dest) -> None:
    _listed("20260213000001", "自己株式の取得状況に関するお知らせ", at=datetime(2026, 2, 13, 15))
    _listed("20260301000002", "定款 2026/03/01", at=datetime(2026, 3, 1, 9))
    _listed("20260301000003", "資金の借入に関するお知らせ", at=datetime(2026, 3, 1, 15))
    _listed("20241221000004", at=datetime(2024, 12, 21, 23, 59))
    _listed("20260301000005", "Notice Concerning Dividends of Surplus")
    _listed("20260301000006", None)
    _listed("20260301000007", code="98285")
    _listed("20260301000008", "分配金のお知らせ", code="13060")
    _listed("20260301000009", code="99990")
    assert _unsaved(dest) == ["20260301000003", "20260301000002", "20260213000001"]


def test_unsaved_skips_what_stock_db_the_briefings_or_data_timely_already_hold(dest) -> None:
    nos = [f"2026021300000{i}" for i in range(1, 8)]
    for no in nos:
        _listed(no)
    zipped, html, missing_html, tdnet_deck, irbank_deck, on_disk, nowhere = nos
    with SessionLocal() as db:
        f = XbrlFiling(code=CODE, source="tdnet", doc_id=f"0812{zipped}", doc_type="quarterly", title="短信",
                       submitted_at=datetime(2026, 2, 13, 15), raw_path="a.zip", parse_status="parsed", created_at=NOW)
        db.add(f)
        db.flush()
        db.add(XbrlDocument(filing_id=f.id, seq=0, part="qualitative", file_name="q.htm", html_gz=b"x", bytes=1,
                            sha256="0" * 64, created_at=NOW))
        db.add(TdnetPdfDocument(disclosure_no=html, code=CODE, status="ok", html_gz=b"x", created_at=NOW))
        db.add(TdnetPdfDocument(disclosure_no=missing_html, code=CODE, status="missing", created_at=NOW))
        for source, no, storage in (("tdnet", tdnet_deck, "local"), ("irbank", irbank_deck, "onedrive")):
            db.add(BriefingDocument(source=source, document_id=f"1401{no}", code=CODE, pubdate="2026-02-13 15:00:00",
                                    title="決算説明資料", rel_path=f"{no}.pdf", status="saved", storage=storage, saved_at=NOW))
        db.commit()
    _put(dest, on_disk)
    assert _unsaved(dest) == [nowhere, missing_html]


def test_saving_every_pdf_changes_neither_the_corpus_nor_the_news_list(tmp_path, dest) -> None:
    kept = {"20260213000001": "資金の借入に関するお知らせ", "20260213000002": "業績予想の修正に関するお知らせ"}
    others = {"20260213000003": "自己株式の取得状況に関するお知らせ", "20260213000004": "代表取締役の異動に関するお知らせ",
              "20260213000005": "2026年１月度 月次売上高のお知らせ"}
    for no, title in {**kept, **others}.items():
        _listed(no, title)

    def build(name: str) -> tuple[list, list]:
        engine = corpus.open_engine(tmp_path / name)
        with SessionLocal() as db:
            timely.ingest(engine, db, timely.notices(db), lambda n: make_pdf("body", n.no), dest, log=lambda s: None)
            news = filing_rows(db, CODE, None, NOW)
        docs = [(d.doc_id, d.doc_type, corpus.text_of(engine, corpus.document(d.doc_id, engine=engine)[0]))
                for d in corpus.latest_documents(engine, Source.TIMELY)]
        return sorted(docs), news

    before = build("before.db")
    with SessionLocal() as db:
        todo = timely_pdf.unsaved(db, dest, SINCE)
    assert {n.no for n in todo} == set(others)
    assert timely_pdf.save_all(todo, lambda n: make_pdf(), dest, {}, log=lambda s: None).saved == 3
    assert _unsaved(dest) == []
    assert build("after.db") == before
    assert [d[0] for d in before[0]] == sorted(kept)


def test_the_job_saves_recent_pdfs_from_tdnet_once(dest, monkeypatch, capsys) -> None:
    _listed("20260213000001", at=NOW - timedelta(days=1), on_tdnet=True)
    _listed("20260213000002", at=NOW - timedelta(days=2), on_tdnet=True)
    _listed("20260213000003", at=NOW - timedelta(days=1))
    _listed("20260213000004", at=NOW - timedelta(days=9), on_tdnet=True)
    urls: list[str] = []

    def get(url: str, **kw) -> bytes:
        urls.append(url.rsplit("/", 1)[-1])
        if "000002" in url:
            raise HTTPError(url, 404, "Not Found", None, None)
        return make_pdf()

    monkeypatch.setattr(timely_job, "http_get", get)
    monkeypatch.setattr(job, "SLEEP_SEC", 0)
    assert job.main(["7", "--dest", str(dest), "--dry-run"]) == 0
    assert "timely_pdf dry-run listed=2" in capsys.readouterr().out and not urls
    assert job.main(["7", "--dest", str(dest)]) == 0
    assert "timely_pdf stopped=done listed=2 saved=1 missing=1 failed=0 left=0" in capsys.readouterr().out
    assert urls == ["140120260213000001.pdf", "140120260213000002.pdf"]
    assert [p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()] == ["9828/20260213000001.pdf"]
    urls.clear()
    assert job.main(["7", "--dest", str(dest)]) == 0
    assert urls == ["140120260213000002.pdf"]


@pytest.fixture
def irbank(monkeypatch, dest, capsys):
    monkeypatch.setattr(tool.config, "IRBANK_API_KEY", "k")
    monkeypatch.setattr(irbank_api.time, "sleep", lambda s: None)

    def run(reply, *args: str) -> tuple[int, list[str], str]:
        asked: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            no = request.url.path.split("/")[-2]
            if not asked or asked[-1] != no:
                asked.append(no)
            return reply(no)

        monkeypatch.setattr(irbank_api, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
        rc = tool.main(["--since", "2024-12-22", "--sleep", "0", "--dest", str(dest), *args])
        return rc, asked, capsys.readouterr().out.splitlines()[-1]

    return run


def _pdf(no: str) -> httpx.Response:
    return httpx.Response(200, content=make_pdf())


def test_the_irbank_tool_takes_only_what_tdnet_cannot_give(irbank) -> None:
    _listed("20260213000001", at=NOW - timedelta(days=10), on_tdnet=True)
    _listed("20260213000002", at=NOW - timedelta(days=10))
    _listed("20260213000003", at=NOW - timedelta(days=40), on_tdnet=True)
    _listed("20260213000004", at=NOW - timedelta(days=1))
    rc, asked, last = irbank(_pdf)
    assert (rc, asked) == (0, ["20260213000002", "20260213000003"])
    assert last == "timely_pdf_irbank stopped=done listed=2 saved=2 missing=0 failed=0 left=0"


def test_the_irbank_tool_stops_at_the_daily_limit_and_goes_on_from_the_next_newest(irbank, dest) -> None:
    nos = [f"2026021300000{i}" for i in range(5, 0, -1)]
    for i, no in enumerate(nos):
        _listed(no, at=datetime(2026, 2, 13, 15) - timedelta(days=i))

    def third_is_over(no: str) -> httpx.Response:
        return httpx.Response(429, headers={irbank_api.DAILY_REMAINING: "0"}) if no == nos[2] else _pdf(no)

    rc, asked, last = irbank(third_is_over)
    assert (rc, asked) == (0, nos[:3])
    assert last == "timely_pdf_irbank stopped=daily_limit listed=5 saved=2 missing=0 failed=0 left=3"
    rc, asked, last = irbank(_pdf, "--limit", "1")
    assert (rc, asked) == (0, nos[2:3])
    assert last == "timely_pdf_irbank stopped=limit listed=3 saved=1 missing=0 failed=0 left=2"
    assert irbank(_pdf)[1] == nos[3:]
    assert irbank(_pdf)[1:] == ([], "timely_pdf_irbank stopped=done listed=0 saved=0 missing=0 failed=0 left=0")
    assert len(list(dest.rglob("*.pdf"))) == 5


def test_the_irbank_tool_asks_once_for_a_pdf_it_cannot_get(irbank, dest) -> None:
    gone, broken, good = "20260213000003", "20260213000002", "20260213000001"
    for i, no in enumerate((gone, broken, good)):
        _listed(no, at=datetime(2026, 2, 13, 15) - timedelta(days=i))
    replies = {gone: httpx.Response(404), broken: httpx.Response(200, content=b"<html>"), good: httpx.Response(200, content=make_pdf())}
    rc, asked, last = irbank(replies.__getitem__)
    assert (rc, asked) == (0, [gone, broken, good])
    assert last == "timely_pdf_irbank stopped=done listed=3 saved=1 missing=1 failed=1 left=0"
    misses = json.loads((dest / tool.MISSES).read_text())
    assert misses[gone] == "404" and "not a pdf" in misses[broken]
    assert irbank(_pdf)[1] == []
    assert irbank(_pdf, "--retry-misses")[1] == [gone, broken]
    assert json.loads((dest / tool.MISSES).read_text()) == {}


@pytest.mark.parametrize("status", [401, 503])
def test_the_irbank_tool_stops_and_forgets_when_every_request_fails(irbank, dest, status) -> None:
    nos = [f"2026021300000{i}" for i in range(9, 0, -1)]
    for i, no in enumerate(nos):
        _listed(no, at=datetime(2026, 2, 13, 15) - timedelta(days=i))
    rc, asked, last = irbank(lambda no: _pdf(no) if no == nos[0] else httpx.Response(status))
    assert (rc, asked) == (1, nos[:6])
    assert "stopped=failed_in_a_row" in last and "saved=1" in last
    assert irbank(_pdf)[1] == nos[1:]


def test_the_irbank_tool_asks_nothing_without_a_key_or_on_a_dry_run(irbank, monkeypatch) -> None:
    _listed("20260213000001")
    assert irbank(_pdf, "--dry-run") == (0, [], "timely_pdf_irbank dry-run listed=1 misses=0")
    monkeypatch.setattr(tool.config, "IRBANK_API_KEY", "")
    assert irbank(_pdf)[:2] == (2, [])
