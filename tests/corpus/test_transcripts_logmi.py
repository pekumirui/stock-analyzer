from __future__ import annotations

import gzip
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app import corpus, transcripts
from app.corpus import JST, Source
from app.db import SessionLocal
from app.models import Stock, Transcript, TranscriptTag
from app.transcripts import Status, logmi
from jobs.corpus import logmi as logmi_job

DATA = Path(__file__).resolve().parent / "testdata" / "logmi"


def _html(name: str) -> bytes:
    return (DATA / f"{name}.html").read_bytes()


@pytest.fixture(autouse=True)
def _empty_ledger() -> None:
    with SessionLocal() as db:
        db.execute(delete(TranscriptTag))
        db.execute(delete(Transcript))
        db.commit()


def _seed_stocks() -> None:
    with SessionLocal() as db:
        for code, name in (("49720", "綜研化学"), ("59020", "ホッカン")):
            if db.get(Stock, code) is None:
                db.add(Stock(code=code, name=name))
        db.commit()


def test_parse_reads_the_article_fields_and_names_slide_sections() -> None:
    t = logmi.parse(_html("386313").decode())
    assert (t.source, t.source_id, t.doc_id) == (Source.LOGMI, "386313", "logmi-386313")
    assert t.url == "https://finance.logmi.jp/articles/386313"
    assert t.title.startswith("綜研化学、上期は価格改定やコスト削減で前期比増収増益")
    assert t.subtitle == "2027年3月期第2四半期決算説明"
    assert (t.company_name, t.code) == ("綜研化学株式会社", "49720")
    assert t.held_on == date(2026, 11, 27)
    assert t.published_at == datetime(2026, 12, 11, 19, 0, 1, tzinfo=JST)
    assert (t.tags, t.kind, t.truncated) == (("決算説明会",), "earnings_call", False)
    assert [name for name, _ in t.sections] == [
        "pres-01 2027年3月期 上期実績及び通期見通し", "pres-02 2027年3月期 配当予想", "pres-03 投資・減価償却",
    ]
    first = dict(t.sections)["pres-01 2027年3月期 上期実績及び通期見通し"]
    assert first.startswith("冨田幸二氏：代表取締役社長執行役員の冨田です。")
    assert "img.logmi.jp" not in first


def test_each_question_block_is_its_own_qa_section() -> None:
    t = logmi.parse(_html("386277").decode())
    assert t.truncated is False
    assert t.tags == ("決算説明会", "質疑応答あり")
    names = [name for name, _ in t.sections]
    assert names == ["pres-01 はじめに", "pres-02 コーポレートガバナンス",
                     "qa-01 充填事業の伸び悩みの要因について", "qa-02 プリフォームの成長要因について"]
    assert dict(t.sections)[names[2]].startswith("質問者：容器事業と充填事業の捉え方についてです。")


def test_the_members_lock_marks_the_article_truncated() -> None:
    assert logmi.parse(_html("386277_truncated").decode()).truncated is True


def test_long_section_names_fit_the_corpus_column() -> None:
    assert len(transcripts.section_name("qa", 3, "あ" * 300)) == transcripts.SECTION_CHARS


def test_listing_reads_article_numbers_with_their_listed_day() -> None:
    cards = logmi.listing(_html("search").decode())
    assert [c.source_id for c in cards][:3] == ["386473", "386137", "386313"]
    assert cards[0].listed_on == date(2026, 12, 15)
    assert len(cards) == len({c.source_id for c in cards}) == 11


def test_a_full_article_goes_to_the_ledger_raw_and_corpus(tmp_path: Path) -> None:
    _seed_stocks()
    engine = corpus.open_engine(tmp_path / "corpus.db")
    raw_dir = tmp_path / "logmi"
    with SessionLocal() as db:
        status = transcripts.ingest(db, engine, raw_dir, "386313", _html("386313"), logmi.parse)
        row = db.get(Transcript, ("logmi", "386313"))
        tags = db.scalars(select(TranscriptTag.tag).where(TranscriptTag.source_id == "386313")).all()
    assert status is Status.OK
    assert (row.code, row.status, row.held_on, row.published_at) == (
        "49720", "ok", date(2026, 11, 27), datetime(2026, 12, 11, 19, 0, 1))
    assert row.subtitle == "2027年3月期第2四半期決算説明"
    assert tags == ["決算説明会"]
    assert gzip.decompress((raw_dir / "386313.html.gz").read_bytes()) == _html("386313")
    entries = corpus.document("logmi-386313", engine=engine)
    assert [e.section for e in entries][:1] == ["pres-01 2027年3月期 上期実績及び通期見通し"]
    assert {(e.code, e.doc_type, e.available_at) for e in entries} == {
        ("49720", "earnings_call", datetime(2026, 12, 11, 19, 0, 1, tzinfo=JST))}
    hits = corpus.search("利益還元を重要な政策", engine=engine)
    assert [(h.doc_id, h.section) for h in hits] == [("logmi-386313", "pres-02 2027年3月期 配当予想")]
    assert corpus.search("利益還元を重要な政策", as_of=datetime(2026, 12, 11, 18, 59, tzinfo=JST),
                         engine=engine) == []
    with engine.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT period_type FROM documents WHERE doc_id = 'logmi-386313'").scalar_one() is None


def test_rerun_and_rebuild_from_raw_converge(tmp_path: Path) -> None:
    _seed_stocks()
    engine = corpus.open_engine(tmp_path / "corpus.db")
    raw_dir = tmp_path / "logmi"
    with SessionLocal() as db:
        transcripts.ingest(db, engine, raw_dir, "386313", _html("386313"), logmi.parse)
        before = corpus.sizes(engine)
        transcripts.ingest(db, engine, raw_dir, "386313", _html("386313"), logmi.parse)
        assert corpus.sizes(engine) == before
    rebuilt = corpus.open_engine(tmp_path / "rebuilt.db")
    with SessionLocal() as db:
        counts = transcripts.rebuild(db, rebuilt, raw_dir, logmi.parse)
    assert counts[Status.OK] == 1
    assert corpus.sizes(rebuilt) == before


def test_truncated_stays_out_of_corpus_until_the_full_text_arrives(tmp_path: Path) -> None:
    _seed_stocks()
    engine = corpus.open_engine(tmp_path / "corpus.db")
    raw_dir = tmp_path / "logmi"
    with SessionLocal() as db:
        assert transcripts.ingest(db, engine, raw_dir, "386277", _html("386277_truncated"), logmi.parse) \
            is Status.TRUNCATED
        assert corpus.document("logmi-386277", engine=engine) == []
        assert transcripts.known(db, Source.LOGMI)["386277"] is Status.TRUNCATED
        assert transcripts.ingest(db, engine, raw_dir, "386277", _html("386277"), logmi.parse) is Status.OK
        assert db.get(Transcript, ("logmi", "386277")).status == "ok"
    assert [e.section for e in corpus.document("logmi-386277", engine=engine)][-1] == \
        "qa-02 プリフォームの成長要因について"


def test_an_article_of_a_company_not_in_stocks_is_kept_without_corpus(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    html = _html("386313").replace("4972".encode(), "9999".encode())
    with SessionLocal() as db:
        assert transcripts.ingest(db, engine, tmp_path / "logmi", "386313", html, logmi.parse) is Status.NO_CODE
        assert db.get(Transcript, ("logmi", "386313")).status == "no_code"
    assert corpus.document("logmi-386313", engine=engine) == []


def test_parse_rejects_a_page_of_another_article(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    with SessionLocal() as db, pytest.raises(ValueError):
        transcripts.ingest(db, engine, tmp_path / "logmi", "1", _html("386313"), logmi.parse)


def _listing(*ids: str, day: str = "12/15") -> bytes:
    links = "".join(f'<li><a class="ArticleListCard_link__x" href="/articles/{i}">t</a></li>' for i in ids)
    return ('<section class="DateGroup_container__a"><h3><span class="DateGroup_year__b">2026年</span>'
            f'<span class="DateGroup_monthDay__c">{day}</span></h3><ul>{links}</ul></section>').encode()


class FakeSite:
    def __init__(self, pages: dict[str, list[bytes]], *, signin: int = 200) -> None:
        self.pages = pages
        self.signin = signin
        self.requests: list[str] = []
        self.bodies: list[bytes] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        self.requests.append(f"{request.method} {path}")
        if request.method == "POST":
            self.bodies.append(request.content)
            return httpx.Response(self.signin, json={"message": "x", "redirect_to": "/"})
        if path == logmi.SIGNIN_PAGE:
            return httpx.Response(200, text="<html></html>")
        queue = self.pages.get(path)
        if not queue:
            return httpx.Response(200, content=_listing()) if path.startswith("/search") else httpx.Response(404)
        return httpx.Response(200, content=queue.pop(0) if len(queue) > 1 else queue[0])

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=logmi.BASE, transport=httpx.MockTransport(self.handler))


def _search(tag: str, page: int) -> str:
    return logmi.search_path(tag, page)


@pytest.fixture
def no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logmi.time, "sleep", lambda _s: None)


def test_login_stops_on_lock_and_never_says_the_password() -> None:
    for code, error in ((423, logmi.Locked), (422, logmi.LoginFailed)):
        fake = FakeSite({}, signin=code)
        with pytest.raises(error) as got:
            logmi.Site(fake.client(), sleep=lambda _s: None).login("me@example.com", "s3cret-pw")
        assert "s3cret-pw" not in str(got.value)
        assert fake.requests == ["GET /signin", "POST /finance/internal_api/v1/users/signin"]
        assert b'"password":"s3cret-pw"' in fake.bodies[0].replace(b" ", b"")
    assert not issubclass(logmi.LoginFailed, logmi.Locked)


def test_requests_are_spaced_by_the_interval() -> None:
    now = [100.0]
    waits: list[float] = []

    def sleep(s: float) -> None:
        waits.append(s)
        now[0] += s

    site = logmi.Site(FakeSite({}).client(), interval=2.0, sleep=sleep, clock=lambda: now[0])
    site.get(_search("決算説明会", 1))
    now[0] += 0.5
    site.get(_search("決算説明会", 2))
    assert waits == [1.5]


def _job(tmp_path: Path, fake: FakeSite, monkeypatch: pytest.MonkeyPatch, capsys, *args: str) -> tuple[int, str]:
    monkeypatch.setattr(logmi_job.config, "LOGMI_EMAIL", "me@example.com")
    monkeypatch.setattr(logmi_job.config, "LOGMI_PASSWORD", "pw")
    monkeypatch.setattr(logmi, "client", fake.client)
    rc = logmi_job.main(["--corpus", str(tmp_path / "corpus.db"), "--dest", str(tmp_path / "logmi"), *args])
    return rc, capsys.readouterr().out


def test_job_takes_new_articles_until_a_known_page_and_retries_truncated(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, no_wait) -> None:
    _seed_stocks()
    tag = logmi.TAGS[0]
    fake = FakeSite({
        _search(tag, 1): [_listing("386313", "386277")],
        logmi.article_path("386313"): [_html("386313")],
        logmi.article_path("386277"): [_html("386277_truncated"), _html("386277")],
    })
    rc, out = _job(tmp_path, fake, monkeypatch, capsys)
    assert rc == 0
    assert "logmi done pages=3 listed=2 ok=1 truncated=1 no_code=0 failed=0" in out
    assert fake.requests.count("GET /articles/386277") == 1
    fake.requests.clear()
    rc, out = _job(tmp_path, fake, monkeypatch, capsys)
    assert rc == 0
    assert "listed=0 ok=1 truncated=0" in out
    assert [r for r in fake.requests if r.startswith("GET /articles")] == ["GET /articles/386277"]
    assert [e.section for e in corpus.document("logmi-386277", engine=corpus.read_engine(tmp_path / "corpus.db"))]


def test_job_without_credentials_does_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(logmi_job.config, "LOGMI_EMAIL", "")
    monkeypatch.setattr(logmi, "client", lambda: pytest.fail("no network without credentials"))
    assert logmi_job.main(["--corpus", str(tmp_path / "corpus.db"), "--dest", str(tmp_path / "logmi")]) == 0
    assert "LOGMI_EMAIL と LOGMI_PASSWORD が無い" in capsys.readouterr().out


def test_job_fails_loudly_when_login_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, no_wait) -> None:
    rc, out = _job(tmp_path, FakeSite({}, signin=423), monkeypatch, capsys)
    assert rc == 1
    assert "logmi login failed" in out and "423" in out


def test_backfill_walks_past_known_pages_and_stops_before_since(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, no_wait) -> None:
    from tools.logmi import backfill

    _seed_stocks()
    tag = logmi.TAGS[1]
    old = _html("386313").replace(b"386313", b"100001")
    fake = FakeSite({
        _search(tag, 1): [_listing("386313")],
        _search(tag, 2): [_listing("100001", day="12/29").replace(b"2026", b"2019")],
        logmi.article_path("386313"): [_html("386313")],
        logmi.article_path("100001"): [old],
    })
    monkeypatch.setattr(logmi_job.config, "LOGMI_EMAIL", "me@example.com")
    monkeypatch.setattr(logmi_job.config, "LOGMI_PASSWORD", "pw")
    monkeypatch.setattr(logmi, "client", fake.client)
    rc = backfill.main(["--tag", tag, "--corpus", str(tmp_path / "corpus.db"), "--dest", str(tmp_path / "logmi")])
    assert rc == 0
    assert "GET /articles/100001" not in fake.requests
    assert "logmi_backfill done pages=2 listed=1 ok=1" in capsys.readouterr().out
