from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.market import briefing_index as bi
from app.market.briefing_store import JST, request_key
from app.models import BriefingDocument, Stock
from tests.market.test_briefing_index import _build_pdf, _image_only_pdf

ROOT = Path(__file__).resolve().parents[2]
CODE = "68570"
DONE = "140120261028512345"
SCAN = "140120260729500001"
TODO = "140120260428500002"


def _now() -> datetime:
    return datetime.now(JST).replace(tzinfo=None)


@pytest.fixture(scope="module", autouse=True)
def seed(tmp_path_factory):
    share = tmp_path_factory.mktemp("briefing_share")
    pdf_dir = share / "briefing" / "6857"
    pdf_dir.mkdir(parents=True)
    pdf_done = _build_pdf([
        {"lines": ["FY26 Q2 Presentation", "Advantest Earnings Deck"]},
        {"lines": ["Orders and FX Impact", "Order backlog surged and FX assumptions updated"]},
    ])
    pdf_scan = _image_only_pdf(1)
    pdf_todo = _build_pdf([{"lines": ["Unindexed Deck"]}])
    (pdf_dir / f"{DONE}.pdf").write_bytes(pdf_done)
    (pdf_dir / f"{SCAN}.pdf").write_bytes(pdf_scan)
    (pdf_dir / f"{TODO}.pdf").write_bytes(pdf_todo)

    db = SessionLocal()
    db.merge(Stock(code=CODE, name="アドバンテスト"))
    rows = [
        ("tdnet", DONE, "2026-10-28 15:30:00", "2027年3月期 2Q決算説明資料", f"6857/{DONE}.pdf", len(pdf_done)),
        ("irbank", DONE, "2026-10-28 15:30:00", "2027年3月期 2Q決算説明資料", f"6857/{DONE}.pdf", len(pdf_done)),
        ("irbank", SCAN, "2026-07-29 15:30:00", "2027年3月期 1Q決算説明資料", f"6857/{SCAN}.pdf", len(pdf_scan)),
        ("irbank", TODO, "2026-04-28 15:30:00", "2026年3月期 通期決算説明資料", f"6857/{TODO}.pdf", len(pdf_todo)),
    ]
    for src, doc_id, pubdate, title, rel_path, size in rows:
        db.merge(BriefingDocument(
            source=src, document_id=doc_id, code=CODE, company_name="アドバンテスト",
            pubdate=pubdate, title=title, rel_path=rel_path,
            url=f"https://example.com/{src}/{doc_id}.pdf", sha256=doc_id, size=size, status="saved", saved_at=_now(),
        ))
    db.commit()
    db.close()

    eng = bi.open_engine(share / "corpus" / "briefings.db")
    bi.store_document(
        eng,
        bi.SourceDocument(DONE, "tdnet", CODE, "2026-10-28 15:30:00", "2027年3月期 2Q決算説明資料", f"6857/{DONE}.pdf", "local", DONE),
        [
            bi.ExtractedPage(1, "FY26 Q2 決算説明会", "FY26 Q2 決算説明会 アドバンテスト", 18, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False),
            bi.ExtractedPage(2, "受注と為替の動向", "半導体テスタの受注が拡大し為替前提を150円に見直した。", 27, True, 0.35, 3, bi.PAGE_KIND_TITLE_WITH_IMAGE, False),
        ],
        bi.ExtractedMeta(2, 2, 0, 1, bi.TEXT_STATUS_IMAGE_CHARTS, False, None, None),
    )
    bi.index_document(
        eng,
        bi.SourceDocument(SCAN, "irbank", CODE, "2026-07-29 15:30:00", "2027年3月期 1Q決算説明資料", f"6857/{SCAN}.pdf", "local", SCAN),
        pdf_scan,
    )
    return share


@pytest.fixture(autouse=True)
def use_share(seed: Path, monkeypatch) -> None:
    monkeypatch.setenv("SHARE_ROOT", str(seed))


def test_list(c) -> None:
    r = c.get("/api/stock/6857/decks")
    assert r.status_code == 200
    decks = r.json()["decks"]
    assert [d["key"] for d in decks] == [request_key(DONE), request_key(SCAN), request_key(TODO)]
    assert decks[0]["url"].startswith("https://example.com/tdnet/")
    assert decks[0]["indexed"] is True and decks[0]["pages"] == 2 and decks[0]["has_no_text"] is False
    assert decks[1]["indexed"] is True and decks[1]["has_no_text"] is True
    assert decks[2]["indexed"] is False and decks[2]["pages"] is None
    assert decks[0]["pdf_url"] == f"/api/stock/68570/decks/{request_key(DONE)}/pdf"
    assert c.get("/api/stock/9999/decks").status_code == 404


def test_search_and_as_of(c) -> None:
    r = c.get("/api/stock/6857/decks/search", params={"q": "受注"})
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == CODE
    assert body["total_decks"] == 3 and body["indexed_decks"] == 2
    assert [d["document_id"] for d in body["no_text_decks"]] == [SCAN]
    assert len(body["hits"]) == 1
    hit = body["hits"][0]
    assert hit["key"] == request_key(DONE) and hit["page"] == 2
    assert hit["pdf_url"].endswith(f"/decks/{request_key(DONE)}/pdf#page=2")

    cut = c.get("/api/stock/6857/decks/search", params={"q": "受注", "as_of": "2026-10-28T15:29:00+09:00"})
    assert cut.status_code == 200
    assert cut.json()["hits"] == []
    assert [d["document_id"] for d in cut.json()["no_text_decks"]] == [SCAN]

    assert c.get("/api/stock/6857/decks/search", params={"q": "   "}).status_code == 400
    assert c.get("/api/stock/6857/decks/search", params={"q": "受注", "as_of": "bad"}).status_code == 400


def test_search_as_of_hides_a_day_only_deck_until_the_end_of_that_day(c, seed: Path) -> None:
    code, doc_id = "72030", "homepage-7203-20261019"
    db = SessionLocal()
    db.merge(Stock(code=code, name="トヨタ自動車"))
    db.merge(BriefingDocument(
        source="homepage", document_id=doc_id, code=code, company_name="トヨタ自動車",
        pubdate="2026-10-19 00:00:00", title="決算説明資料", rel_path=f"7203/{doc_id}.pdf",
        url="https://example.com/7203.pdf", sha256=doc_id, size=1, status="saved", saved_at=_now(),
    ))
    db.commit()
    db.close()
    bi.store_document(
        bi.open_engine(seed / "corpus" / "briefings.db"),
        bi.SourceDocument(doc_id, "homepage", code, "2026-10-19 00:00:00", "決算説明資料", f"7203/{doc_id}.pdf", "local", doc_id),
        [bi.ExtractedPage(1, "受注", "受注が伸びた。", 7, False, 0.0, 0, bi.PAGE_KIND_TEXT_ONLY, False)],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )

    def found(as_of: str) -> tuple[int, int]:
        body = c.get("/api/stock/7203/decks/search", params={"q": "受注", "as_of": as_of}).json()
        return body["total_decks"], len(body["hits"])

    assert found("2026-10-19T09:00:00+09:00") == (0, 0)
    assert found("2026-10-19T23:59:58+09:00") == (0, 0)
    assert found("2026-10-19T23:59:59+09:00") == (1, 1)
    assert c.get("/api/stock/7203/decks/search", params={"q": "受注"}).json()["hits"][0]["pubdate"] == "2026-10-19 00:00:00"


def test_search_as_of_uses_visible_at_but_shows_pubdate(c, seed: Path) -> None:
    code, doc_id = "45020", "homepage-4502-20261029"
    db = SessionLocal()
    db.merge(Stock(code=code, name="武田薬品工業"))
    db.merge(BriefingDocument(
        source="homepage", document_id=doc_id, code=code, company_name="武田薬品工業",
        pubdate="2026-10-29 11:26:22", visible_at="2026-10-29 15:30:00", title="決算説明資料",
        rel_path=f"4502/{doc_id}.pdf", url="https://example.com/4502.pdf", sha256=doc_id, size=1,
        status="saved", saved_at=_now(),
    ))
    db.commit()
    db.close()
    bi.store_document(
        bi.open_engine(seed / "corpus" / "briefings.db"),
        bi.SourceDocument(doc_id, "homepage", code, "2026-10-29 11:26:22", "決算説明資料", f"4502/{doc_id}.pdf",
                          "local", doc_id, "2026-10-29 15:30:00"),
        [bi.ExtractedPage(1, "受注", "受注が伸びた。", 7, False, 0.0, 0, bi.PAGE_KIND_TEXT_ONLY, False)],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )

    def found(as_of: str) -> tuple[int, int]:
        body = c.get("/api/stock/4502/decks/search", params={"q": "受注", "as_of": as_of}).json()
        return body["total_decks"], len(body["hits"])

    assert found("2026-10-29T12:00:00+09:00") == (0, 0)
    assert found("2026-10-29T15:29:59+09:00") == (0, 0)
    assert found("2026-10-29T15:30:00+09:00") == (1, 1)
    assert c.get("/api/stock/4502/decks/search", params={"q": "受注"}).json()["hits"][0]["pubdate"] == "2026-10-29 11:26:22"


def test_detail_page_text_pdf_and_image(c) -> None:
    key = request_key(DONE)
    r = c.get(f"/api/stock/6857/decks/{key}")
    assert r.status_code == 200
    d = r.json()
    assert d["document"]["indexed"] is True and d["document"]["pages"] == 2
    assert [p["page"] for p in d["pages"]] == [1, 2]
    assert d["pages"][1]["heading"] == "受注と為替の動向" and d["pages"][1]["has_large_image"] is True

    pt = c.get(f"/api/stock/6857/decks/{key}/pages/2")
    assert pt.status_code == 200
    assert "為替前提" in pt.json()["text"]
    assert c.get(f"/api/stock/6857/decks/{key}/pages/99").status_code == 404

    pdf_r = c.get(f"/api/stock/6857/decks/{key}/pdf")
    assert pdf_r.status_code == 200
    assert pdf_r.headers["content-type"] == "application/pdf"
    assert pdf_r.content.startswith(b"%PDF-")
    assert "inline" in pdf_r.headers["content-disposition"]

    img_r = c.get(f"/api/stock/6857/decks/{key}/pages/2/image", params={"dpi": 96})
    assert img_r.status_code == 200
    assert img_r.headers["content-type"] == "image/png"
    assert img_r.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert c.get(f"/api/stock/6857/decks/{key}/pages/99/image").status_code == 404

    todo = c.get(f"/api/stock/6857/decks/{request_key(TODO)}").json()
    assert todo["document"]["indexed"] is False and todo["pages"] == []
    assert c.get("/api/stock/6857/decks/d0000000000000000000a").status_code == 404


def test_deck_js_renders_toc_search_and_viewer() -> None:
    payload = {
        "detail": {
            "document": {
                "key": request_key(DONE),
                "document_id": DONE,
                "pubdate": "2026-10-28 15:30:00",
                "title": "2027年3月期 2Q決算説明資料",
                "url": "https://example.com/a.pdf",
                "pdf_url": f"/api/stock/68570/decks/{request_key(DONE)}/pdf",
                "indexed": True,
                "pages": 2,
                "text_status": "text_ok_with_image_charts",
                "has_no_text": False,
                "no_text_pages": 0,
                "image_pages": 1,
            },
            "pages": [
                {"page": 1, "heading": "表紙", "chars": 20, "page_kind": "short_divider", "has_large_image": False, "no_text": False, "excerpt": ""},
                {"page": 2, "heading": "受注と為替", "chars": 80, "page_kind": "title_only_with_image", "has_large_image": True, "no_text": False, "excerpt": "受注拡大"},
            ],
        },
        "search": {
            "code": CODE,
            "query": "受注",
            "total_decks": 3,
            "indexed_decks": 2,
            "no_text_decks": [{"key": request_key(SCAN), "document_id": SCAN, "pubdate": "2026-07-29 15:30:00", "title": "1Q資料", "text_status": "all_no_text_scan_or_image"}],
            "hits": [{
                "key": request_key(DONE),
                "document_id": DONE,
                "pubdate": "2026-10-28 15:30:00",
                "title": "2Q資料",
                "page": 2,
                "heading": "受注と為替",
                "snippet": "半導体テスタの受注が拡大",
                "page_kind": "title_only_with_image",
                "has_large_image": True,
                "no_text": False,
                "pdf_url": f"/api/stock/68570/decks/{request_key(DONE)}/pdf#page=2",
            }],
        },
    }
    script = (
        "const m = require(process.argv[1]);"
        "const p = JSON.parse(process.argv[2]);"
        "process.stdout.write(JSON.stringify({"
        "doc: m.deckDocHtml(p.detail, 900, 2, '68570'),"
        "search: m.deckSearchHtml(p.search)"
        "}));"
    )
    out = subprocess.run(
        ["node", "-e", script, str(ROOT / "static/js/stock-deck.js"), json.dumps(payload)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    res = json.loads(out.stdout)
    assert "dk-toc-item" in res["doc"]
    assert f"/api/stock/68570/decks/{request_key(DONE)}/pages/2/image" in res["doc"]
    assert "原本 PDF を開く" in res["doc"]
    assert "<mark>受注</mark>" in res["search"]
    assert "文字抽出できない資料が 1 件" in res["search"]
    assert 'data-page="2"' in res["search"]
