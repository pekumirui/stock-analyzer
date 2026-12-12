from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import quote, unquote, urlsplit

import pytest

from jobs._r2common import ascii_request_url, http_get, http_get_result

SEMITTEC = "https://www.semitec.co.jp/uploads/2027年3月期-第2四半期決算説明会.pdf"
SEMITTEC_SPACE = "https://www.semitec.co.jp/uploads/2025年3月期　第2四半期（中間期）決算説明会資料.pdf"
SEMITTEC_FULLWIDTH = "https://www.semitec.co.jp/uploads/2023年３月期-第2四半期決算説明会資料.pdf"
INABATA = "https://www.inabata.co.jp/archives/001/202411/2024.11.29①_1.pdf"
KANEMITSU = (
    "https://kanemitsu.co.jp/wp/wp-content/uploads/2025/11/"
    "2026年３月期-中間期）決算補足説明資料（決算概要）.pdf"
)
PDF = b"%PDF-1.4\n"


def test_ascii_urls_are_left_unchanged() -> None:
    samples = [
        "https://example.com/a/b.pdf",
        "https://example.com/a/b.pdf?x=1&y=2",
        "https://example.com/a/b.pdf?x=1&y=2#frag",
        "https://user:pass@example.com:8443/a%20b.pdf",
        "https://example.com/a+b(c).pdf?q=a+b",
        "https://example.com/100%25.pdf",
        "https://example.com/100%.pdf",
        "https://example.com/100%2",
        "https://example.com/uploads/2027%E5%B9%B4.pdf",
        "https://example.com/%e5%b9%b4.pdf",
        "https://example.com/a?",
        "https://example.com",
        "https://example.com/",
        "http://127.0.0.1:9/uploads/a.pdf",
        "http://[::1]:8080/a.pdf",
    ]
    for url in samples:
        assert ascii_request_url(url) == url


def test_semitec_request_line_no_longer_has_a_raw_year() -> None:
    path = urlsplit(SEMITTEC).path
    old = f"GET {path} HTTP/1.1"
    assert old[17] == "年"
    with pytest.raises(UnicodeEncodeError):
        old.encode("ascii")
    wire = ascii_request_url(SEMITTEC)
    new = f"GET {urlsplit(wire).path} HTTP/1.1"
    new.encode("ascii")
    assert new.startswith("GET /uploads/2027%E5%B9%B4")
    assert urlsplit(wire).path == quote(path, safe="/")


@pytest.mark.parametrize("url", [SEMITTEC, SEMITTEC_SPACE, SEMITTEC_FULLWIDTH, INABATA, KANEMITSU])
def test_logged_failures_encode_without_changing_the_path(url: str) -> None:
    wire = ascii_request_url(url)
    wire.encode("ascii")
    assert "年" not in wire
    original = urlsplit(url)
    encoded = urlsplit(wire)
    assert encoded.scheme == original.scheme
    assert encoded.netloc == original.netloc
    assert encoded.path == quote(original.path, safe="/%")
    assert encoded.query == quote(original.query, safe="/%&=+")
    assert encoded.fragment == quote(original.fragment, safe="/%")
    assert unquote(encoded.path) == unquote(original.path)
    assert unquote(encoded.query) == unquote(original.query)


def test_partial_percent_encoding_is_not_doubled() -> None:
    mixed = "https://example.com/uploads/2026%E5%B9%B4年 決算.pdf"
    wire = ascii_request_url(mixed)
    assert wire == "https://example.com" + quote("/uploads/2026%E5%B9%B4年 決算.pdf", safe="/%")
    assert "%E5%B9%B4%E5%B9%B4" in wire
    assert "%20" in wire
    assert "%25" not in wire
    assert ascii_request_url("https://example.com/%e5%b9%b4年.pdf") == "https://example.com/%e5%b9%b4%E5%B9%B4.pdf"
    assert ascii_request_url("https://example.com/a%20b c.pdf") == "https://example.com/a%20b%20c.pdf"
    assert ascii_request_url("https://example.com/%2520.pdf") == "https://example.com/%2520.pdf"


def test_query_fragment_host_and_userinfo() -> None:
    assert ascii_request_url("https://example.com/a.pdf?name=年&x=1+2") == (
        "https://example.com/a.pdf?name=%E5%B9%B4&x=1+2"
    )
    assert ascii_request_url("https://example.com/年.pdf#節") == "https://example.com/%E5%B9%B4.pdf#%E7%AF%80"
    assert ascii_request_url("https://日本語.jp/資料.pdf") == "https://xn--wgv71a119e.jp/%E8%B3%87%E6%96%99.pdf"
    assert ascii_request_url("https://日本.JP/a.pdf") == "https://xn--wgv71a.JP/a.pdf"
    assert ascii_request_url("http://[::1]/年.pdf") == "http://[::1]/%E5%B9%B4.pdf"
    user = ascii_request_url("https://ユーザー:pass@example.com/年.pdf")
    user.encode("ascii")
    parts = urlsplit(user)
    assert parts.hostname == "example.com"
    assert parts.password == "pass"
    assert unquote(parts.username or "") == "ユーザー"
    assert unquote(parts.path) == "/年.pdf"


def test_space_and_controls_are_percent_encoded() -> None:
    assert ascii_request_url("https://example.com/a b.pdf") == "https://example.com/a%20b.pdf"
    assert ascii_request_url("https://example.com/a\nb.pdf") == "https://example.com/a%0Ab.pdf"
    assert "%E3%80%80" in ascii_request_url(SEMITTEC_SPACE)
    assert "%EF%BC%93" in ascii_request_url(SEMITTEC_FULLWIDTH)
    assert "%E2%91%A0" in ascii_request_url(INABATA)


class _Handler(BaseHTTPRequestHandler):
    pdf = PDF
    seen: ClassVar[list[str]] = []

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        type(self).seen.append(self.path)
        path = self.path.split("?", 1)[0]
        if path == "/redirect-utf8":
            loc = "/dl/2027年.pdf".encode("utf-8")
            msg = b"HTTP/1.1 302 Found\r\nLocation: " + loc + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            self.wfile.write(msg)
            self.close_connection = True
            return
        if path == "/redirect-enc":
            self.send_response(302)
            self.send_header("Location", "/dl/2027%E5%B9%B4.pdf")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.endswith(".pdf"):
            body, ctype = self.pdf, "application/pdf"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def iri_server() -> Iterator[tuple[str, list[str]]]:
    _Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, _Handler.seen
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_http_get_fetches_non_ascii_and_mixed_urls(iri_server: tuple[str, list[str]]) -> None:
    base, seen = iri_server
    raw = f"{base}/uploads/2027年3月期-第2四半期決算説明会.pdf"
    assert http_get(raw) == PDF
    seen.clear()
    body, final = http_get_result(raw)
    assert body == PDF
    assert final == raw
    mixed = f"{base}/uploads/2026%E5%B9%B4年 決算.pdf#節"
    body, final = http_get_result(mixed)
    assert body == PDF
    assert final == mixed
    query = f"{base}/q.pdf?name=年&x=1+2"
    body, final = http_get_result(query)
    assert body == PDF
    assert final == query
    targets = []
    for url in (raw, mixed, query):
        parts = urlsplit(ascii_request_url(url))
        target = parts.path + (("?" + parts.query) if parts.query else "")
        targets.append(target)
        target.encode("ascii")
        assert "%25" not in target
    assert targets[0] == quote(urlsplit(raw).path, safe="/")
    assert "%E5%B9%B4%E5%B9%B4" in targets[1] and "%20" in targets[1]
    assert targets[2] == "/q.pdf?name=%E5%B9%B4&x=1+2"
    assert targets == seen


def test_http_get_follows_non_ascii_redirects(iri_server: tuple[str, list[str]]) -> None:
    base, seen = iri_server
    body, final = http_get_result(f"{base}/redirect-utf8")
    assert body == PDF
    assert final == f"{base}/dl/2027%E5%B9%B4.pdf"
    body, final = http_get_result(f"{base}/redirect-enc")
    assert body == PDF
    assert final == f"{base}/dl/2027%E5%B9%B4.pdf"
    assert seen == [
        "/redirect-utf8",
        "/dl/2027%E5%B9%B4.pdf",
        "/redirect-enc",
        "/dl/2027%E5%B9%B4.pdf",
    ]
    for path in seen:
        path.encode("ascii")
