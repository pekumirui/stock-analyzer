from __future__ import annotations

import gzip
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app import corpus, irbank_api
from app.corpus import JST, Document, Source, documents, timely
from app.db import SessionLocal
from app.models import BriefingDocument, Statement, Stock, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling
from app.xbrl import disclosures
from jobs.corpus import timely as timely_job
from tests.xbrl.test_tdnet_pdf import make_pdf
from tools.corpus import timely_irbank
from tools.corpus.timely_irbank import Issuer

FORECAST_HTML = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "html" / "20211215452790.html.gz"
REVISION_HTML = ("<p>通期業績予想の修正に関するお知らせ</p><table><tr><td>売上高</td><td>4,000</td></tr></table>"
                 "<p>修正の理由</p><p>先行投資を継続しつつ、コストを抑えた。</p>")


@pytest.fixture(autouse=True)
def _empty_tables():
    with SessionLocal() as db:
        for model in (XbrlDocument, XbrlFiling, TdnetDisclosure, Statement, Stock, TdnetPdfDocument, BriefingDocument):
            db.execute(delete(model))
        db.commit()


@pytest.fixture
def engine(tmp_path: Path):
    return corpus.open_engine(tmp_path / "corpus.db")


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    return tmp_path / "timely"


def _listed(no: str, at: str, title: str | None, code: str = "98280", origin: str = "tdnet_list",
            pdf_name: str | None = None) -> None:
    with SessionLocal() as db:
        disclosures.store(db, [disclosures.disclosure(no, code, datetime.fromisoformat(at), title, origin,
                                                      pdf_name=pdf_name)])
        db.commit()


def _statement(no: str, kind: str, code: str = "98280") -> None:
    with SessionLocal() as db:
        db.add(Statement(disclosure_no=no, code=code, disclosed_date=date(int(no[:4]), int(no[4:6]), int(no[6:8])),
                         type_of_document=kind))
        db.commit()


def _html(no: str, code: str = "98280") -> None:
    with SessionLocal() as db:
        db.add(TdnetPdfDocument(disclosure_no=no, code=code, title="PDF の題名", status="ok",
                                html_gz=FORECAST_HTML.read_bytes(), created_at=datetime(2026, 12, 1)))
        db.commit()


def _zip(no: str, parts: tuple[str, ...] = ("summary",), code: str = "98280") -> None:
    with SessionLocal() as db:
        f = XbrlFiling(code=code, source="tdnet", doc_id=f"0812{no}", doc_type="forecast_revision", title="ZIP の題名",
                       submitted_at=datetime(2026, 12, 11, 15, 31), raw_path=f"0812{no}.zip", parse_status="parsed",
                       created_at=datetime(2026, 12, 11))
        db.add(f)
        db.flush()
        for seq, part in enumerate(parts):
            db.add(XbrlDocument(filing_id=f.id, seq=seq, part=part, file_name=f"{part}.htm",
                                html_gz=gzip.compress(REVISION_HTML.encode()), bytes=len(REVISION_HTML),
                                sha256="0" * 64, created_at=datetime(2026, 12, 11)))
        db.commit()


def _offline(notice: timely.Notice) -> bytes:
    raise AssertionError(f"must not fetch {notice.no}")


def _ingest(engine, dest: Path, fetch=_offline, **kw) -> timely.Counts:
    with SessionLocal() as db:
        return timely.ingest(engine, db, timely.notices(db, **kw), fetch, dest, log=lambda s: None)


def _bodies(engine) -> dict[str, tuple[str, str, str]]:
    out = {}
    for d in corpus.latest_documents(engine, Source.TIMELY):
        (entry,) = corpus.document(d.doc_id, engine=engine)
        out[d.doc_id] = (d.doc_type, entry.extractor, corpus.text_of(engine, entry))
    return out


def test_notices_are_the_table_rows_whose_title_or_jquants_kind_names_a_kind() -> None:
    _listed("20260213558113", "2026-02-13 19:00", "資金の借入に関するお知らせ", pdf_name="140120260213558113")
    _listed("20260213500001", "2026-02-13 15:00", "自己株式の取得状況に関するお知らせ")
    _listed("20211215452790", "2021-12-15 15:00", None, origin="statements")
    _statement("20211215452790", "DividendForecastRevision")
    _listed("20211215400004", "2021-12-15 16:00", "特別損失の計上及び業績予想の修正に関するお知らせ", origin="tdnet_pdf")
    _statement("20211215400004", "EarnForecastRevision")
    _listed("20260214500002", "2026-02-14 15:00", "資金の借入に関するお知らせ", code="72030")

    with SessionLocal() as db:
        got = timely.notices(db)
        assert [(n.no, n.found, n.published_at, n.pdf_name) for n in got] == [
            ("20211215452790", ("dividend_revision",), datetime(2021, 12, 15, 15, 0, tzinfo=JST), None),
            ("20211215400004", ("forecast_revision", "extraordinary"), datetime(2021, 12, 15, 16, 0, tzinfo=JST), None),
            ("20260213558113", ("borrowing",), datetime(2026, 2, 13, 19, 0, tzinfo=JST), "140120260213558113"),
            ("20260214500002", ("borrowing",), datetime(2026, 2, 14, 15, 0, tzinfo=JST), None),
        ]
        assert [n.no for n in timely.notices(db, code="98280", since=date(2026, 1, 1))] == ["20260213558113"]


def test_the_body_comes_from_the_zip_then_the_html_then_the_kept_pdf_then_a_fetch(engine, dest) -> None:
    for no in ("20261211595196", "20261211500002", "20261211500003", "20261211500004", "20261211500005"):
        _listed(no, "2026-12-11 15:30", "業績予想の修正に関するお知らせ")
    _zip("20261211595196")
    _html("20261211595196")
    _html("20261211500002")
    _zip("20261211500002", parts=("summary", "qualitative"))
    kept = dest / "9828" / "20261211500003.pdf"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(make_pdf("kept pdf", "1"))
    fetched: list[str] = []

    def fetch(notice: timely.Notice) -> bytes | None:
        fetched.append(notice.no)
        return make_pdf("fetched pdf", "2") if notice.no.endswith("4") else None

    counts = _ingest(engine, dest, fetch)
    assert (counts.line(), counts.missing) == ("listed=5 added=4 done=0 failed=0", 1)
    assert fetched == ["20261211500004", "20261211500005"]
    bodies = _bodies(engine)
    assert {no: (extractor, text.split("\n\n", 1)[0]) for no, (_, extractor, text) in bodies.items()} == {
        "20261211595196": (timely.ZIP_EXTRACTOR, "業績予想の修正に関するお知らせ"),
        "20261211500002": (timely.HTML_EXTRACTOR, "業績予想の修正に関するお知らせ"),
        "20261211500003": (timely.EXTRACTOR, "業績予想の修正に関するお知らせ"),
        "20261211500004": (timely.EXTRACTOR, "業績予想の修正に関するお知らせ"),
    }
    assert "修正の理由" in bodies["20261211595196"][2] and "売上高\t4,000" in bodies["20261211595196"][2]
    assert "今 回 予 想 ５５．００ １００．００" in bodies["20261211500002"][2]
    assert "kept pdf" in bodies["20261211500003"][2] and "fetched pdf" in bodies["20261211500004"][2]
    assert (dest / "9828" / "20261211500004.pdf").read_bytes().startswith(b"%PDF")


def test_a_timely_doc_is_found_by_its_14_digit_number_only_and_from_its_disclosure_time(engine, dest) -> None:
    _listed("20261211595483", "2026-12-11 16:30", "業績予想の修正に関するお知らせ")
    _zip("20261211595483")
    _ingest(engine, dest)

    def hits(as_of: str) -> list[tuple[str, str, str]]:
        found = corpus.search("先行投資", code="98280", as_of=datetime.fromisoformat(as_of).replace(tzinfo=JST),
                              engine=engine)
        return [(h.source.value, h.doc_id, h.doc_type) for h in found]

    assert hits("2026-12-11T16:29") == []
    assert hits("2026-12-11T16:30") == [("timely", "20261211595483", "forecast_revision")]
    (entry,) = corpus.document("20261211595483", engine=engine)
    assert entry.available_at == datetime(2026, 12, 11, 16, 30, tzinfo=JST)
    assert corpus.document("081220261211595483", engine=engine) == []
    assert corpus.latest_documents(engine, Source.TDNET) == []


def test_a_rebuilt_corpus_has_the_same_timely_docs_without_reading_tdnet_or_irbank(tmp_path: Path, dest: Path) -> None:
    _listed("20260212558113", "2026-02-13 19:00", "資金の借入に関するお知らせ", pdf_name="140120260212558113")
    _listed("20261211595196", "2026-12-11 15:30", "業績予想の修正に関するお知らせ")
    _zip("20261211595196")
    first = corpus.open_engine(tmp_path / "first.db")
    _ingest(first, dest, lambda n: make_pdf("Food Odyssey revenue", "88,668,771"))
    rebuilt = corpus.open_engine(tmp_path / "rebuilt.db")
    assert _ingest(rebuilt, dest).line() == "listed=2 added=2 done=0 failed=0"
    assert _bodies(rebuilt) == _bodies(first)
    assert set(_bodies(rebuilt)) == {"20260212558113", "20261211595196"}


def test_ingest_skips_done_disclosures_counts_failures_and_stops_on_stop(engine, dest) -> None:
    for no in ("20260213000001", "20260213000002", "20260213000003", "20260213000004"):
        _listed(no, "2026-02-13 19:00", "資金の借入に関するお知らせ")
    calls: list[str] = []

    def fetch(notice: timely.Notice) -> bytes:
        calls.append(notice.no)
        if notice.no.endswith("2"):
            raise ValueError("not a PDF")
        if notice.no.endswith("3"):
            raise timely.Stop("http=429")
        return make_pdf()

    with SessionLocal() as db:
        todo = timely.notices(db)
        first = timely.ingest(engine, db, todo[:2], fetch, dest, log=lambda s: None)
        assert first.line() == "listed=2 added=1 done=0 failed=1"
        calls.clear()
        with pytest.raises(timely.Stop):
            timely.ingest(engine, db, todo, fetch, dest, log=lambda s: None)
    assert calls == ["20260213000002", "20260213000003"]
    assert corpus.extracted(engine, Source.TIMELY, timely.EXTRACTOR) == {"20260213000001"}


def test_ingest_refuses_a_corpus_that_still_has_18_digit_timely_ids(engine, dest) -> None:
    corpus.add(engine, Document(Source.TIMELY, "140120260212558113", "98280", "borrowing",
                                datetime(2026, 2, 13, 19, tzinfo=JST), timely.EXTRACTOR, {timely.SECTION: "本文"}))
    _listed("20260212558113", "2026-02-13 19:00", "資金の借入に関するお知らせ")
    with pytest.raises(RuntimeError, match="14 桁の開示番号でない doc_id"):
        _ingest(engine, dest)


def test_backfill_documents_keeps_timely_rows(engine, dest) -> None:
    _listed("20260213000001", "2026-02-13 19:00", "資金の借入に関するお知らせ")
    _ingest(engine, dest, lambda n: make_pdf())
    with SessionLocal() as db:
        assert documents.backfill(db, engine) == {"edinet": 0, "tdnet": 0, "missing_edinet": 0, "missing_tdnet": 0}
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("SELECT source, doc_id, period_type, available_at FROM documents").fetchall()
    assert rows == [("timely", "20260213000001", None, "2026-02-13 19:00:00.000000")]


def test_the_job_fetches_from_tdnet_only_recent_disclosures_with_a_pdf_name(tmp_path, dest, monkeypatch, capsys) -> None:
    _listed("20261214000001", "2026-12-14 15:00", "資金の借入に関するお知らせ", pdf_name="140120261214000001")
    _listed("20261201000002", "2026-12-01 15:00", "資金の借入に関するお知らせ", pdf_name="140120261201000002")
    _listed("20261214000003", "2026-12-14 15:00", "資金の借入に関するお知らせ", origin="irbank")
    urls: list[str] = []

    def get(url: str, **kw) -> bytes:
        urls.append(url)
        return make_pdf()

    today = date(2026, 12, 15)
    monkeypatch.setattr(timely_job, "http_get", get)
    monkeypatch.setattr(timely_job, "date_window", lambda days: (today - timedelta(days=days - 1), today))
    monkeypatch.setattr(timely_job, "SLEEP_SEC", 0)
    db_path = tmp_path / "corpus.db"
    assert timely_job.main(["7", "--corpus", str(db_path), "--dest", str(dest)]) == 0
    assert urls == ["https://www.release.tdnet.info/inbs/140120261214000001.pdf"]
    assert "timely done listed=3 added=1 done=0 failed=0 missing=2" in capsys.readouterr().out
    assert timely_job.main(["7", "--corpus", str(db_path), "--dest", str(dest), "--dry-run"]) == 0
    assert "timely dry-run listed=3 done=1 none=1 tdnet=1" in capsys.readouterr().out


def test_a_deck_in_the_briefing_index_is_not_read_twice() -> None:
    _listed("20261111000001", "2026-11-11 15:00", "2027年3月期 決算補足資料")
    _listed("20261111000002", "2026-11-11 15:00", "2027年3月期 決算説明会 質疑応答")
    _listed("20261111000003", "2026-11-11 15:00", "業績予想の修正に関する補足資料")
    with SessionLocal() as db:
        for no in ("20261111000001", "20261111000003"):
            db.add(BriefingDocument(source="tdnet", document_id=f"1401{no}", code="98280", pubdate="2026-11-11 15:00:00",
                                    title="資料", rel_path=f"{no}.pdf", status="saved", saved_at=datetime(2026, 11, 11)))
        db.commit()
        assert [(n.no, n.found) for n in timely.notices(db)] == [
            ("20261111000002", ("briefing",)), ("20261111000003", ("forecast_revision", "briefing"))]


def test_the_job_reads_the_newest_first_up_to_the_limit_and_leaves_the_rest_for_the_next_run(
    tmp_path, dest, monkeypatch, capsys,
) -> None:
    held = {f"2026010{day}000001": f"2026-01-0{day} 15:00" for day in range(1, 6)}
    for no, at in held.items():
        _listed(no, at, "剰余金の配当に関するお知らせ")
        timely.save(dest / "9828" / f"{no}.pdf", make_pdf("kept", no))
    for day in range(1, 4):
        _listed(f"2023010{day}000002", f"2023-01-0{day} 15:00", "剰余金の配当に関するお知らせ")
    monkeypatch.setattr(timely_job, "http_get", _offline)
    args = ["1", "--corpus", str(tmp_path / "corpus.db"), "--dest", str(dest), "--limit", "2"]

    def run() -> str:
        assert timely_job.main(args) == 0
        return capsys.readouterr().out

    opened: list[str] = []
    monkeypatch.setattr(timely, "HELD", tuple(
        lambda db, notice, d, read=read: (opened.append(notice.no), read(db, notice, d))[1] for read in timely.HELD))
    assert "timely done listed=8 added=2 done=0 failed=0 missing=3 waiting=3 " in run()
    assert set(opened) == {"20260105000001", "20260104000001"}
    assert "added=2 done=2 failed=0 missing=3 waiting=1 " in run()
    assert "added=1 done=4 failed=0 missing=3 waiting=0 " in run()
    opened.clear()
    assert "added=0 done=5 failed=0 missing=3 waiting=0 " in run()
    assert opened == []


def _api(responses: list[httpx.Response], calls: list[str]) -> timely_irbank.Api:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return responses.pop(0)

    return timely_irbank.Api(httpx.Client(transport=httpx.MockTransport(handler)), 0)


def test_api_pages_with_the_cursor_and_skips_unknown_securities(monkeypatch) -> None:
    monkeypatch.setattr(timely_irbank.time, "sleep", lambda s: None)
    calls: list[str] = []
    api = _api([
        httpx.Response(200, json={"disclosures": [{"doc_id": "1"}], "next_cursor": "c1"}),
        httpx.Response(200, json={"disclosures": [{"doc_id": "2"}], "next_cursor": None}),
        httpx.Response(404, json={"error": "not_found"}),
    ], calls)
    assert [d["doc_id"] for d in irbank_api.disclosures(api.get, "9828", date(2021, 8, 1), date(2026, 12, 9))] == ["1", "2"]
    assert "cursor=c1" in calls[1]
    assert irbank_api.disclosures(api.get, "1305", date(2021, 8, 1), date(2026, 12, 9)) == []


def test_api_waits_on_the_minute_limit_and_stops_on_the_daily_limit(monkeypatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(timely_irbank.time, "sleep", waits.append)
    calls: list[str] = []
    api = _api([
        httpx.Response(429, headers={"retry-after": "7", "x-ratelimit-daily-remaining": "120"}),
        httpx.Response(200, headers={"x-ratelimit-daily-remaining": "119"}, content=b"%PDF-1.4"),
        httpx.Response(429, headers={"x-ratelimit-daily-remaining": "0"}),
    ], calls)
    assert timely_irbank.pdf(api, "https://api.irbank.net/v1/disclosures/1/pdf") == b"%PDF-1.4"
    assert 7 in waits and api.remaining == "119"
    with pytest.raises(timely.Stop, match="daily_limit"):
        timely_irbank.pdf(api, "https://api.irbank.net/v1/disclosures/2/pdf")



@pytest.fixture
def stocks():
    with SessionLocal() as db:
        db.add_all(Stock(code=code, product_category=category, name=name) for code, category, name in (
            ("72031", "011", "トヨタ自動車優先"), ("72030", "011", "トヨタ自動車"), ("262A0", "011", "名前にファンドが付く普通株"),
            ("48750", "021", "外国株"), ("89510", "013", "日本都市投資法人"), ("11110", None, "区分の無い会社"), ("25935", "", "優先株だけの会社"),
            ("13060", "014", "上場ＥＴＦ"), ("15570", "023", "外国ＥＴＦ"), ("32490", "013", "産業ファンド投資法人"),
            ("92820", "013", "いちごグリーンインフラ投資法人"), ("83010", "012", "日本銀行"), ("13070", None, "テストＥＴＦ"),
            ("22221", "011", "普通株"), ("22220", "014", "同じ 4 桁の上場ＥＴＦ")))
        db.commit()


def test_all_issuers_are_companies_and_reits_one_code_per_4_digits(stocks) -> None:
    with SessionLocal() as db:
        found, notes = timely_irbank.issuers(db, None)
        assert not db.in_transaction()
    assert notes == []
    assert found == [Issuer("11110", "1111"), Issuer("22221", "2222"), Issuer("25935", "2593"), Issuer("262A0", "262A"),
                     Issuer("48750", "4875"), Issuer("72030", "7203"), Issuer("89510", "8951")]


def test_issuers_by_code_say_why_a_code_is_skipped(stocks) -> None:
    with SessionLocal() as db:
        assert timely_irbank.issuers(db, ["13060", "13070", "72030", "72031", "99990"]) == (
            [Issuer("72030", "7203")],
            ["skip excluded 13060 014 上場ＥＴＦ", "skip excluded 13070 - テストＥＴＦ", "skip unknown 99990"])
        assert timely_irbank.issuers(db, ["72031"])[0] == [Issuer("72030", "7203")]
        assert timely_irbank.issuers(db, ["22220"])[0] == []
        assert timely_irbank.issuers(db, [])[0] == []


def test_code5_takes_4_or_5_characters() -> None:
    assert [timely_irbank.code5(c) for c in ("7203", "72031", " 262a ")] == ["72030", "72031", "262A0"]
    with pytest.raises(ValueError, match="4〜5 桁"):
        timely_irbank.code5("!!!!")


def _irbank_row(doc_id: str, title: str, at: str, source: str = "tdnet") -> dict:
    return {"doc_id": doc_id, "source": source, "title": title, "disclosed_at": at}


def test_irbank_list_rows_become_tdnet_disclosures_in_jst() -> None:
    rows = [
        _irbank_row("20260212558113", "資金の借入に関するお知らせ", "2026-02-13T10:00:00.000Z"),
        _irbank_row("20260130500001", "2026年3月期第3四半期決算短信〔日本基準〕(連結)", "2026-01-30T07:00:00.000Z"),
        _irbank_row("S100ABCD", "臨時報告書（子会社の異動）", "2026-02-14T01:00:00.000Z", source="edinet"),
    ]
    assert [(d.disclosure_no, d.disclosed_at, d.origin) for d in irbank_api.tdnet_rows(rows, "98280")] == [
        ("20260212558113", datetime(2026, 2, 13, 19, 0), "irbank"),
        ("20260130500001", datetime(2026, 1, 30, 16, 0), "irbank"),
    ]


def test_irbank_tool_stores_every_list_row_and_fetches_only_pdfs_it_lacks(tmp_path, dest, monkeypatch, capsys) -> None:
    _html("20211215452790")
    calls: list[str] = []
    listing = {"disclosures": [
        _irbank_row("20260212558113", "資金の借入に関するお知らせ", "2026-02-13T10:00:00.000Z"),
        _irbank_row("20211215452790", "配当予想の修正に関するお知らせ", "2021-12-15T06:00:00.000Z"),
        _irbank_row("20260130500001", "2026年3月期第3四半期決算短信〔日本基準〕(連結)", "2026-01-30T07:00:00.000Z"),
    ], "next_cursor": None}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/disclosures"):
            return httpx.Response(200, json=listing if "9828" in request.url.path else {"disclosures": []})
        return httpx.Response(200, headers={"x-ratelimit-daily-remaining": "99"}, content=make_pdf("IRBANK pdf", "3"))

    monkeypatch.setattr(timely_irbank.config, "IRBANK_API_KEY", "k")
    monkeypatch.setattr(irbank_api, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(timely_irbank, "issuers", lambda db, codes: (
        [Issuer("13010", "1301"), Issuer("98280", "9828"), Issuer("99840", "9984")], []))
    args = ["--all", "--since", "2021-08-01", "--sleep", "0", "--corpus", str(tmp_path / "corpus.db"), "--dest", str(dest)]

    assert timely_irbank.main([*args, "--dry-run"]) == 0
    assert "timely_irbank stopped=done companies=3 last=99840 listed=2 added=0 done=0 failed=0" in capsys.readouterr().out
    with SessionLocal() as db:
        assert db.scalar(select(TdnetDisclosure.disclosure_no)) is None
    calls.clear()

    assert timely_irbank.main([*args, "--until-code", "9984"]) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == "timely_irbank stopped=done companies=2 last=98280 listed=2 added=2 done=0 failed=0 remaining=99"
    assert [c.rsplit("/", 2)[-2:] for c in calls] == [["1301", "disclosures"], ["9828", "disclosures"],
                                                       ["20260212558113", "pdf"]]
    with SessionLocal() as db:
        stored = dict(db.execute(select(TdnetDisclosure.disclosure_no, TdnetDisclosure.origin)).all())
    assert stored == {"20260212558113": "irbank", "20211215452790": "irbank", "20260130500001": "irbank"}
    engine = corpus.read_engine(tmp_path / "corpus.db")
    assert {no: extractor for no, (_, extractor, _) in _bodies(engine).items()} == {
        "20260212558113": timely.EXTRACTOR, "20211215452790": timely.HTML_EXTRACTOR}
    assert (dest / "9828" / "20260212558113.pdf").is_file()
