from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

from app import corpus
from app.corpus import JST, Source, documents, timely
from app.db import SessionLocal
import gzip

from app.models import Statement, TdnetPdfDocument, XbrlDocument, XbrlFiling
from jobs.corpus import timely as timely_job
from jobs.corpus import timely_db as db_job
from tests.xbrl.test_tdnet_pdf import make_pdf
from tools.corpus import timely_irbank

TITLES = [
    ("Food Odyssey Pty.Ltd.の株式の取得(子会社化)および資金の借入に関するお知らせ", ("m_and_a", "borrowing")),
    ("連結子会社の異動（株式譲渡）に関するお知らせ", ("m_and_a",)),
    ("D2C事業の譲受に関するお知らせ", ("m_and_a",)),
    ("鉄鋼ロール事業の譲渡及び非鉄ロール事業の撤退に関するお知らせ", ("m_and_a",)),
    ("IntraBio社の買収完了について", ("m_and_a",)),
    ("資金の借入れ及び借入金の返済に関するお知らせ", ("borrowing",)),
    ("特別損失の計上及び通期業績予想の修正に関するお知らせ", ("extraordinary", "forecast_revision")),
    ("2025年3月期通期連結業績予想の修正に関するお知らせ", ("forecast_revision",)),
    ("業績予想の修正及び配当予想の修正（増配）に関するお知らせ", ("forecast_revision", "dividend_revision")),
    ("2024年６月期の運用状況及び１口当たり分配金の予想の修正に関するお知らせ", ("dividend_revision",)),
    ("EarnForecastRevision", ("forecast_revision",)),
    ("DividendForecastRevision", ("dividend_revision",)),
    ("2021年12月期（第121期）の配当予想に関するお知らせ", ()),
    ("業績予想と実績値との差異に関するお知らせ", ()),
    ("投資有価証券売却益(特別利益)の計上に関するお知らせ", ("extraordinary",)),
    ("減損損失の計上に関するお知らせ", ("extraordinary",)),
    ("連結子会社(特定子会社)の異動(株式譲渡)及び特別損失の計上に関するお知らせ", ("m_and_a", "extraordinary")),
    ("(開示事項の経過)固定資産の譲渡及び特別利益並びに特別損失の計上に関するお知らせ", ("extraordinary", "asset_sale")),
    ("固定資産の譲渡に関するお知らせ", ("asset_sale",)),
    ("自己株式の取得状況に関するお知らせ", ()),
    ("自己株式取得及び自己株式の公開買付けに関するお知らせ", ()),
    ("株式報酬制度における株式取得に係る事項の決定に関するお知らせ", ()),
    ("第42期定時株主総会決議結果及び当社株式の大量取得行為に関する対応策（買収への対応方針）に基づく対抗措置発動の追認に関するお知らせ", ()),
    ("固定資産の取得に関するお知らせ", ()),
    ("2027年3月期第2四半期(中間期)決算短信〔日本基準〕(連結)", ()),
    ("大型受注に関するお知らせ", ("order",)),
    ("大型受注に関するお知らせ（開示事項の経過）", ("order",)),
    ("大手半導体関連メーカーより大口受注のお知らせ", ("order",)),
    ("DI露光装置「LAMBDI」海外パッケージメーカーより量産機を受注", ("order",)),
    ("(変更)「系統蓄電所向けの蓄電池の受注契約締結に関するお知らせ」の一部変更に関するお知らせ", ("order",)),
    ("2026年11月度 受注速報", ()),
    ("2027年3月期 11月度 GPUサーバ販売 月次受注速報", ()),
    ("2027年春夏商品のホールセール受注状況に関するお知らせ", ()),
    ("受注損失引当金の計上に関するお知らせ", ()),
]


@pytest.mark.parametrize(("title", "want"), TITLES)
def test_kinds_reads_the_title(title: str, want: tuple[str, ...]) -> None:
    assert timely.kinds(title) == want


def _notice(pdf_id: str, at: str, title: str = "資金の借入に関するお知らせ", code: str = "98280") -> timely.Notice:
    return timely.Notice(pdf_id, code, title, datetime.fromisoformat(at).replace(tzinfo=JST), f"https://x/{pdf_id}.pdf")


def test_tdnet_rows_become_notices_once_per_pdf_and_only_for_the_kinds() -> None:
    url = "https://www.release.tdnet.info/inbs/140120260213558113.pdf"
    rows = [
        {"company_code": "98280", "title": "資金の借入に関するお知らせ", "pubdate": "2026-02-13 19:00:00", "document_url": url},
        {"company_code": "98280", "title": "資金の借入に関するお知らせ", "pubdate": "2026-02-13 19:00:00", "document_url": url},
        {"company_code": "98280", "title": "自己株式の取得状況に関するお知らせ", "pubdate": "2026-02-13 15:00:00",
         "document_url": "https://www.release.tdnet.info/inbs/140120260213500001.pdf"},
        {"company_code": "98280", "title": "特別損失の計上に関するお知らせ", "pubdate": "2026-02-13 15:00:00", "document_url": ""},
    ]
    assert timely_job.notices(rows) == [
        timely.Notice("140120260213558113", "98280", "資金の借入に関するお知らせ",
                      datetime(2026, 2, 13, 19, 0, tzinfo=JST), url),
    ]


def _api_row(doc_id: str, title: str, at: str, source: str = "tdnet") -> dict:
    return {"doc_id": doc_id, "source": source, "title": title, "disclosed_at": at,
            "pdf_url": f"https://api.irbank.net/api/market-files/v1/tdnet/{doc_id}.pdf"}


def test_api_rows_become_notices_for_tdnet_kinds_in_jst() -> None:
    rows = [
        _api_row("20260212558113", "Food Odyssey Pty. Ltd. の株式の取得（子会社化）および資金の借入に関するお知らせ",
                 "2026-02-13T10:00:00.000Z"),
        _api_row("20260130500001", "2026年3月期第3四半期決算短信〔日本基準〕(連結)", "2026-01-30T07:00:00.000Z"),
        _api_row("S100ABCD", "臨時報告書（子会社の異動）", "2026-02-14T01:00:00.000Z", source="edinet"),
    ]
    got = timely_irbank.notices(rows, "98280")
    assert [(n.pdf_id, n.published_at, n.url) for n in got] == [
        ("20260212558113", datetime(2026, 2, 13, 19, 0, tzinfo=JST),
         "https://api.irbank.net/v1/disclosures/20260212558113/pdf"),
    ]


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
    assert [d["doc_id"] for d in timely_irbank.disclosures(api, "9828", date(2021, 8, 1), date(2026, 12, 9))] == ["1", "2"]
    assert "cursor=c1" in calls[1]
    assert timely_irbank.disclosures(api, "1305", date(2021, 8, 1), date(2026, 12, 9)) == []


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
def engine(tmp_path: Path):
    return corpus.open_engine(tmp_path / "corpus.db")


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    return tmp_path / "timely"


def test_ingest_keeps_the_pdf_and_reads_a_kept_pdf_without_fetching(tmp_path: Path, dest: Path) -> None:
    pdf = make_pdf("kept", "1")
    notice = _notice("140120260212558113", "2026-02-13 19:00")
    first = corpus.open_engine(tmp_path / "first.db")
    timely.ingest(first, [notice], lambda url: pdf, dest, log=lambda s: None)
    assert (dest / "9828" / "20260212558113.pdf").read_bytes() == pdf

    def offline(url: str) -> bytes:
        raise AssertionError(url)

    rebuilt = corpus.open_engine(tmp_path / "rebuilt.db")
    assert timely.ingest(rebuilt, [notice], offline, dest, log=lambda s: None).line() == "listed=1 added=1 done=0 failed=0"
    entry, = corpus.document("140120260212558113", engine=rebuilt)
    assert "kept" in corpus.text_of(rebuilt, entry)


def test_ingest_puts_title_and_pdf_text_and_is_seen_only_from_the_publication_time(engine, dest) -> None:
    pdf = make_pdf("Food Odyssey revenue", "88,668,771")
    logs: list[str] = []
    counts = timely.ingest(engine, [_notice("140120260212558113", "2026-02-13 19:00")], lambda url: pdf, dest, log=logs.append)
    assert counts.line() == "listed=1 added=1 done=0 failed=0"

    def ids(as_of: str) -> list[tuple[str, str, str]]:
        hits = corpus.search("88,668,771", code="98280", as_of=datetime.fromisoformat(as_of).replace(tzinfo=JST), engine=engine)
        return [(h.source.value, h.doc_id, h.doc_type) for h in hits]

    assert ids("2026-02-13T18:59") == []
    assert ids("2026-02-13T19:00") == [("timely", "140120260212558113", "borrowing")]
    entry, = corpus.document("140120260212558113", engine=engine)
    body = corpus.text_of(engine, entry)
    assert body.startswith("資金の借入に関するお知らせ\n\n")
    assert "Food Odyssey revenue" in body
    assert corpus.latest_documents(engine, Source.TDNET) == []


def test_ingest_skips_done_pdfs_counts_failures_and_stops_on_stop(engine, dest) -> None:
    pdf = make_pdf()
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        if "BAD" in url:
            raise ValueError("not a PDF")
        if "STOP" in url:
            raise timely.Stop("http=429")
        return pdf

    first = timely.ingest(engine, [_notice("A", "2026-02-13 19:00"), _notice("BAD", "2026-02-13 19:00")], fetch, dest,
                          log=lambda s: None)
    assert first.line() == "listed=2 added=1 done=0 failed=1"
    calls.clear()
    with pytest.raises(timely.Stop):
        timely.ingest(engine, [_notice("A", "2026-02-13 19:00"), _notice("STOP", "2026-02-13 19:00"),
                               _notice("C", "2026-02-13 19:00")], fetch, dest, log=lambda s: None)
    assert calls == ["https://x/STOP.pdf"]
    assert corpus.extracted(engine, Source.TIMELY, timely.EXTRACTOR) == {"A"}


def test_a_disclosure_in_from_tdnet_with_18_digits_is_not_taken_again_from_the_api_with_14(engine, dest) -> None:
    timely.ingest(engine, [_notice("140120260212558113", "2026-02-13 19:00")], lambda url: make_pdf(), dest, log=lambda s: None)

    def offline(url: str) -> bytes:
        raise AssertionError(url)

    again = timely.ingest(engine, [_notice("20260212558113", "2026-02-13 19:00")], offline, dest, log=lambda s: None)
    assert again.line() == "listed=1 added=0 done=1 failed=0"
    assert [p.name for p in dest.rglob("*.pdf")] == ["20260212558113.pdf"]


def test_backfill_documents_keeps_timely_rows(engine, dest) -> None:
    timely.ingest(engine, [_notice("A", "2026-02-13 19:00")], lambda url: make_pdf(), dest, log=lambda s: None)
    with SessionLocal() as db:
        assert documents.backfill(db, engine) == {"edinet": 0, "tdnet": 0, "missing_edinet": 0, "missing_tdnet": 0}
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("SELECT source, doc_id, period_type, available_at FROM documents").fetchall()
    assert rows == [("timely", "A", None, "2026-02-13 19:00:00.000000")]


FORECAST_HTML = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "html" / "20211215452790.html.gz"


def _pdf_row(db, no: str, title: str, clock: str | None, kind: str | None, status: str = "ok") -> None:
    db.add(TdnetPdfDocument(disclosure_no=no, code="77510", disclosed_date=date(2021, 12, 15), disclosed_time=clock,
                            title=title, status=status, html_gz=FORECAST_HTML.read_bytes() if status == "ok" else None,
                            created_at=datetime(2026, 12, 1)))
    if kind:
        db.add(Statement(disclosure_no=no, code="77510", disclosed_date=date(2021, 12, 15), type_of_document=kind))


def test_html_job_puts_revisions_without_a_zip_into_timely_by_title_or_jquants_kind(tmp_path: Path, dest: Path, capsys) -> None:
    db = SessionLocal()
    try:
        _pdf_row(db, "20211215452790", "2021年12月期（第121期）の配当予想に関するお知らせ", "15:00:00", "DividendForecastRevision")
        _pdf_row(db, "20211215400001", "業績予想の修正に関するお知らせ", None, None)
        _pdf_row(db, "20211215400002", "2021年12月期 決算短信〔日本基準〕(連結)", "15:00:00", "FYFinancialStatements_Consolidated_JP")
        _pdf_row(db, "20211215400003", "業績予想の修正に関するお知らせ", "15:00:00", "EarnForecastRevision", status="failed")
        _pdf_row(db, "20211215400004", "特別損失の計上及び業績予想の修正に関するお知らせ", "16:00:00", "EarnForecastRevision")
        db.commit()
    finally:
        db.close()
    engine = corpus.open_engine(tmp_path / "corpus.db")
    timely.ingest(engine, [_notice("140120211215400004", "2021-12-15 16:00", "特別損失の計上及び業績予想の修正に関するお知らせ")],
                  lambda url: make_pdf(), dest, log=lambda s: None)

    assert db_job.main(["--corpus", str(tmp_path / "corpus.db")]) == 0
    assert db_job.main(["--corpus", str(tmp_path / "corpus.db")]) == 0
    out = capsys.readouterr().out
    assert "完了 html docs=2 sections=2" in out and "完了 html docs=0 sections=0" in out

    docs = {d.doc_id: d for d in corpus.latest_documents(engine, Source.TIMELY)}
    assert set(docs) == {"20211215452790", "20211215400001", "140120211215400004"}
    assert (docs["20211215452790"].doc_type, docs["20211215452790"].available_at) == (
        "dividend_revision", datetime(2021, 12, 15, 15, 0, tzinfo=JST))
    assert docs["20211215400001"].doc_type == "forecast_revision"
    (entry,) = corpus.document("20211215452790", engine=engine)
    text = corpus.text_of(engine, entry)
    assert text.startswith("2021年12月期（第121期）の配当予想に関するお知らせ\n\n")
    assert "1. 配当予想修正の理由" in text and "今 回 予 想 ５５．００ １００．００" in text
    assert corpus.document("20211215452790", as_of=datetime(2021, 12, 15, 14, 59, tzinfo=JST), engine=engine) == []

    again = timely.ingest(engine, [_notice("20211215452790", "2021-12-15 15:00", "配当予想の修正")],
                          lambda url: pytest.fail("must not fetch"), dest, log=lambda s: None)
    assert again.line() == "listed=1 added=0 done=1 failed=0"


def _zip_filing(db, doc_id: str, title: str, doc_type: str, parts: tuple[str, ...], html: str = "<p>本文</p>") -> None:
    f = XbrlFiling(code="52500", source="tdnet", doc_id=doc_id, doc_type=doc_type, title=title,
                   submitted_at=datetime(2026, 12, 11, 15, 31), raw_path=f"{doc_id}.zip", parse_status="parsed",
                   created_at=datetime(2026, 12, 11))
    db.add(f)
    db.flush()
    for seq, part in enumerate(parts):
        db.add(XbrlDocument(filing_id=f.id, seq=seq, part=part, file_name=f"{part}.htm", html_gz=gzip.compress(html.encode()),
                            bytes=len(html), sha256="0" * 64, created_at=datetime(2026, 12, 11)))


REVISION_HTML = ("<p>通期業績予想の修正に関するお知らせ</p><table><tr><td>売上高</td><td>4,000</td></tr></table>"
                 "<p>修正の理由</p><p>先行投資を継続しつつ、コストを抑えた。</p>")


def test_zip_summaries_of_revisions_go_to_timely_and_read_by_either_number(tmp_path: Path, dest: Path, capsys) -> None:
    db = SessionLocal()
    try:
        _zip_filing(db, "081220261211595196", "通期業績予想の修正に関するお知らせ", "forecast_revision", ("summary",), REVISION_HTML)
        _zip_filing(db, "081220261211500002", "配当予想に関するお知らせ", "other", ("summary",))
        db.add(Statement(disclosure_no="20261211500002", code="52500", disclosed_date=date(2026, 12, 11),
                         type_of_document="DividendForecastRevision"))
        _zip_filing(db, "081220261211500003", "2027年3月期 第2四半期決算短信", "quarterly", ("summary", "qualitative"))
        _zip_filing(db, "081220261211500004", "2027年3月期 第2四半期決算短信", "quarterly", ("summary",))
        _zip_filing(db, "081220261211595483", "業績予想の修正に関するお知らせ", "forecast_revision", ("summary",))
        db.commit()
    finally:
        db.close()
    engine = corpus.open_engine(tmp_path / "corpus.db")
    timely.ingest(engine, [_notice("140120261211595483", "2026-12-11 16:30", "業績予想の修正に関するお知らせ")],
                  lambda url: make_pdf(), dest, log=lambda s: None)

    assert db_job.main(["--corpus", str(tmp_path / "corpus.db")]) == 0
    assert db_job.main(["--corpus", str(tmp_path / "corpus.db")]) == 0
    out = capsys.readouterr().out
    assert "完了 zip docs=2 sections=2" in out and "完了 zip docs=0 sections=0" in out

    docs = {d.doc_id: d.doc_type for d in corpus.latest_documents(engine, Source.TIMELY) if d.doc_id.startswith("0812")}
    assert docs == {"081220261211595196": "forecast_revision", "081220261211500002": "dividend_revision"}
    (entry,) = corpus.document("081220261211595196", engine=engine)
    text = corpus.text_of(engine, entry)
    assert text.startswith("通期業績予想の修正に関するお知らせ\n\n") and "修正の理由" in text and "4,000" in text
    assert entry.available_at == datetime(2026, 12, 11, 15, 31, tzinfo=JST)

    (by_zip_number,) = corpus.document("081220261211595483", engine=engine)
    assert by_zip_number.doc_id == "140120261211595483"
    assert corpus.document("20261211595483", engine=engine)[0].doc_id == "140120261211595483"
    assert corpus.document("081220261211595483", as_of=datetime(2026, 12, 11, 16, 29, tzinfo=JST), engine=engine) == []
    assert corpus.document("081299999999999999", engine=engine) == []
