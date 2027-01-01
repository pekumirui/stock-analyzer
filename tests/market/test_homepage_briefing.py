from __future__ import annotations

import hashlib
import io
import json
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.market.briefing_store import SOURCE_HOMEPAGE
from app.models import BriefingDocument, TanshinCover
from jobs.market import homepage_briefing as mod

ROOT = Path(__file__).resolve().parents[2]
INDEX_URL = "https://ir.example.co.jp/ja/ir/library/result.html"


def _at(*parts: int) -> datetime:
    return datetime(*parts)


NOW = _at(2026, 11, 10, 18, 0, 0)
PAGE = """
<html><body>
<h1>決算短信・決算説明資料</h1>
<ul><li><a href="https://data.example.net/140120261109569902.pdf">第1四半期 決算短信〔日本基準〕(連結)</a></li></ul>
<div><h2>2027年6月期 第1四半期</h2><ul>
<li><a href="/ja/lib/main/00/linkList/09/link/(JP)Scripts_Q1.pdf"><img src="pdf.png" alt=""></a>
    <a href="/ja/lib/main/00/linkList/09/link/(JP)Scripts_Q1.pdf">ノーツ付き決算説明資料</a></li>
<li><a href="/ja/lib/main/00/linkList/08/link/(JP)Presentation%20Q1.pdf">決算説明資料</a></li>
</ul></div>
<div><h2>2026年6月期</h2><ul>
<li><a href="/ja/lib/main/00/linkList/07/link/QA.pdf">質疑応答サマリー</a></li>
<li><a href="/ja/lib/main/00/linkList/08/link/FY2026.pdf">決算説明資料</a></li>
<li><a href="https://video.example.com/index.html">決算説明動画</a></li>
<li><a href="/ja/lib/main/00/linkList/06/link/notice.pdf">決算説明会開催のお知らせ</a></li>
</ul></div>
<div><h2>2005年6月期</h2><h3>第2四半期</h3><ul>
<li><a href="/ja/lib/main/019/link/File596536573.pdf">中間決算説明資料</a></li>
</ul></div>
<h2><a href="/company/guide.pdf">企業情報</a></h2>
</body></html>
"""


class _Usage:
    def __init__(self, free: int) -> None:
        self.free = free


ENOUGH = _Usage(mod.MIN_FREE_BYTES)


@pytest.fixture(autouse=True)
def _host_disk_does_not_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    real = mod.run

    def run(*args, **kwargs):
        kwargs.setdefault("disk_usage", lambda path: ENOUGH)
        return real(*args, **kwargs)

    monkeypatch.setattr(mod, "run", run)
    monkeypatch.setattr(mod, "SLEEP_SEC", 0)


@pytest.fixture(autouse=True)
def _no_rows() -> None:
    db = SessionLocal()
    try:
        db.query(BriefingDocument).delete()
        db.query(TanshinCover).delete()
        db.commit()
    finally:
        db.close()


def _pdf(tag: str) -> bytes:
    return b"%PDF-1.4 " + tag.encode()


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "briefing_pages.json"
    path.write_text(
        json.dumps({"issuers": [{"code": "6728", "name": "アルバック", "index_url": INDEX_URL}]}),
        encoding="utf-8",
    )
    return path


def _rows() -> list[BriefingDocument]:
    db = SessionLocal()
    try:
        return (
            db.query(BriefingDocument)
            .filter(BriefingDocument.source == SOURCE_HOMEPAGE)
            .order_by(BriefingDocument.title)
            .all()
        )
    finally:
        db.close()


def _run(tmp_path: Path, page: str = PAGE, dates: dict[str, datetime] | None = None, **kwargs):
    gets: list[str] = []

    def fake_get(url: str) -> bytes:
        gets.append(url)
        if url == INDEX_URL:
            return page.encode("utf-8")
        return _pdf(url)

    def fake_date(data: bytes) -> datetime | None:
        for key, when in (dates or {}).items():
            if key.encode() in data:
                return when
        return None

    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            tmp_path / "briefing", _config(tmp_path),
            get=fake_get, read_date=fake_date, now=NOW, **kwargs,
        )
    return rc, gets, out.getvalue()


def test_links_take_heading_path_and_skip_tanshin() -> None:
    links = mod.parse_deck_links(PAGE, INDEX_URL, "67280")
    assert [link.title for link in links] == [
        "2027年6月期 第1四半期 ノーツ付き決算説明資料",
        "2027年6月期 第1四半期 決算説明資料",
        "2026年6月期 質疑応答サマリー",
        "2026年6月期 決算説明資料",
        "2005年6月期 第2四半期 中間決算説明資料",
    ]
    assert links[1].url == "https://ir.example.co.jp/ja/lib/main/00/linkList/08/link/(JP)Presentation%20Q1.pdf"
    assert len({link.document_id for link in links}) == 5
    assert all(link.document_id.isalnum() for link in links)


def test_document_id_survives_a_shifted_path() -> None:
    before = mod.parse_deck_links(PAGE, INDEX_URL, "67280")
    after = mod.parse_deck_links(PAGE.replace("linkList/08", "linkList/010"), INDEX_URL, "67280")
    assert [link.document_id for link in before] == [link.document_id for link in after]
    assert before[1].url != after[1].url


def test_non_ascii_url_keeps_document_id_and_filename() -> None:
    from urllib.parse import unquote, urlparse

    from jobs._r2common import ascii_request_url
    from jobs.monthly.tdnet_monthly_r2 import dest_filename

    raw = "https://www.semitec.co.jp/uploads/2027年3月期-第2四半期決算説明会.pdf"
    wire = ascii_request_url(raw)
    title = "決算説明会 2027年3月期 第2四半期決算説明会資料"
    assert mod.document_id("66260", title, raw) == mod.document_id("66260", title, wire)
    doc_id = mod.document_id("66260", title, raw)
    assert doc_id.isascii() and doc_id.isalnum()
    assert unquote(urlparse(wire).path) == urlparse(raw).path
    name = dest_filename("2026-11-12 15:00:00", "66260", "セミテック", title)
    assert "セミテック" in name and "年" in name
    assert name.endswith(".pdf")
    assert not any(ch in name for ch in '\\/:*?"<>|')


def test_run_saves_pdfs_whose_urls_contain_non_ascii(tmp_path: Path) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import quote, urlsplit

    from jobs._r2common import ascii_request_url

    seen: list[str] = []
    page_box = {"html": b""}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            seen.append(self.path)
            path = self.path.split("?", 1)[0]
            if path == "/ir":
                body, ctype = page_box["html"], "text/html; charset=utf-8"
            elif path.endswith(".pdf"):
                body, ctype = b"%PDF-1.4\n" + path.encode("ascii") + b"\n", "application/pdf"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    page = f"""
    <html><body>
    <h2>決算説明会</h2>
    <ul>
    <li><a href="{base}/uploads/2027年3月期-第2四半期決算説明会.pdf">2027年3月期 第2四半期決算説明会資料</a></li>
    <li><a href="{base}/uploads/2026%E5%B9%B4年 決算.pdf">2026年3月期 決算説明会資料</a></li>
    </ul>
    </body></html>
    """
    page_box["html"] = page.encode("utf-8")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = tmp_path / "pages.json"
    config.write_text(
        json.dumps(
            {"issuers": [{"code": "6626", "name": "セミテック", "index_url": f"{base}/ir"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        out = io.StringIO()
        with redirect_stdout(out):
            rc = mod.run(
                tmp_path / "briefing",
                config,
                only=["6626"],
                read_date=lambda data: _at(2026, 11, 12, 15, 0, 0),
                now=NOW,
            )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    text = out.getvalue()
    assert rc == 0, text
    assert "6626 listed=2 saved=2 skipped=0 old=0 failed=0" in text
    rows = _rows()
    assert len(rows) == 2
    assert {row.code for row in rows} == {"66260"}
    assert any("2027年3月期-第2四半期決算説明会.pdf" in row.url for row in rows)
    assert any("%E5%B9%B4" in row.url and "年" in row.url for row in rows)
    assert all(row.document_id.isascii() and row.document_id.isalnum() for row in rows)
    for row in rows:
        path = tmp_path / "briefing" / row.rel_path
        assert path.is_file()
        assert path.read_bytes().startswith(b"%PDF-1.4\n")
        assert "6626" in path.name and "セミテック" in path.name and "年" in path.name
    pdf_paths = [item for item in seen if item.split("?", 1)[0].endswith(".pdf")]
    assert len(pdf_paths) == 2
    for item in pdf_paths:
        item.encode("ascii")
        assert "%25" not in item
    mixed = f"{base}/uploads/2026%E5%B9%B4年 決算.pdf"
    mixed_path = urlsplit(ascii_request_url(mixed)).path
    assert mixed_path in pdf_paths
    assert mixed_path == quote("/uploads/2026%E5%B9%B4年 決算.pdf", safe="/%")
    assert "%E5%B9%B4%E5%B9%B4" in mixed_path and "%20" in mixed_path


def _pdf_with_info(*, mod_date: str | None = None, created: str | None = None) -> bytes:
    info = []
    if created is not None:
        info.append(f"/CreationDate ({created})")
    if mod_date is not None:
        info.append(f"/ModDate ({mod_date})")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>",
        ("<< " + " ".join(info) + " >>").encode(),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 4 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def test_pdf_date_string_becomes_jst() -> None:
    assert mod.parse_pdf_date("D:20261110061810Z") == _at(2026, 11, 10, 15, 18, 10)
    assert mod.parse_pdf_date("D:20260512144728+09'00'") == _at(2026, 5, 12, 14, 47, 28)
    assert mod.parse_pdf_date("D:20260512014728-04'00'") == _at(2026, 5, 12, 14, 47, 28)
    assert mod.parse_pdf_date("D:20260512") == _at(2026, 5, 12)
    assert mod.parse_pdf_date("D:20261399") is None
    assert mod.parse_pdf_date("") is None
    assert mod.parse_pdf_date("D:19900101000000+09'00'") == _at(1990, 1, 1)
    assert mod.parse_pdf_date("D:19891231235959+09'00'") is None
    assert mod.parse_pdf_date("D:051110091353+09'00'") is None
    assert mod.parse_pdf_date("D:20260512144728+24'00'") is None
    assert mod.parse_pdf_date("D:20260512144728+99'00'") is None
    assert mod.parse_pdf_date("D:99991231235959Z") is None
    assert mod.parse_pdf_date("D:00010101000000-12'00'") is None
    assert mod.parse_pdf_date("D:19900101000000+14'00'") is None


def test_pdf_date_falls_back_when_moddate_year_is_impossible() -> None:
    created = "D:20231109134847+09'00'"
    broken = "D:051110091353+09'00'"
    assert mod.pdf_date(_pdf_with_info(mod_date=broken, created=created)) == _at(2023, 11, 9, 13, 48, 47)
    assert mod.pdf_date(_pdf_with_info(mod_date=broken, created="D:19800101000000+09'00'")) is None
    assert mod.pdf_date(_pdf_with_info(mod_date=broken)) is None


def test_run_saves_and_indexes_then_skips(tmp_path: Path) -> None:
    dates = {"Presentation%20Q1": _at(2026, 11, 10, 15, 18, 10), "FY2026": _at(2099, 1, 1)}
    rc, gets, out = _run(tmp_path, dates=dates)
    assert rc == 0
    assert "listed=5 saved=5 skipped=0 old=0 failed=0" in out
    rows = {row.title: row for row in _rows()}
    assert len(rows) == 5
    deck = rows["2027年6月期 第1四半期 決算説明資料"]
    assert deck.code == "67280"
    assert deck.company_name == "アルバック"
    assert deck.pubdate == "2026-11-10 15:18:10"
    assert deck.rel_path == "6728/20261110_6728_アルバック_2027年6月期 第1四半期 決算説明資料.pdf"
    body = (tmp_path / "briefing" / deck.rel_path).read_bytes()
    assert body == _pdf(deck.url)
    assert deck.sha256 == hashlib.sha256(body).hexdigest()
    assert deck.size == len(body)
    assert rows["2026年6月期 決算説明資料"].pubdate == "2026-11-10 18:00:00"
    assert rows["2026年6月期 質疑応答サマリー"].pubdate == "2026-11-10 18:00:00"

    rc, gets, out = _run(tmp_path, dates=dates)
    assert rc == 0
    assert gets == [INDEX_URL]
    assert "listed=5 saved=0 skipped=5 old=0 failed=0" in out


def test_limit_takes_new_ones_from_the_top(tmp_path: Path) -> None:
    rc, _gets, out = _run(tmp_path, limit=2)
    assert rc == 0
    assert "saved=2" in out
    assert [row.title for row in _rows()] == [
        "2027年6月期 第1四半期 ノーツ付き決算説明資料",
        "2027年6月期 第1四半期 決算説明資料",
    ]
    rc, _gets, out = _run(tmp_path, limit=2)
    assert "saved=2 skipped=2" in out
    assert len(_rows()) == 4


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    rc, gets, out = _run(tmp_path, dry_run=True)
    assert rc == 0
    assert gets == [INDEX_URL]
    assert out.count("would save 6728") == 5
    assert _rows() == []
    assert not (tmp_path / "briefing").exists()


def test_non_pdf_body_fails_without_a_row(tmp_path: Path) -> None:
    def fake_get(url: str) -> bytes:
        return PAGE.encode("utf-8") if url == INDEX_URL else b"<html>404</html>"

    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            tmp_path / "briefing", _config(tmp_path),
            get=fake_get, read_date=lambda data: None, now=NOW, limit=1,
        )
    assert rc == 1
    assert "not a PDF" in out.getvalue()
    assert _rows() == []


def test_only_rejects_codes_outside_the_config(tmp_path: Path) -> None:
    rc, gets, _out = _run(tmp_path, only=["7203"])
    assert rc == 2
    assert gets == []


def test_shipped_config_loads() -> None:
    issuers = mod.load_registry(ROOT / "config" / "market" / "briefing_pages.json")
    codes = [issuer.code for issuer in issuers]
    assert "6728" in codes
    assert codes == sorted(codes)
    ns_tool = next(issuer for issuer in issuers if issuer.code == "6157")
    assert ns_tool.link_re == "^説明会資料$|決算概要$"
    samco = next(issuer for issuer in issuers if issuer.code == "6387")
    assert samco.ignore_cover
    assert sum(issuer.ignore_cover for issuer in issuers) == 1
    ana = next(issuer for issuer in issuers if issuer.code == "9202")
    assert ana.index_urls == ("https://www.ana.co.jp/group/investors/irdata/supplement/",)
    assert ana.link_re == "^解説$"
    aisin = next(issuer for issuer in issuers if issuer.code == "7259")
    assert aisin.index_urls == ("https://www.aisin.com/jp/investors/settlement/",)
    yamaha = next(issuer for issuer in issuers if issuer.code == "7272")
    assert yamaha.index_urls == ("https://global.yamaha-motor.com/jp/ir/library/report/",)
    inabata = next(issuer for issuer in issuers if issuer.code == "8098")
    assert inabata.index_urls == ("https://www.inabata.co.jp/investor/library/presentation/",)
    tokyo_gas = next(issuer for issuer in issuers if issuer.code == "9531")
    assert tokyo_gas.index_urls == ("https://www.tokyo-gas.co.jp/IR/library/document_j.html",)
    ngk = next(issuer for issuer in issuers if issuer.code == "5333")
    assert ngk.index_urls == (
        "https://www.ngk.co.jp/ir/library/graph/",
        "https://www.ngk.co.jp/ir/",
    )
    nintendo = next(issuer for issuer in issuers if issuer.code == "7974")
    assert nintendo.index_urls == ("https://www.nintendo.co.jp/ir/index.html",)
    assert "4114" in codes
    assert "6146" in codes


def test_link_text_drops_size_and_format_notes() -> None:
    cases = {
        "プレゼンテーション資料(1.7MB)": "プレゼンテーション資料",
        "質疑応答[PDF: 548KB]": "質疑応答",
        "決算説明資料(第2四半期)(PDF 4,887KB)": "決算説明資料(第2四半期)",
        "要旨(Q&A) (486 KB) pdf": "要旨(Q&A)",
        "Q&A (PDF形式)": "Q&A",
        "【一括版】プレゼンテーション資料(6.10MB/106ページ)": "【一括版】プレゼンテーション資料",
        "2026年度第1四半期決算プレゼンテーション資料PDF": "2026年度第1四半期決算プレゼンテーション資料",
        "(591KB)(新しいウィンドウで開きます)": "",
        "ノーツ付き決算説明資料(新中長期経営計画)": "ノーツ付き決算説明資料(新中長期経営計画)",
    }
    for raw, want in cases.items():
        assert mod.clean_link_text(raw) == want, raw


def test_size_change_keeps_the_document_id() -> None:
    page = '<h2>2027年3月期 第2四半期</h2><a href="/a/q2.pdf">説明資料(%s)</a>'
    before = mod.parse_deck_links(page % "1.54MB", INDEX_URL, "63670")
    after = mod.parse_deck_links(page % "1.60MB", INDEX_URL, "63670")
    assert before[0].title == "2027年3月期 第2四半期 説明資料"
    assert before[0].document_id == after[0].document_id


def test_link_re_takes_texts_without_a_kind_word() -> None:
    page = (
        "<h2>2026年度</h2>"
        '<a href="/a/pre.pdf">プレゼンテーション:2027年3月期 第2四半期 連結決算の概要 (PDF形式)</a>'
        '<a href="/a/digital.pdf">プレゼンテーション:Hitachi Digital Presentation (PDF形式)</a>'
        '<a href="/a/tanshin.pdf">決算短信 (PDF形式)</a>'
        '<a href="/a/qa.pdf">決算説明会 Q&amp;A (PDF形式)</a>'
    )
    assert [link.title for link in mod.parse_deck_links(page, INDEX_URL, "65010")] == ["2026年度 決算説明会 Q&A"]
    links = mod.parse_deck_links(page, INDEX_URL, "65010", "^プレゼンテーション:.*決算")
    assert [link.title for link in links] == [
        "2026年度 プレゼンテーション:2027年3月期 第2四半期 連結決算の概要",
        "2026年度 決算説明会 Q&A",
    ]


def test_ana_table_keeps_kaisetsu_only_when_link_re_asks() -> None:
    page = """
    <h2>2027年3月期</h2>
    <table>
    <tr>
    <th>第2四半期<br>決算説明会</th>
    <td><a href="/ir/2027_2q_setsumei.pdf">決算説明会資料<br>（1,227KB）</a></td>
    <td><a href="/ir/2027_2q_kaisetsu.pdf">解説<br>（1,209KB）</a></td>
    <td><a href="/ir/2027_2q_qa.pdf">Q＆A<svg><title>icon</title></svg></a></td>
    <td><a href="https://www.youtube.com/watch?v=abc">動画</a></td>
    </tr>
    <tr>
    <th>第1四半期<br>決算説明会</th>
    <td><a href="/ir/2027_1q_setsumei.pdf">決算説明会資料<br>（800KB）</a></td>
    <td><a href="/ir/2027_1q_kaisetsu.pdf">解説<br>（700KB）</a></td>
    <td><a href="/ir/2027_1q_qa.pdf">Q＆A</a></td>
    </tr>
    <tr>
    <th>価値創造ロードマップ</th>
    <td><a href="/ir/roadmap.pdf">価値創造ロードマップ<br>（500KB）</a></td>
    <td><a href="/ir/roadmap_kaisetsu.pdf">解説<br>（400KB）</a></td>
    </tr>
    </table>
    """
    base = "https://www.ana.co.jp/group/investors/irdata/supplement/"

    def shown(link_re: str = "") -> list[tuple[str, str]]:
        links = mod.parse_deck_links(page, base, "92020", link_re)
        assert len({link.document_id for link in links}) == len(links)
        return [(link.title, link.url.rsplit("/", 1)[-1]) for link in links]

    decks = [
        ("2027年3月期 決算説明会資料", "2027_2q_setsumei.pdf"),
        ("2027年3月期 Q&A", "2027_2q_qa.pdf"),
        ("2027年3月期 決算説明会資料", "2027_1q_setsumei.pdf"),
        ("2027年3月期 Q&A", "2027_1q_qa.pdf"),
    ]
    notes = [
        ("2027年3月期 解説", "2027_2q_kaisetsu.pdf"),
        ("2027年3月期 解説", "2027_1q_kaisetsu.pdf"),
        ("2027年3月期 解説", "roadmap_kaisetsu.pdf"),
    ]
    assert shown() == decks
    assert shown("^解説$") == [
        decks[0], notes[0], decks[1], decks[2], notes[1], decks[3], notes[2],
    ]


def test_bad_link_re_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"issuers": [{"code": "6501", "name": "日立", "index_url": INDEX_URL, "link_re": "("}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="bad link_re"):
        mod.load_registry(path)


def test_index_follows_redirect_and_meta_refresh(tmp_path: Path) -> None:
    year_url = "https://ir.example.com/ja/meeting/2027/index.html"
    pages = {
        INDEX_URL: ('<meta http-equiv="Refresh" content="0;URL=/ja/meeting/2027/index.html">', "https://ir.example.com/ja/meeting/index.html"),
        year_url: ('<h2>2027年3月期</h2><a href="../pdf/q2_ppt.pdf">プレゼンテーション資料 (PDF 4.08MB)</a>', year_url),
    }
    asked: list[str] = []

    def fake_page(url: str) -> tuple[bytes, str]:
        asked.append(url)
        body, final = pages[url]
        return body.encode("utf-8"), final

    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            tmp_path / "briefing", _config(tmp_path),
            get=lambda url: _pdf(url), get_page=fake_page, read_date=lambda data: None, now=NOW,
        )
    assert rc == 0
    assert asked == [INDEX_URL, year_url]
    (row,) = _rows()
    assert row.url == "https://ir.example.com/ja/meeting/pdf/q2_ppt.pdf"
    assert row.title == "2027年3月期 プレゼンテーション資料"


def test_date_falls_back_to_the_day_in_the_url(tmp_path: Path) -> None:
    page = (
        '<h2>2026年度 第1四半期</h2><a href="/pdf/260803/20260803j.pdf">決算説明会資料</a>'
        '<h2>2026年度 第2四半期</h2><a href="/pdf/20269999j.pdf">決算説明会資料</a>'
    )
    rc, _gets, _out = _run(tmp_path, page=page)
    assert rc == 0
    rows = {row.title: row.pubdate for row in _rows()}
    assert rows["2026年度 第1四半期 決算説明会資料"] == "2026-08-03 00:00:00"
    assert rows["2026年度 第2四半期 決算説明会資料"] == "2026-11-10 18:00:00"


def test_same_day_same_title_gets_its_own_file(tmp_path: Path) -> None:
    page = (
        '<h2>2027年3月期</h2>'
        '<a href="/pdf/q2_ppt.pdf">プレゼンテーション資料</a>'
        '<a href="/pdf/q1_ppt.pdf">プレゼンテーション資料</a>'
    )
    rc, _gets, _out = _run(tmp_path, page=page)
    assert rc == 0
    rows = _rows()
    assert len(rows) == 2
    assert len({row.rel_path for row in rows}) == 2
    for row in rows:
        assert (tmp_path / "briefing" / row.rel_path).read_bytes() == _pdf(row.url)


def test_hidden_and_icon_text_inside_a_link_is_not_read() -> None:
    page = (
        "<h2>2026年度 第2四半期</h2>"
        '<a href="/a/p01.pdf" aria-label="プレゼンテーション"><div><span>プレゼンテーション</span>'
        '<span aria-hidden="true">プレゼンテーション<span>x</span></span></div>'
        "<svg><title>Download プレゼンテーション</title><path d=\"M0\"/></svg></a>"
        '<a href="/a/sum.pdf"><style>.css-1{width:16px;}</style>決算説明資料<img aria-hidden="true" src="i.png">(1.2MB)</a>'
        '<div aria-hidden="true"><a href="/a/old.pdf">決算説明会資料</a></div>'
    )
    links = mod.parse_deck_links(page, INDEX_URL, "45020", "^プレゼンテーション$")
    assert [link.title for link in links] == [
        "2026年度 第2四半期 プレゼンテーション",
        "2026年度 第2四半期 決算説明資料",
        "2026年度 第2四半期 決算説明会資料",
    ]


def test_format_only_link_takes_the_label_before_it() -> None:
    page = (
        "<h2>決算発表資料</h2>"
        '<div>決算短信</div><a href="/f/earnings.pdf">PDF</a><a href="/f/earnings.html">HTML</a>'
        '<div>プレゼンテーション資料</div><a href="/f/presentation.pdf">PDF</a>'
        '<a href="/f/again.pdf">PDF</a>'
        "<p>" + "長い説明文です。" * 10 + '決算説明資料</p><a href="/f/prose.pdf">PDF</a>'
        '<div>決算説明資料</div><a href="/f/icon.pdf">(591KB)(新しいウィンドウで開きます)</a>'
    )
    links = mod.parse_deck_links(page, INDEX_URL, "60980")
    assert [(link.title, link.url.rsplit("/", 1)[-1]) for link in links] == [
        ("決算発表資料 プレゼンテーション資料", "presentation.pdf"),
    ]


def test_issuer_with_two_pages_reads_both(tmp_path: Path) -> None:
    back_url = "https://ir.example.co.jp/ja/ir/library/result_back.html"
    path = tmp_path / "two.json"
    path.write_text(
        json.dumps({"issuers": [{"code": "9983", "name": "ＦＲ", "index_url": [INDEX_URL, back_url]}]}),
        encoding="utf-8",
    )
    pages = {
        INDEX_URL: '<h2>2026年8月期</h2><a href="/a/2026.pdf">決算説明会資料</a>',
        back_url: (
            '<h2>2026年8月期</h2><a href="/a/2026.pdf">決算説明会資料</a>'
            '<h2>2025年8月期</h2><a href="/a/2025.pdf">決算説明会資料</a>'
        ),
    }

    def fake_get(url: str) -> bytes:
        return pages[url].encode("utf-8") if url in pages else _pdf(url)

    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(tmp_path / "briefing", path, get=fake_get, read_date=lambda data: None, now=NOW)
    assert rc == 0
    assert "listed=2 saved=2" in out.getvalue()
    assert [row.title for row in _rows()] == ["2025年8月期 決算説明会資料", "2026年8月期 決算説明会資料"]


EIR_URL = "https://ssl4.eir-parts.net/V4Public/EIR/8002/ja/announcement/announcement_2.js"


def _eir_item(title: str, link: str, news_type: str = "ir_material_for_fiscal_ym", kind: str = "pdf",
              date: str = "2026/11/04 00:00:00", fiscal_ym: str = "202703") -> dict:
    return {
        "date": date, "link": link, "title": title, "type": kind, "news_type": news_type,
        "fiscal_ym": fiscal_ym, "quarter": "2",
    }


def _eir_feed(items: list[dict]) -> str:
    return "\ufeffeolparts_announcement_2(\n" + json.dumps({"header": [{}], "item": items}, ensure_ascii=False) + "\n);"


EIR_ITEMS = [
    _eir_item("第2四半期 IR資料（スクリプト付）", "https://ssl4.eir-parts.net/doc/8002/ir_material_for_fiscal_ym5/217107/00.pdf"),
    _eir_item("質疑応答", "https://ssl4.eir-parts.net/doc/8002/ir_material_for_fiscal_ym5/217319/00.pdf"),
    _eir_item("IR資料_2027年3月期第2四半期", "https://ssl4.eir-parts.net/doc/8002/ir_material_for_fiscal_ym4/216973/00.pdf"),
    _eir_item("純利益", "", kind="space"),
    _eir_item("インド事業説明会資料", "https://ssl4.eir-parts.net/doc/8002/ir_material_for_fiscal_ym5/200001/00.pdf"),
    _eir_item("説明会動画 2026年11月4日", "https://www.irwebcasting.com/20261104/3/index.html", kind="url"),
    _eir_item("2027年3月期 第2四半期（中間期）決算短信〔ＩＦＲＳ〕（連結）",
              "https://ssl4.eir-parts.net/doc/8002/tdnet/2903789/00.pdf", news_type="tanshin"),
    _eir_item("決算説明資料", "https://ssl4.eir-parts.net/doc/8002/tdnet/2903790/00.pdf", news_type="press"),
    _eir_item("個人投資家向け説明会　プレゼンテーション資料",
              "https://ssl4.eir-parts.net/doc/8002/ir_material2/286209/00.pdf",
              news_type="ir_material", date="2026/09/04 00:00:00", fiscal_ym=""),
    _eir_item("2026年3月期 決算説明会資料", "https://ssl4.eir-parts.net/doc/8002/ir_material2/280000/00.pdf",
              news_type="ir_material", date="2026/05/01 00:00:00", fiscal_ym=""),
]


def test_eir_feed_takes_ir_material_pdfs_with_dates() -> None:
    assert mod.is_eir_feed(EIR_URL)
    assert not mod.is_eir_feed("https://www.marubeni.com/jp/ir/reports/year/")
    links = mod.parse_eir_feed(_eir_feed(EIR_ITEMS), "80020", "IR資料|^質疑応答$")
    assert [(link.title, link.pubdate) for link in links] == [
        ("2027年3月期 第2四半期 IR資料(スクリプト付)", "2026-11-04 00:00:00"),
        ("2027年3月期 質疑応答", "2026-11-04 00:00:00"),
        ("IR資料_2027年3月期第2四半期", "2026-11-04 00:00:00"),
        ("2026年3月期 決算説明会資料", "2026-05-01 00:00:00"),
    ]
    assert len({link.document_id for link in links}) == 4
    without = mod.parse_eir_feed(_eir_feed(EIR_ITEMS), "80020")
    assert [link.title for link in without] == ["2026年3月期 決算説明会資料"]


NS_TOOL_ITEMS = [
    _eir_item(
        "説明会資料",
        "https://ssl4.eir-parts.net/doc/6157/ir_material_for_fiscal_ym3/220042/00.pdf",
        date="2026/11/25 14:40:00",
    ),
    _eir_item(
        "決算説明会質疑応答",
        "https://ssl4.eir-parts.net/doc/6157/ir_material_for_fiscal_ym3/220207/00.pdf",
        date="2026/11/25 14:38:00",
    ),
    _eir_item(
        "2027年3月期 第2四半期決算概要",
        "https://ssl4.eir-parts.net/doc/6157/ir_material_for_fiscal_ym/216789/00.pdf",
        date="2026/10/30 16:03:00",
    ),
    _eir_item(
        "ベル企業レポート(2027年3月期第2四半期)",
        "https://ssl4.eir-parts.net/doc/6157/ir_material_for_fiscal_ym2/218019/00.pdf",
        date="2026/11/11 18:36:00",
    ),
]


def test_eir_feed_takes_setsumeikai_shiryo_and_kessan_gaiyo() -> None:
    extra = "^説明会資料$|決算概要$"
    links = mod.parse_eir_feed(_eir_feed(NS_TOOL_ITEMS), "61570", extra)
    assert [(link.title, link.pubdate) for link in links] == [
        ("2027年3月期 説明会資料", "2026-11-25 14:40:00"),
        ("2027年3月期 決算説明会質疑応答", "2026-11-25 14:38:00"),
        ("2027年3月期 第2四半期決算概要", "2026-10-30 16:03:00"),
    ]
    without = mod.parse_eir_feed(_eir_feed(NS_TOOL_ITEMS), "61570")
    assert [link.title for link in without] == ["2027年3月期 決算説明会質疑応答"]


def test_eir_issuer_saves_with_the_feed_date(tmp_path: Path) -> None:
    path = tmp_path / "eir.json"
    path.write_text(
        json.dumps({"issuers": [{"code": "8002", "name": "丸紅", "index_url": EIR_URL, "link_re": "IR資料|^質疑応答$"}]}),
        encoding="utf-8",
    )
    gets: list[str] = []

    def fake_get(url: str) -> bytes:
        gets.append(url)
        return _eir_feed(EIR_ITEMS).encode("utf-8") if url == EIR_URL else _pdf(url)

    def run_once() -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            assert mod.run(
                tmp_path / "briefing", path, get=fake_get,
                read_date=lambda data: _at(2020, 1, 1), now=NOW,
            ) == 0
        return out.getvalue()

    assert "listed=4 saved=4 skipped=0 old=0 failed=0" in run_once()
    rows = {row.title: row for row in _rows()}
    deck = rows["2027年3月期 第2四半期 IR資料(スクリプト付)"]
    assert deck.pubdate == "2026-11-04 00:00:00"
    assert deck.code == "80020"
    assert deck.rel_path == "8002/20261104_8002_丸紅_2027年3月期 第2四半期 IR資料(スクリプト付).pdf"
    assert deck.url.endswith("/ir_material_for_fiscal_ym5/217107/00.pdf")
    gets.clear()
    assert "listed=4 saved=0 skipped=4 old=0 failed=0" in run_once()
    assert gets == [EIR_URL]


def test_year_hint_reads_western_and_japanese_years() -> None:
    assert mod.year_hint("2027年6月期 第1四半期 決算説明資料", "/a.pdf") == 2027
    assert mod.year_hint("2026年度(2027年3月期) 説明資料", "/a.pdf") == 2027
    assert mod.year_hint("平成26年3月期第2四半期決算補足説明資料", "/PressRelease.pdf") == 2014
    assert mod.year_hint("令和元年度 決算説明資料", "/a.pdf") == 2019
    assert mod.year_hint("第2四半期 決算説明資料", "/pdf/261104/20261104j.pdf") == 2026
    assert mod.year_hint("第2四半期 決算説明資料", "/pdf/q2.pdf") is None
    assert mod.year_hint("FY2026 3Q Financial Results Presentation", "/a.pdf") == 2026


def test_years_ago_keeps_the_day() -> None:
    assert mod.years_ago(_at(2026, 11, 11, 9, 30), 5) == _at(2021, 11, 11)
    assert mod.years_ago(_at(2028, 2, 29), 1) == _at(2027, 2, 28)


def test_years_skips_old_ones_before_and_after_download(tmp_path: Path) -> None:
    page = (
        '<h2>2027年3月期</h2><a href="/a/new.pdf">決算説明資料</a>'
        '<h2>2020年3月期</h2><a href="/a/old_title.pdf">決算説明資料</a>'
        '<h2>平成26年3月期</h2><a href="/a/heisei.pdf">決算補足説明資料</a>'
        '<h2>第2四半期</h2><a href="/a/undated_old.pdf">決算説明資料</a>'
        '<h2>第3四半期</h2><a href="/a/undated_new.pdf">決算説明資料</a>'
    )
    dates = {"undated_old": _at(2021, 11, 9, 23, 59), "undated_new": _at(2021, 11, 10), "new.pdf": _at(2026, 5, 1)}
    rc, gets, out = _run(tmp_path, page=page, dates=dates, years=5)
    assert rc == 0
    assert "since=2021-11-10" in out
    assert "listed=5 saved=2 skipped=0 old=3 failed=0" in out
    assert "old 6728 2021-11-09 23:59:00 第2四半期 決算説明資料" in out
    assert not any("old_title" in url or "heisei" in url for url in gets)
    assert sorted(row.title for row in _rows()) == ["2027年3月期 決算説明資料", "第3四半期 決算説明資料"]


def test_years_uses_the_eir_feed_date_without_downloading(tmp_path: Path) -> None:
    path = tmp_path / "eir.json"
    path.write_text(
        json.dumps({"issuers": [{"code": "8002", "name": "丸紅", "index_url": EIR_URL}]}),
        encoding="utf-8",
    )
    items = [
        _eir_item("2027年3月期 決算説明会資料", "https://ssl4.eir-parts.net/doc/8002/ir_material2/1/00.pdf",
                  date="2026/11/04 00:00:00"),
        _eir_item("2021年3月期 決算説明会資料", "https://ssl4.eir-parts.net/doc/8002/ir_material2/2/00.pdf",
                  date="2021/05/01 00:00:00"),
    ]
    gets: list[str] = []

    def fake_get(url: str) -> bytes:
        gets.append(url)
        return _eir_feed(items).encode("utf-8") if url == EIR_URL else _pdf(url)

    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(tmp_path / "briefing", path, get=fake_get, read_date=lambda data: None, now=NOW, years=5)
    assert rc == 0
    assert "saved=1 skipped=0 old=1 failed=0" in out.getvalue()
    assert gets == [EIR_URL, "https://ssl4.eir-parts.net/doc/8002/ir_material2/1/00.pdf"]


def test_low_disk_stops_without_saving(tmp_path: Path) -> None:
    rc, gets, out = _run(tmp_path, disk_usage=lambda path: _Usage(mod.MIN_FREE_BYTES - 1))
    assert rc == 0
    assert "stopped=disk_low" in out
    assert gets == [INDEX_URL]
    assert _rows() == []


def test_unreadable_disk_counts_as_low(tmp_path: Path) -> None:
    def broken(path: Path) -> object:
        raise OSError("gone")

    assert mod.disk_is_low(tmp_path, broken)
    assert mod.disk_is_low(tmp_path, lambda path: object())
    assert not mod.disk_is_low(tmp_path, lambda path: ENOUGH)


def test_main_rejects_non_positive_years() -> None:
    assert mod.main(["--years", "0", "--dry-run"]) == 2


def test_log_mcp_can_read_the_job_log() -> None:
    import mcp.log_mcp as logs

    assert "homepage_briefing" in logs.BATCH_JOBS


def test_english_versions_are_not_taken() -> None:
    from app.market.briefing_title import is_english_version

    for title in ("第61期 2023年3月期決算説明資料(英文)", "決算説明会資料(英語版)", "決算説明資料 English"):
        assert is_english_version(title), title
    for title in ("FY2026 3Q Financial Results Presentation", "決算説明資料", "英雄の決算", None):
        assert not is_english_version(title), title
    page = (
        "<h2>2027年3月期 第2四半期</h2>"
        '<a href="/a/ja.pdf">決算説明資料</a><a href="/a/en.pdf">決算説明資料(英文)</a>'
        '<a href="/a/en2.pdf">Financial Results Presentation (English)</a>'
    )
    assert [link.url.rsplit("/", 1)[-1] for link in mod.parse_deck_links(page, INDEX_URL, "69190")] == ["ja.pdf"]
    items = [
        _eir_item("2023年3月期決算説明資料", "https://ssl4.eir-parts.net/doc/6919/ir_material2/1/00.pdf"),
        _eir_item("2023年3月期決算説明資料(英文)", "https://ssl4.eir-parts.net/doc/6919/ir_material2/2/00.pdf"),
    ]
    assert [link.url for link in mod.parse_eir_feed(_eir_feed(items), "69190")] == [items[0]["link"]]


def test_eir_drops_english_titled_twins_and_same_day_duplicates() -> None:
    def item(title: str, n: int, fiscal: str, quarter: str, kind: str = "ir_material_for_fiscal_ym") -> dict:
        it = _eir_item(title, f"https://ssl4.eir-parts.net/doc/4212/{kind}/{n}/00.pdf", news_type=kind, fiscal_ym=fiscal)
        it["quarter"] = quarter
        return it

    items = [
        item("2027年3月期第2四半期(中間期)決算説明資料", 1, "202703", "2"),
        item("2027年3月期第2四半期(中間期)決算説明資料", 2, "202703", "2", "ir_material_for_fiscal_ym4"),
        item("2025年3月期 決算説明資料", 3, "202503", "0"),
        item("Presentation of Financial Results for FYE March 2025", 4, "202503", "0"),
        item("FY2026 3Q Financial Results Presentation", 5, "202610", "3"),
    ]
    links = mod.parse_eir_feed(_eir_feed(items), "42120")
    assert [link.url.split("/")[-2] for link in links] == ["1", "3", "5"]
    assert links[2].title == "2026年10月期 FY2026 3Q Financial Results Presentation"


def test_ledger_remembers_old_ones_found_after_download(tmp_path: Path) -> None:
    page = (
        '<h2>第2四半期</h2><a href="/a/undated_old.pdf">決算説明資料</a>'
        '<h2>第3四半期</h2><a href="/a/undated_new.pdf">決算説明資料</a>'
    )
    dates = {"undated_old": _at(2021, 1, 5), "undated_new": _at(2026, 1, 5)}
    ledger = tmp_path / "logs" / "ledger.json"
    rc, gets, out = _run(tmp_path, page=page, dates=dates, years=5, ledger=ledger)
    assert rc == 0
    assert "saved=1 skipped=0 old=1 failed=0" in out
    assert any(url.endswith("undated_old.pdf") for url in gets)
    saved = json.loads(ledger.read_text(encoding="utf-8"))
    assert list(saved["old"].values()) == ["2021-01-05 00:00:00"]
    assert saved["checked"] == {}
    assert saved["dup"] == {}
    assert saved["stale"] == {}

    rc, gets, out = _run(tmp_path, page=page, dates=dates, years=5, ledger=ledger)
    assert rc == 0
    assert "saved=0 skipped=1 old=1 failed=0" in out
    assert gets == [INDEX_URL]


def test_broken_ledger_starts_empty_and_dry_run_does_not_write(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.json"
    ledger.write_text("{broken", encoding="utf-8")
    assert mod.load_ledger(ledger) == mod.Ledger()
    assert mod.load_ledger(tmp_path / "missing.json") == mod.Ledger()
    page = '<h2>第2四半期</h2><a href="/a/undated_old.pdf">決算説明資料</a>'
    rc, _gets, _out = _run(tmp_path, page=page, years=5, ledger=ledger, dry_run=True)
    assert rc == 0
    assert ledger.read_text(encoding="utf-8") == "{broken"


def test_crontab_runs_homepage_briefing_after_tanshin_and_weekly() -> None:
    lines = [
        line for line in (ROOT / "deploy" / "crontab").read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#") and "jobs/market/homepage_briefing.py" in line
    ]
    ledger = "--ledger /var/log/app/homepage_briefing_ledger.json"
    hourly = [line for line in lines if "--pending" in line]
    weekly = [line for line in lines if "--pending" not in line]
    assert len(hourly) == 2 and len(weekly) == 1
    assert [line.split(None, 5)[:5] for line in hourly] == [
        ["32", "12-22", "*", "*", "*"],
        ["2", "13-23", "*", "*", "*"],
    ]
    order = ["xbrl_statements.py", "tanshin_covers.py --days 1", "tdnet_briefing_r2.py 1",
             f"homepage_briefing.py --years 5 --pending 7 {ledger}"]
    for chain in hourly:
        assert all(step in chain for step in order)
        assert [chain.index(step) for step in order] == sorted(chain.index(step) for step in order)
    assert weekly[0].split()[4] != "*"
    assert f"deploy/cron-run.sh jobs/market/homepage_briefing.py --years 5 {ledger}" in weekly[0]


def _cover(code: str, at: datetime, has: bool | None, no: str | None = None, title: str = "決算短信") -> None:
    db = SessionLocal()
    try:
        db.add(TanshinCover(
            disclosure_no=no or f"{code}{at:%Y%m%d%H%M}", code=code, disclosed_at=at, title=title,
            source="xbrl_summary", has_material=has, checked_at=at,
        ))
        db.commit()
    finally:
        db.close()


def _deck(code: str, pubdate: str, source: str = "homepage", doc: str | None = None, visible_at: str | None = None) -> None:
    db = SessionLocal()
    try:
        db.add(BriefingDocument(
            source=source, document_id=doc or f"{source}{code}{pubdate[:10]}", code=code, company_name="x",
            pubdate=pubdate, title="決算説明資料", rel_path="x.pdf", url=None, sha256="x", size=1,
            status="saved", storage="local", saved_at=NOW, visible_at=visible_at,
        ))
        db.commit()
    finally:
        db.close()


def _issuers(*codes: str) -> list:
    return [mod.Issuer(code=c, name=c, index_urls=(f"https://ir.example.co.jp/{c}.html",)) for c in codes]


def test_pending_takes_companies_with_a_recent_tanshin_even_after_a_deck() -> None:
    _cover("67280", _at(2026, 11, 10, 15, 30), True)
    _cover("80010", _at(2026, 11, 9, 15, 0), True)
    _deck("80010", "2026-11-09 14:50:00")
    _cover("80310", _at(2026, 11, 4, 15, 0), False)
    _cover("80530", _at(2026, 10, 1, 15, 0), True)
    _cover("80580", _at(2026, 11, 8, 15, 0), None)
    _cover("80580", _at(2026, 8, 3, 15, 0), True)
    _deck("80580", "2026-08-03 15:00:00")
    issuers = _issuers("6728", "8001", "8031", "8053", "8058", "9999")
    got = mod.pending_issuers(issuers, NOW, 7, {})
    assert [i.code for i in got] == ["6728", "8001", "8058"]


def test_pending_ignores_cover_without_material_only_when_configured() -> None:
    _cover("63870", _at(2026, 11, 10, 15, 30), False)
    _cover("80310", _at(2026, 11, 10, 15, 30), False)
    issuers = [*_issuers("8031"), mod.Issuer(code="6387", name="サムコ", index_urls=(INDEX_URL,), ignore_cover=True)]
    assert [i.code for i in mod.pending_issuers(issuers, NOW, 7, {})] == ["6387"]
    _deck("63870", "2026-11-10 00:00:00")
    assert [i.code for i in mod.pending_issuers(issuers, NOW, 7, {})] == ["6387"]


def test_ignore_cover_must_be_a_bool(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"issuers": [{"code": "6387", "name": "サムコ", "index_url": INDEX_URL, "ignore_cover": "yes"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="ignore_cover"):
        mod.load_registry(path)


def test_pending_checks_right_after_the_tanshin_then_once_a_day() -> None:
    _cover("67280", _at(2026, 11, 10, 15, 30), True)
    issuers = _issuers("6728")
    assert mod.pending_issuers(issuers, NOW, 7, {"67280": "2026-11-10 12:00:00"})
    assert not mod.pending_issuers(issuers, NOW, 7, {"67280": "2026-11-10 16:00:00"})
    later = _at(2026, 11, 11, 13, 0)
    assert mod.pending_issuers(issuers, later, 7, {"67280": "2026-11-10 16:00:00"})
    assert not mod.pending_issuers(issuers, _at(2026, 11, 18, 13, 0), 7, {})


def test_pending_run_only_visits_pending_issuers_and_records_the_check(tmp_path: Path) -> None:
    path = tmp_path / "two.json"
    other = "https://ir.example.co.jp/other.html"
    path.write_text(
        json.dumps({"issuers": [
            {"code": "6728", "name": "アルバック", "index_url": INDEX_URL},
            {"code": "8001", "name": "伊藤忠", "index_url": other},
        ]}),
        encoding="utf-8",
    )
    _cover("67280", _at(2026, 11, 10, 15, 30), True)
    ledger = tmp_path / "ledger.json"
    gets: list[str] = []

    def fake_get(url: str) -> bytes:
        gets.append(url)
        return PAGE.encode("utf-8") if url == INDEX_URL else _pdf(url)

    def run_once(now: datetime) -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            assert mod.run(
                tmp_path / "briefing", path, get=fake_get, read_date=lambda data: _at(2026, 11, 10, 15, 18),
                now=now, pending=7, ledger=ledger, limit=1,
            ) == 0
        return out.getvalue()

    out = run_once(NOW)
    assert "homepage_briefing pending=1 6728" in out
    assert other not in gets
    assert json.loads(ledger.read_text(encoding="utf-8"))["checked"] == {"67280": "2026-11-10 18:00:00"}
    gets.clear()
    out = run_once(_at(2026, 11, 10, 19, 0))
    assert "homepage_briefing pending=0" in out
    assert gets == []
    assert "missing=" not in out


def test_pending_without_covers_hits_nothing(tmp_path: Path) -> None:
    rc, gets, out = _run(tmp_path, pending=7)
    assert rc == 0
    assert gets == []
    assert "pending=0" in out


def test_full_run_lists_missing_companies(tmp_path: Path) -> None:
    _cover("12340", _at(2026, 11, 9, 15, 0), True, title="2027年3月期 第2四半期決算短信")
    _cover("23450", _at(2026, 11, 9, 15, 0), True)
    _deck("23450", "2026-11-09 15:00:00", source="tdnet")
    _cover("34560", _at(2026, 11, 9, 15, 0), False)
    _cover("45670", _at(2026, 10, 1, 15, 0), True)
    _cover("67280", _at(2026, 11, 9, 15, 0), True)
    rc, _gets, out = _run(tmp_path)
    assert rc == 0
    assert "missing 12340 2026-11-09 15:00:00 2027年3月期 第2四半期決算短信" in out
    assert "homepage_briefing missing=1" in out
    rc, _gets, out = _run(tmp_path, only=["6728"])
    assert "missing=" not in out


def test_same_content_is_not_saved_twice(tmp_path: Path) -> None:
    page = (
        "<h2>2026年3月期 第1四半期</h2>"
        '<a href="/a/ir.pdf">決算説明会資料</a>'
        '<a href="/a/presentation.pdf">プレゼンテーション資料</a>'
        '<a href="/a/tdnet_copy.pdf">決算説明資料</a>'
        '<a href="/a/qa.pdf">質疑応答</a>'
    )
    body = {"ir.pdf": b"%PDF same deck", "presentation.pdf": b"%PDF same deck",
            "tdnet_copy.pdf": b"%PDF tdnet deck", "qa.pdf": b"%PDF qa"}
    _deck("67280", "2026-08-01 15:00:00", source="tdnet", doc="081220260801000001")
    db = SessionLocal()
    try:
        row = db.get(BriefingDocument, ("tdnet", "081220260801000001"))
        row.sha256 = hashlib.sha256(b"%PDF tdnet deck").hexdigest()
        db.commit()
    finally:
        db.close()
    ledger = tmp_path / "ledger.json"
    gets: list[str] = []

    def fake_get(url: str) -> bytes:
        gets.append(url)
        if url == INDEX_URL:
            return page.encode("utf-8")
        return body[url.rsplit("/", 1)[-1]]

    def run_once() -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            assert mod.run(
                tmp_path / "briefing", _config(tmp_path), get=fake_get, read_date=lambda data: None,
                now=NOW, ledger=ledger,
            ) == 0
        return out.getvalue()

    out = run_once()
    assert "listed=4 saved=2 skipped=0 old=0 failed=0 dup=2" in out
    assert "same=081220260801000001" in out
    titles = sorted(row.title for row in _rows() if row.source == "homepage")
    assert titles == ["2026年3月期 第1四半期 決算説明会資料", "2026年3月期 第1四半期 質疑応答"]
    assert len(json.loads(ledger.read_text(encoding="utf-8"))["dup"]) == 2
    gets.clear()
    out = run_once()
    assert "saved=0 skipped=2 old=0 failed=0 dup=2" in out
    assert gets == [INDEX_URL]


def test_stale_takes_configured_companies_without_a_deck_after_30_days() -> None:
    _cover("67280", _at(2026, 10, 1, 15, 0), True)
    _cover("80010", _at(2026, 10, 1, 15, 0), True)
    _deck("80010", "2026-10-20 00:00:00")
    _cover("80310", _at(2026, 10, 1, 15, 0), True)
    _deck("80310", "2026-10-01 15:00:00", source="tdnet")
    _cover("80530", _at(2026, 10, 20, 15, 0), True)
    _cover("80580", _at(2026, 10, 1, 15, 0), False)
    _cover("12340", _at(2026, 10, 1, 15, 0), True)
    _cover("94340", _at(2026, 6, 1, 15, 0), True)
    issuers = _issuers("6728", "8001", "8031", "8053", "8058", "9434")
    assert [code for code, _at_, _title in mod.stale_companies(issuers, NOW)] == ["67280"]


def test_stale_counts_a_deck_made_days_before_the_tanshin_by_its_visible_time() -> None:
    at = _at(2026, 10, 1, 13, 30)
    _cover("40930", at, True)
    _deck("40930", "2026-09-28 10:01:41", visible_at="2026-10-01 13:30:00")
    _cover("67280", at, True)
    _deck("67280", "2026-09-28 10:01:41")
    issuers = _issuers("4093", "6728")
    assert [code for code, _at_, _title in mod.stale_companies(issuers, NOW)] == ["67280"]


def test_known_broken_response_is_skipped_but_other_non_pdfs_fail(tmp_path: Path) -> None:
    page = '<a href="gone.pdf">2027年3月期 決算説明資料</a><a href="other.pdf">2027年3月期 第1四半期 決算説明資料</a>'
    missing = b"<html>not found</html>"
    links = mod.parse_deck_links(page, INDEX_URL, "67280")
    gone = next(link for link in links if link.url.endswith("gone.pdf"))
    broken = frozenset({(gone.document_id, hashlib.sha256(missing).hexdigest())})

    def get(url: str) -> bytes:
        return page.encode() if url == INDEX_URL else missing

    counts = mod.fetch_issuer(
        mod.Issuer("6728", "x", (INDEX_URL,)), tmp_path, get=get, get_page=lambda url: (get(url), url),
        read_date=lambda data: None, now=NOW, limit=None, dry_run=False, broken=broken,
        disk_usage=lambda path: _Usage(mod.MIN_FREE_BYTES + 1),
    )
    assert (counts.known_broken, counts.failed, counts.saved) == (1, 1, 0)
    changed = frozenset({(gone.document_id, hashlib.sha256(b"<html>moved</html>").hexdigest())})
    counts = mod.fetch_issuer(
        mod.Issuer("6728", "x", (INDEX_URL,)), tmp_path, get=get, get_page=lambda url: (get(url), url),
        read_date=lambda data: None, now=NOW, limit=None, dry_run=False, broken=changed,
        disk_usage=lambda path: _Usage(mod.MIN_FREE_BYTES + 1),
    )
    assert (counts.known_broken, counts.failed) == (0, 2)


def test_stale_alerts_once_per_tanshin(tmp_path: Path) -> None:
    _cover("67280", _at(2026, 10, 1, 15, 0), True, title="2027年6月期 第1四半期決算短信")
    ledger = tmp_path / "ledger.json"
    page = "<h2>x</h2>"
    rc, _gets, out = _run(tmp_path, page=page, ledger=ledger)
    assert rc == 0
    assert "stale 67280 2026-10-01 15:00:00 new 2027年6月期 第1四半期決算短信" in out
    assert "homepage_briefing stale_new=1 stale_known=0" in out
    assert json.loads(ledger.read_text(encoding="utf-8"))["stale"] == {"67280": "2026-10-01 15:00:00"}
    rc, _gets, out = _run(tmp_path, page=page, ledger=ledger)
    assert "stale 67280 2026-10-01 15:00:00 known" in out
    assert "homepage_briefing stale_new=0 stale_known=1" in out
    _deck("67280", "2026-10-25 00:00:00")
    rc, _gets, out = _run(tmp_path, page=page, ledger=ledger)
    assert "homepage_briefing stale_new=0 stale_known=0" in out
    assert json.loads(ledger.read_text(encoding="utf-8"))["stale"] == {}
    rc, _gets, out = _run(tmp_path, page=page, ledger=ledger, pending=7)
    assert "stale_new" not in out


DECK_PAGE = '<html><body><h2>2027年6月期 第1四半期</h2><ul>{}</ul></body></html>'


def _deck_page(*links: tuple[str, str]) -> str:
    return DECK_PAGE.format("".join(f'<li><a href="/ir/{name}">{text}</a></li>' for name, text in links))


def _flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: str, bodies: dict[str, bytes], seen: datetime) -> str:
    monkeypatch.setattr(mod, "seen_now", lambda: seen)

    def fake_get(url: str) -> bytes:
        if url == INDEX_URL:
            return page.encode("utf-8")
        return bodies[url.rsplit("/", 1)[-1]]

    out = io.StringIO()
    with redirect_stdout(out):
        assert mod.run(
            tmp_path / "briefing", _config(tmp_path), get=fake_get,
            read_date=lambda data: _at(2026, 11, 10, 11, 49, 21), now=seen,
        ) == 0
    return out.getvalue()


def _visible() -> list[tuple[str, str, str | None]]:
    return [(row.title, row.sha256[:8], row.visible_at) for row in _rows()]


def test_visible_at_follows_each_update_pattern(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cover("67280", _at(2026, 11, 10, 15, 30), True)
    v1 = _pdf("v1")
    first = _deck_page(("deck.pdf", "決算説明資料"))
    _flow(tmp_path, monkeypatch, first, {"deck.pdf": v1}, _at(2026, 11, 10, 16, 5))
    sha1 = hashlib.sha256(v1).hexdigest()[:8]
    assert _visible() == [("2027年6月期 第1四半期 決算説明資料", sha1, "2026-11-10 16:05:00")]

    out = _flow(tmp_path, monkeypatch, first, {"deck.pdf": _pdf("v2")}, _at(2026, 11, 11, 16, 5))
    assert "skipped=1" in out
    assert _visible() == [("2027年6月期 第1四半期 決算説明資料", sha1, "2026-11-10 16:05:00")]

    renamed = _deck_page(("deck_2.pdf", "決算説明資料"))
    out = _flow(tmp_path, monkeypatch, renamed, {"deck_2.pdf": v1}, _at(2026, 11, 12, 16, 5))
    assert "dup " in out
    assert len(_rows()) == 1

    v3 = _pdf("v3")
    correction = _deck_page(("deck_fix.pdf", "決算説明資料（訂正版）"))
    _flow(tmp_path, monkeypatch, correction, {"deck_fix.pdf": v3}, _at(2026, 11, 13, 9, 0))
    assert len(_rows()) == 1

    revised = _deck_page(("deck_rev.pdf", "決算説明資料（改訂版）"))
    _flow(tmp_path, monkeypatch, revised, {"deck_rev.pdf": v3}, _at(2026, 11, 13, 10, 0))
    assert _visible() == [
        ("2027年6月期 第1四半期 決算説明資料", sha1, "2026-11-10 16:05:00"),
        ("2027年6月期 第1四半期 決算説明資料(改訂版)", hashlib.sha256(v3).hexdigest()[:8], "2026-11-13 10:00:00"),
    ]

    _flow(tmp_path, monkeypatch, _deck_page(), {}, _at(2026, 11, 14, 9, 0))
    assert len(_rows()) == 2


def test_backfill_takes_the_tanshin_time_not_the_file_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cover("67280", _at(2026, 11, 10, 15, 30), True)
    page = _deck_page(("deck.pdf", "決算説明資料"))
    _flow(tmp_path, monkeypatch, page, {"deck.pdf": _pdf("v1")}, _at(2027, 1, 20, 22, 25))
    [row] = _rows()
    assert (row.pubdate, row.visible_at) == ("2026-11-10 11:49:21", "2026-11-10 15:30:00")


def test_backfill_reports_a_far_floor_and_honours_exceptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cover("67280", _at(2026, 11, 13, 15, 30), True)
    page = _deck_page(("deck.pdf", "決算説明資料"))
    out = _flow(tmp_path, monkeypatch, page, {"deck.pdf": _pdf("v1")}, _at(2027, 1, 20, 22, 25))
    [row] = _rows()
    assert row.visible_at == "2026-11-13 15:30:00"
    assert f"far_floor 6728 {row.document_id} 2026-11-10 11:49:21 -> 2026-11-13 15:30:00" in out
    assert "stopped=done listed=1 saved=1 skipped=0 old=0 failed=0 dup=0 far_floor=1" in out

    db = SessionLocal()
    db.query(BriefingDocument).delete()
    db.commit()
    db.close()
    monkeypatch.setattr(mod, "load_exceptions", lambda: frozenset({(row.document_id, "2026-11-10 11:49:21")}))
    (tmp_path / "again").mkdir()
    out = _flow(tmp_path / "again", monkeypatch, page, {"deck.pdf": _pdf("v1")}, _at(2027, 1, 20, 22, 25))
    [row] = _rows()
    assert row.visible_at == "2026-11-10 11:49:21"


def test_required_label_narrows_default_and_extra_on_mixed_pages() -> None:
    html = """
    <a href="a.pdf">2027年3月期 決算説明会資料</a>
    <a href="b.pdf">株主総会説明資料</a>
    <a href="c.pdf">2027年3月期 中間個人投資家向け会社説明会資料</a>
    <a href="d.pdf">決算概要の訂正</a>
    <a href="e.pdf">決算概要</a>
    <a href="f.pdf">中期経営計画説明資料</a>
    """
    links = mod.parse_deck_links(html, INDEX_URL, "46890", "概要", "決算|中間")
    assert [link.title for link in links] == ["2027年3月期 決算説明会資料", "決算概要"]
    assert len(mod.parse_deck_links(html, INDEX_URL, "46890", "概要")) > len(links)


def test_eir_url_must_be_configured_direct_issuer_pdf() -> None:
    assert mod.is_eir_feed("https://ssl4.eir-parts.net/V4Public/eir/285A/ja/announcement/announcement_0.js")
    url = "https://www.todakogyo.co.jp/ir/img/presentation_JP_20261202.pdf"
    items = [_eir_item("上期決算 事業報告会資料", u, kind="url") for u in (
        url, url.replace("https:", "http:"), url.replace(".jp/", ".jp.example/"), url + ".html",
    )]
    items.append(_eir_item("決算説明資料", url, kind="url", news_type="press"))
    feed = _eir_feed(items)
    assert not mod.parse_eir_feed(feed, "41000", "決算 事業報告")
    links = mod.parse_eir_feed(feed, "41000", "決算 事業報告", url_host="www.todakogyo.co.jp", require_re="決算")
    assert [link.url for link in links] == [url]
    assert not mod.parse_eir_feed(feed, "41000", "決算 事業報告", url_host="www.todakogyo.co.jp", require_re="通期")


def test_irpocket_limits_issuer_language_file_and_publication_time() -> None:
    url = "//pdf.irpocket.com/C3858/x/y.pdf"
    item = {"title": "第2四半期 決算説明資料", "term_name": "2027年3月期",
            "published": "2026-11-13 16:30:00", "icon": "pdf", "link": url}
    items = [item, dict(item, link=url.replace("3858", "3859")), dict(item, icon="url"),
             dict(item, link="https://example.org/C3858/a.pdf"), dict(item, published="未定"),
             dict(item, title="英語版 決算説明資料"), dict(item, title="決算短信"),
             dict(item, title="決算説明資料", published="2026-11-15", link=url.replace("y.pdf", "z.pdf"))]
    feed = "window.ir20handler(" + json.dumps({"item": items}) + ");"
    links = mod.parse_irpocket(feed, "38580")
    assert [(d.title, d.pubdate) for d in links] == [
        ("2027年3月期 第2四半期 決算説明資料", "2026-11-13 16:30:00"),
        ("2027年3月期 決算説明資料", "2026-11-15 00:00:00"),
    ]
    assert links[0].url == "https:" + url
    with pytest.raises(ValueError):
        mod.parse_irpocket("unrelated()", "38580")


def test_softbank_uses_japanese_presentation_for_current_fiscal_year() -> None:
    from urllib.error import HTTPError

    path = "/corp/set/data/ir/documents/presentations/fy2026/results/pdf/sbkk_earnings_presentation_20261109.pdf"
    tsv = ("説明行\nfiscal_Year\tquarter\tresult_title\tresult_date\tresult_pdf4\n"
           f"2026\tq2\t第2四半期 決算説明会\t20261109\t{path}?202611_01\n"
           f"2026\tq1\t決算説明会\t20261109\t{path}\n"
           f"2026\tq2\t決算説明会\t20261109\thttps://example.org{path}\n")

    def get(url: str) -> bytes:
        if url.endswith("/fy2026/fy2026_q2.tsv"):
            return tsv.encode()
        raise HTTPError(url, 404, "not published", {}, None)

    html = '<div class="js-ir-data" data-file="fy2026" data-lang="ja"></div>'
    links = mod.softbank_links(html, get, "94340")
    assert len(links) == 1
    assert links[0].url == "https://www.softbank.jp" + path + "?202611_01"
    assert links[0].pubdate == "2026-11-09 00:00:00"

    def unavailable(url: str) -> bytes:
        raise HTTPError(url, 503, "busy", {}, None)

    with pytest.raises(HTTPError):
        mod.softbank_links(html, unavailable, "94340")


def _registered(code: str) -> mod.Issuer:
    return next(i for i in mod.load_registry(mod.DEFAULT_CONFIG) if i.code == code)


def _deck_links(html: str, url: str, issuer: mod.Issuer) -> list[mod.DeckLink]:
    return mod.parse_deck_links(html, url, issuer.code + "0", issuer.link_re, issuer.require_re,
                                pdf_url_re=issuer.pdf_url_re, path_title_re=issuer.path_title_re,
                                path_title=issuer.path_title)


def test_mec_size_only_link_and_tokyu_reit_query_come_from_registry() -> None:
    html = """
    <a href="/ir/library/2027/2Q/IRpresentation_2026_2.pdf">(2004.3KB)</a>
    <a href="/ir/library/2027/2Q/IRpresentation_2026_2_en.pdf">(1322.4KB)</a>
    <a href="/ir/library/2027/2Q/databook_2026_2.pdf">(9280KB)</a>
    """
    mec = _registered("8802")
    url = "https://www.mec.co.jp/ir/library/"
    assert [a.title for a in _deck_links(html, url, mec)] == ["2027年3月期 第2四半期 決算説明資料"]
    assert not _deck_links(html, INDEX_URL, mec)
    assert not mod.parse_deck_links(html, url, "88020")
    reit = _registered("8957")
    anchor = '<a href="/file/index?type=22&amp;id=46&amp;file=.pdf">2026年7月期 決算説明資料</a>'
    assert len(_deck_links(anchor, "https://www.tokyu-reit.co.jp/", reit)) == 1
    assert not _deck_links(anchor, INDEX_URL, reit)
    assert not mod.parse_deck_links(anchor, "https://www.tokyu-reit.co.jp/", "89570")


@pytest.mark.parametrize("item", [
    {"path_title_re": "x"},
    {"path_title": "x"},
    {"pdf_url_re": "("},
    {"eir_press_re": "("},
    {"follow_re": "("},
    {"title_before_link": "yes"},
])
def test_registry_rejects_half_or_broken_site_rules(tmp_path: Path, item: dict) -> None:
    path = tmp_path / "pages.json"
    path.write_text(json.dumps({"issuers": [dict({"code": "8802", "name": "x", "index_url": INDEX_URL}, **item)]}))
    with pytest.raises(ValueError):
        mod.load_registry(path)


def test_irpocket_bad_bytes_in_another_entry_do_not_lose_valid_pdf(tmp_path: Path) -> None:
    feed_url = "https://xml.irpocket.com/4887/JS/ir-all-all.js"
    url = "https://pdf.irpocket.com/C4887/abc/1.pdf"
    body = json.dumps({"item": [
        {"title": "四半期決算説明資料", "link": url, "published": "2026-11-13 16:00:00", "icon": "pdf"},
        {"title": "broken", "link": "", "icon": "url"},
    ]})
    feed = f"window.ir20handler({body});".encode().replace(b"broken", b"\xe6")
    files = {feed_url: feed, url: _pdf("4887")}
    for _ in range(2):
        assert mod.run(tmp_path, mod.DEFAULT_CONFIG, only=["4887"], get=files.__getitem__) == 0
    assert [(row.code, row.url, row.pubdate) for row in _rows()] == [("48870", url, "2026-11-13 16:00:00")]


def test_xj_storage_takes_only_matching_pdf_and_uses_day_precision(tmp_path: Path) -> None:
    issuer = next(i for i in mod.load_registry(mod.DEFAULT_CONFIG) if i.code == "4645")
    url = "https://contents.xj-storage.jp/xcontents/AS00459/date/one.pdf"
    file = {"type": "PDF-GENERAL", "url": url}
    item = {"publishDate": "2026/11/05 00:00:01", "title": "第2四半期決算説明資料", "files": [
        file, dict(file, url=url.replace("AS00459", "AS00458")), dict(file, url=url + ".html"),
        dict(file, type="XBRL"), dict(file, url="https://example.org/one.pdf"),
    ]}
    data = json.dumps({"items": [item, dict(item, title="決算説明会のご案内"),
                                 dict(item, title="アナリストレポート"), dict(item, title="動画配信 決算説明会")]}).encode()
    files = {issuer.index_urls[0]: data, url: _pdf("4645")}
    assert mod.run(tmp_path, mod.DEFAULT_CONFIG, only=["4645"], get=files.__getitem__) == 0
    assert [(r.code, r.url, r.pubdate) for r in _rows()] == [("46450", url, "2026-11-05 00:00:00")]


def test_igs_combined_results_deck_does_not_open_up_other_press_notices() -> None:
    extra = "決算及び業績予想の修正に関する資料$"
    url = "https://ssl4.eir-parts.net/doc/4265/tdnet/2919698/00.pdf"
    title = "2027年3月期 第2四半期(中間期)決算及び業績予想の修正に関する資料"
    feed = _eir_feed([_eir_item(title, url, news_type="press"),
                      _eir_item(title, url.replace("4265", "4266"), news_type="press"),
                      _eir_item("決算説明資料", url + "x.pdf", news_type="press")])
    assert not mod.parse_eir_feed(feed, "42650", extra)
    assert [link.url for link in mod.parse_eir_feed(feed, "42650", extra, press_re=extra)] == [url]
    assert not mod.parse_eir_feed(feed, "42660", extra)
    assert _registered("4265").eir_press_re == extra


def test_follow_opens_matching_same_host_pages_once(tmp_path: Path) -> None:
    detail = "https://ir.example.co.jp/news/202732.html"
    index = f"""
    <a href="/news/202732.html">2027年3月期第2四半期(中間期)決算説明会資料</a>
    <a href="/news/notice.html">親会社等の決算内容に関するお知らせ</a>
    <a href="https://other.example.org/news/1.html">決算説明会資料</a>
    <a href="{detail}#top">決算説明会資料</a>
    """
    pdf_url = "https://ir.example.co.jp/news/abc.pdf"
    pages = {INDEX_URL: index, detail: f'<h1>IR</h1><a href="{pdf_url}">2027年3月期第2四半期(中間期)決算説明会資料</a>'}
    opened: list[str] = []

    def page(url: str) -> tuple[bytes, str]:
        opened.append(url)
        return pages[url].encode(), url

    config = tmp_path / "pages.json"
    config.write_text(json.dumps({"issuers": [{"code": "7297", "name": "x", "index_url": INDEX_URL,
                                               "follow_re": "決算説明会資料$"}]}))
    for _ in range(2):
        assert mod.run(tmp_path / "b", config, get=lambda url: _pdf(url), get_page=page,
                       read_date=lambda data: None, now=NOW) == 0
    assert opened == [INDEX_URL, detail] * 2
    assert [(row.code, row.url) for row in _rows()] == [("72970", pdf_url)]


def test_title_before_link_carries_the_row_label_across_cells() -> None:
    def cells(name: str) -> str:
        return "".join(f'<td><a href="/{name}{q}.pdf">[PDF 3.{q} MB]</a></td>' for q in (1, 2))

    dates = " ".join(f"第{q}四半期決算発表 (2026/{q}/10)" for q in (1, 2, 3))
    html = f"""<h3>2026年度(2027年2月期)</h3><table>
    <tr><td>{dates}</td></tr><tr><th>決算短信</th>{cells("tanshin")}</tr>
    <tr><th>決算補足説明資料(説明会資料)</th>{cells("deck")}</tr><tr><th>説明会Q&amp;A</th>{cells("qa")}</tr></table>
    <h3>個人投資家向け</h3><a href="/other.pdf">[PDF 1 MB]</a>"""
    links = mod.parse_deck_links(html, INDEX_URL, "65060", title_before_link=True)
    deck, qa = "2026年度(2027年2月期) 決算補足説明資料(説明会資料)", "2026年度(2027年2月期) 説明会Q&A"
    assert [(a.title, a.url.rsplit("/", 1)[1]) for a in links] == [
        (deck, "deck1.pdf"), (deck, "deck2.pdf"), (qa, "qa1.pdf"), (qa, "qa2.pdf")]
    assert len({a.document_id for a in links}) == 4
    assert not mod.parse_deck_links(html, INDEX_URL, "65060")


def test_title_before_link_names_a_news_post_by_its_heading() -> None:
    issuer = _registered("6668")
    index = """<a href="/ir-news/1/">2026年8月期通期 決算説明会</a>
    <a href="/ir-news/2/">自己株式の処分に関するお知らせ</a><a href="/ir-news/3/">第42回定時株主総会資料</a>"""
    url = issuer.index_urls[0]
    assert mod.follow_links(index, url, issuer.follow_re) == ["https://www.adtec-rf.co.jp/ir-news/1/"]
    post = '<p>2026.10.15</p><p>2026年8月期通期 決算説明会</p><a href="/uploads/a.pdf">こちらをご覧ください</a>'
    links = mod.parse_deck_links(post, url, "66680", issuer.link_re, title_before_link=issuer.title_before_link)
    assert [a.title for a in links] == ["2026.10.152026年8月期通期 決算説明会"]


def test_title_before_link_reads_html_inside_a_script_feed() -> None:
    issuer = _registered("9766")
    feed = r"""jQuery(tagHTML).append('<h2>最新資料</h2><h3>2027年3月期</h3><ul><li>第2四半期決算発表資料<a href="/a.pdf"
    onClick="pdf_click(\'x\');">PDF版 (775KB / 20ページ)</a></li></ul><h3>2026年3月期</h3><ul><li>通期<a href="/b.pdf">PDF版</a></li></ul>');"""
    links = mod.parse_deck_links(feed, issuer.index_urls[0], "97660", issuer.link_re,
                                 title_before_link=issuer.title_before_link)
    assert [(a.title, a.url) for a in links] == [
        ("最新資料 2027年3月期 第2四半期決算発表資料", "https://www.konami.com/a.pdf"),
        ("最新資料 2026年3月期 通期", "https://www.konami.com/b.pdf")]


def test_follow_takes_at_most_max_follow_pages() -> None:
    html = "".join(f'<a href="/n/{i}.html">決算短信について</a>' for i in range(mod.MAX_FOLLOW + 3))
    links = mod.follow_links(html, INDEX_URL, "決算短信について$")
    assert links == [f"https://ir.example.co.jp/n/{i}.html" for i in range(mod.MAX_FOLLOW)]


def test_follow_needs_an_html_index(tmp_path: Path) -> None:
    path = tmp_path / "pages.json"
    feed = "https://ssl4.eir-parts.net/V4Public/EIR/6728/ja/announcement/announcement_1.js"
    path.write_text(json.dumps({"issuers": [{"code": "6728", "name": "x", "index_url": feed, "follow_re": "決算"}]}))
    with pytest.raises(ValueError, match="follow_re"):
        mod.load_registry(path)


def test_detail_page_companies_are_in_cron_registry() -> None:
    issuers = {i.code: i for i in mod.load_registry(mod.DEFAULT_CONFIG)}
    assert issuers["7297"].follow_re and issuers["1934"].follow_re
    assert issuers["2989"].index_urls == ("https://www.tokaido-reit.co.jp/",)
    assert not mod.DEFAULT_CONFIG.with_name("briefing_pages_manual.json").exists()


def test_required_label_also_drops_out_of_scope_titles_on_irpocket_and_xj() -> None:
    item = {"title": "個人投資家向け 決算説明資料", "published": "2026-11-13 16:30:00", "icon": "pdf",
            "link": "//pdf.irpocket.com/C3858/x/y.pdf"}
    feed = "window.ir20handler(" + json.dumps({"item": [item]}) + ");"
    assert mod.parse_irpocket(feed, "38580")
    assert not mod.parse_irpocket(feed, "38580", require_re="決算")
    url = "https://contents.xj-storage.jp/xcontents/AS1/a.pdf"
    xj = json.dumps({"items": [{"publishDate": "2026/11/05 00:00:01", "title": "株主総会 決算説明資料",
                                "files": [{"type": "PDF-GENERAL", "url": url}]}]})
    assert mod.parse_xj_feed(xj, "11110", "AS1")
    assert not mod.parse_xj_feed(xj, "11110", "AS1", require_re="決算")


_YAMAHA_NOTE = (
    "2024年12月期(2024年1月~2024年12月) 通期(2024年1月1日~2024年12月31日) "
    "※決算説明会プレゼンテーション資料につきまして、P9(2025年予想 営業利益変動要因)の"
    "項目別変動数値を訂正しております。(2025/7/29)"
)


def test_long_yamaha_titles_save_and_stay_indexed(tmp_path: Path) -> None:
    from jobs._r2common import FILENAME_MAX_BYTES, filename_reserve

    page = (
        "<html><body><h2>" + _YAMAHA_NOTE + "</h2><ul>"
        '<li><a href="/ir/2024explain.pdf">決算説明会プレゼンテーション資料</a></li>'
        '<li><a href="/ir/2024_qa_session.pdf">アナリスト向け説明会 質疑応答録</a></li>'
        "</ul></body></html>"
    )
    config = tmp_path / "pages.json"
    config.write_text(json.dumps({
        "issuers": [{
            "code": "7272",
            "name": "ヤマハ発動機",
            "index_url": INDEX_URL,
        }],
    }), encoding="utf-8")
    dates = {
        "2024explain.pdf": _at(2025, 7, 28, 15, 0, 0),
        "2024_qa_session.pdf": _at(2025, 2, 13, 15, 0, 0),
    }

    def fake_get(url: str) -> bytes:
        if url == INDEX_URL:
            return page.encode("utf-8")
        return _pdf(url)

    def fake_date(data: bytes) -> datetime | None:
        for key, when in dates.items():
            if key.encode() in data:
                return when
        return None

    dest = tmp_path / "briefing"
    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            dest, config, only=["7272"], get=fake_get, read_date=fake_date, now=NOW,
        )
    text = out.getvalue()
    assert rc == 0, text
    assert "listed=2 saved=2 skipped=0 old=0 failed=0" in text
    rows = _rows()
    assert len(rows) == 2
    names = sorted(row.rel_path for row in rows)
    assert len(set(names)) == 2
    for row in rows:
        path = dest / row.rel_path
        assert path.is_file()
        assert path.read_bytes() == _pdf(row.url or "")
        assert len(path.name.encode("utf-8")) + filename_reserve("pdf") <= FILENAME_MAX_BYTES
        assert not list(path.parent.glob("*.part"))
    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            dest, config, only=["7272"], get=fake_get, read_date=fake_date, now=NOW,
        )
    assert rc == 0
    assert "listed=2 saved=0 skipped=2 old=0 failed=0" in out.getvalue()
    assert [row.rel_path for row in _rows()] == [row.rel_path for row in rows]


def test_same_short_title_keeps_the_document_suffix(tmp_path: Path) -> None:
    page = _deck_page(("a.pdf", "決算説明資料"), ("b.pdf", "決算説明資料"))
    bodies = {"a.pdf": _pdf("a"), "b.pdf": _pdf("b")}

    def fake_get(url: str) -> bytes:
        if url == INDEX_URL:
            return page.encode("utf-8")
        return bodies[url.rsplit("/", 1)[-1]]

    dest = tmp_path / "briefing"
    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            dest, _config(tmp_path), get=fake_get,
            read_date=lambda data: _at(2026, 11, 10, 11, 49, 21), now=NOW,
        )
    assert rc == 0, out.getvalue()
    assert "listed=2 saved=2 skipped=0 old=0 failed=0" in out.getvalue()
    rows = {Path(row.rel_path).name: row for row in _rows()}
    assert len(rows) == 2
    plain = [name for name in rows if "_" + rows[name].document_id[-6:] not in name]
    assert len(plain) == 1
    base = plain[0]
    suffixed = next(name for name in rows if name != base)
    assert suffixed == f"{Path(base).stem}_{rows[suffixed].document_id[-6:]}.pdf"
    assert (dest / "6728" / base).is_file()
    assert (dest / "6728" / suffixed).is_file()


def test_same_long_title_suffix_still_fits(tmp_path: Path) -> None:
    from jobs._r2common import FILENAME_MAX_BYTES, PDF_SIDECAR_EXTRA

    page = (
        "<html><body><h2>" + _YAMAHA_NOTE + "</h2><ul>"
        '<li><a href="/ir/a.pdf">決算説明会プレゼンテーション資料</a></li>'
        '<li><a href="/ir/b.pdf">決算説明会プレゼンテーション資料</a></li>'
        "</ul></body></html>"
    )
    config = tmp_path / "pages.json"
    config.write_text(json.dumps({
        "issuers": [{"code": "7272", "name": "ヤマハ発動機", "index_url": INDEX_URL}],
    }), encoding="utf-8")

    def fake_get(url: str) -> bytes:
        if url == INDEX_URL:
            return page.encode("utf-8")
        return _pdf(url)

    dest = tmp_path / "briefing"
    out = io.StringIO()
    with redirect_stdout(out):
        rc = mod.run(
            dest, config, only=["7272"], get=fake_get,
            read_date=lambda data: _at(2025, 7, 28, 15, 0, 0), now=NOW,
        )
    assert rc == 0, out.getvalue()
    assert "listed=2 saved=2 skipped=0 old=0 failed=0" in out.getvalue()
    rows = list(_rows())
    assert len(rows) == 2
    names = sorted(Path(row.rel_path).name for row in rows)
    assert names[0] != names[1]
    plain, extra = names
    suffix = "_" + next(row.document_id[-6:] for row in rows if Path(row.rel_path).name == extra)
    assert extra == f"{Path(plain).stem}{suffix}.pdf"
    for name in names:
        assert len(name.encode("utf-8")) + PDF_SIDECAR_EXTRA <= FILENAME_MAX_BYTES
        assert (dest / "7272" / name).is_file()


def test_feed_pdf_replaced_after_listing_takes_the_file_time(tmp_path: Path) -> None:
    pdf_url = "https://ssl4.eir-parts.net/doc/8002/ir_material_for_fiscal_ym5/217107/00.pdf"
    feed = _eir_feed([_eir_item("決算説明資料", pdf_url, date="2026/11/04 15:00:00")])
    files = {EIR_URL: feed.encode(), pdf_url: _pdf("8002")}
    config = tmp_path / "pages.json"
    config.write_text(json.dumps({"issuers": [{"code": "8002", "name": "x", "index_url": EIR_URL}]}))
    assert mod.run(tmp_path / "b", config, get=files.__getitem__, read_date=lambda data: _at(2026, 11, 20, 10, 0),
                   now=_at(2027, 1, 20, 22, 25)) == 0
    [row] = _rows()
    assert (row.pubdate, row.visible_at) == ("2026-11-20 10:00:00", "2026-11-20 10:00:00")


@pytest.mark.parametrize(("code", "label"), [
    ("3139", "決算説明会 主な質疑応答(要約)"),
    ("6268", "2026年12月期第3四半期決算説明会Q&A"),
    ("6366", "第3四半期決算説明会(電話会議)質疑応答要旨"),
    ("7241", "第2四半期決算説明会 質疑応答議事録"),
    ("4452", "Q&A"),
    ("7752", "Q&A"),
    ("6471", "質疑応答要旨"),
])
def test_registered_earnings_qa_and_deck(code: str, label: str) -> None:
    issuer = _registered(code)
    page = f"""
    <a href="deck.pdf">決算説明会資料</a>
    <a href="qa.pdf">{label}</a>
    <a href="agm.pdf">定時株主総会質疑応答</a>
    <a href="day.pdf">IR Day 2026 Q&A</a>
    """
    links = _deck_links(page, issuer.index_urls[0], issuer)
    assert [link.title for link in links] == ["決算説明会資料", label]


@pytest.mark.parametrize(("code", "label"), [
    ("4005", "質疑応答"),
    ("6200", "トップへのQ&A"),
    ("6366", "第1四半期決算説明会(電話会議)発表要旨"),
    ("6838", "業績修正説明資料"),
    ("9663", "中間期会社説明資料"),
])
def test_registered_qa_exclusions(code: str, label: str) -> None:
    issuer = _registered(code)
    assert not _deck_links(f'<a href="extra.pdf">{label}</a>', issuer.index_urls[0], issuer)


def test_kagome_qa_uses_japanese_transcript_only() -> None:
    issuer = _registered("2811")
    page = """
    <h3>第2四半期決算説明会</h3>
    <a href="speech.pdf">テキスト版</a>
    【質疑・応答】代表取締役社長
    <a href="movie">動画</a><a href="answers.pdf">テキスト版</a>
    【配布資料】<a href="slides.pdf">決算説明会資料</a>
    <a href="english.pdf">Q&amp;A</a>
    """
    links = _deck_links(page, issuer.index_urls[0], issuer)
    assert [link.url.split("/")[-1] for link in links] == ["answers.pdf", "slides.pdf"]
    assert "質疑応答" in links[0].title
