from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from app import corpus
from app.corpus import JST, Source, documents, timely
from app.db import SessionLocal
from jobs.corpus import timely as timely_job
from tests.xbrl.test_tdnet_pdf import make_pdf
from tools.corpus import timely_irbank

TITLES = [
    ("Food Odyssey Pty.Ltd.の株式の取得(子会社化)および資金の借入に関するお知らせ", ("m_and_a", "borrowing")),
    ("連結子会社の異動（株式譲渡）に関するお知らせ", ("m_and_a",)),
    ("D2C事業の譲受に関するお知らせ", ("m_and_a",)),
    ("鉄鋼ロール事業の譲渡及び非鉄ロール事業の撤退に関するお知らせ", ("m_and_a",)),
    ("IntraBio社の買収完了について", ("m_and_a",)),
    ("資金の借入れ及び借入金の返済に関するお知らせ", ("borrowing",)),
    ("特別損失の計上及び通期業績予想の修正に関するお知らせ", ("extraordinary",)),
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


def test_irbank_list_becomes_notices_since_the_day() -> None:
    page = "".join(
        f'<dt>{ymd}</dt><dd><a class="nxq" title="9828 社 | {title}（{ymd} {hm}提出）" href="/9828/{doc}">{title}（{hm}）</a></dd>'
        for doc, title, ymd, hm in [
            ("140120260212558113", "Food Odyssey Pty.Ltd.の株式の取得(子会社化)および資金の借入に関するお知らせ", "2026/02/13", "19:00"),
            ("140120260130500001", "2026年3月期第3四半期決算短信〔日本基準〕(連結)", "2026/01/30", "16:00"),
            ("140120230508559877", "特別損失の計上に関するお知らせ", "2023/05/12", "17:00"),
        ]
    )
    got = timely_irbank.notices(page, "98280", "9828", date(2025, 1, 1))
    assert [(n.pdf_id, n.published_at, n.url) for n in got] == [
        ("140120260212558113", datetime(2026, 2, 13, 19, 0, tzinfo=JST),
         "https://api.irbank.net/api/market-files/v1/tdnet/20260212558113.pdf"),
    ]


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
    assert (dest / "9828" / "140120260212558113.pdf").read_bytes() == pdf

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


def test_backfill_documents_keeps_timely_rows(engine, dest) -> None:
    timely.ingest(engine, [_notice("A", "2026-02-13 19:00")], lambda url: make_pdf(), dest, log=lambda s: None)
    with SessionLocal() as db:
        assert documents.backfill(db, engine) == {"edinet": 0, "tdnet": 0, "missing_edinet": 0, "missing_tdnet": 0}
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("SELECT source, doc_id, period_type, available_at FROM documents").fetchall()
    assert rows == [("timely", "A", None, "2026-02-13 19:00:00.000000")]
