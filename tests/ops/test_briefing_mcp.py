from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m

from app.market import briefing_index as bi
from tests.market.test_briefing_index import _build_pdf, _image_only_pdf


@pytest.fixture
def share(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    return tmp_path


def _seed(share: Path) -> None:
    pdf_dir = share / "briefing" / "6857"
    pdf_dir.mkdir(parents=True)
    pdf_old = _build_pdf([
        {"lines": ["Q1 Cover"]},
        {"lines": ["Q1 Orders", "Orders increased and FX impact was positive"]},
    ])
    pdf_new = _build_pdf([
        {"lines": ["Q2 Orders", "Future order forecast raised"]},
    ])
    pdf_scan = _image_only_pdf(1)
    (pdf_dir / "old.pdf").write_bytes(pdf_old)
    (pdf_dir / "new.pdf").write_bytes(pdf_new)
    (pdf_dir / "scan.pdf").write_bytes(pdf_scan)

    engine = bi.open_engine()
    bi.store_document(
        engine,
        bi.SourceDocument("doc-old", "irbank", "68570", "2026-07-29 15:30:00", "1Q決算説明資料", "6857/old.pdf", "local", "s1"),
        [
            bi.ExtractedPage(1, "1Q表紙", "1Q表紙", 4, False, 0.0, 0, bi.PAGE_KIND_NO_TEXT, True),
            bi.ExtractedPage(2, "受注と為替", "受注が好調で為替も追い風。", 13, True, 0.3, 2, bi.PAGE_KIND_TITLE_WITH_IMAGE, False),
        ],
        bi.ExtractedMeta(2, 1, 1, 1, bi.TEXT_STATUS_PARTIAL_NO_TEXT, True, None, None),
    )
    bi.store_document(
        engine,
        bi.SourceDocument("doc-new", "tdnet", "68570", "2026-10-28 15:30:00", "2Q決算説明資料", "6857/new.pdf", "local", "s2"),
        [
            bi.ExtractedPage(1, "2Q受注見通し", "受注見通しを上方修正した。", 13, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False),
        ],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )
    bi.index_document(
        engine,
        bi.SourceDocument("doc-scan", "irbank", "68570", "2026-04-28 15:30:00", "通期決算説明資料", "6857/scan.pdf", "local", "s3"),
        pdf_scan,
    )


def _rows(table: str) -> list[dict[str, str]]:
    head, *rows = [line.split("\t") for line in table.splitlines()]
    return [dict(zip(head, r, strict=True)) for r in rows]


def test_briefing_search_and_as_of_cutoff(share: Path) -> None:
    _seed(share)
    text, is_error = m.call_tool("briefing_search", {"query": "受注", "code": "6857"})
    assert not is_error
    hits, no_text = text.split("\n\n")
    assert hits.splitlines()[0].startswith("該当 2 ページ")
    assert [line.split("\t") for line in hits.splitlines()[1:]] == [
        ["# document_id", "code", "pubdate", "title"],
        ["page", "page_kind", "heading", "snippet"],
        ["# doc-new", "68570", "2026-10-28 15:30:00", "2Q決算説明資料"],
        ["1", "short_divider", "2Q受注見通し", "受注見通しを上方修正した。"],
        ["# doc-old", "68570", "2026-07-29 15:30:00", "1Q決算説明資料"],
        ["2", "title_only_with_image", "受注と為替", "受注が好調で為替も追い風。"],
    ]
    count, table = no_text.split("\n", 1)
    assert count == "索引済みの資料 3 冊のうち、文字を抽出できず検索に漏れうる資料 2 冊"
    assert _rows(table) == [
        {"document_id": "doc-old", "pubdate": "2026-07-29 15:30:00", "title": "1Q決算説明資料", "text_status": "partial_no_text"},
        {"document_id": "doc-scan", "pubdate": "2026-04-28 15:30:00", "title": "通期決算説明資料",
         "text_status": "all_no_text_scan_or_image"},
    ]

    cut_text, is_error = m.call_tool("briefing_search", {"query": "受注", "code": "6857", "as_of": "2026-10-28T15:29"})
    assert not is_error
    assert "doc-new" not in cut_text and "\n# doc-old\t" in cut_text
    assert "索引済みの資料 2 冊" in cut_text


def test_briefing_search_names_a_document_once_for_all_its_pages(share: Path) -> None:
    bi.store_document(
        bi.open_engine(),
        bi.SourceDocument("doc-two", "tdnet", "68570", "2026-10-28 15:30:00", "2Q決算説明資料", "6857/two.pdf", "local", "s4"),
        [bi.ExtractedPage(n, f"受注 {n}", f"受注は{n}倍。", 6, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False) for n in (1, 2)],
        bi.ExtractedMeta(2, 2, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )
    text, is_error = m.call_tool("briefing_search", {"query": "受注"})
    assert not is_error
    assert text.count("doc-two") == text.count("2Q決算説明資料") == 1
    assert [line.split("\t")[0] for line in text.splitlines()[-2:]] == ["1", "2"]
    text, is_error = m.call_tool("briefing_search", {"query": "為替"})
    assert not is_error and text.startswith("該当 0 ページ") and "\n" not in text


def test_briefing_toc_lists_documents_and_pages_with_as_of(share: Path) -> None:
    _seed(share)
    list_text, is_error = m.call_tool("briefing_toc", {"code": "6857", "as_of": "2026-07-29T15:30"})
    assert not is_error
    head, table = list_text.split("\n", 1)
    assert head == "68570 の索引済みの説明資料 2 冊（新しい順）"
    docs = _rows(table)
    assert [d["document_id"] for d in docs] == ["doc-old", "doc-scan"]
    assert docs[0] == {
        "document_id": "doc-old", "source": "irbank", "pubdate": "2026-07-29 15:30:00", "title": "1Q決算説明資料", "pages": "2",
        "text_pages": "1", "no_text_pages": "1", "image_pages": "1", "text_status": "partial_no_text"}
    assert docs[1]["text_pages"] == "0"

    toc_text, is_error = m.call_tool("briefing_toc", {"document_id": "doc-old"})
    assert not is_error
    document, pages = map(_rows, toc_text.split("\n\n"))
    assert [(d["code"], d["document_id"], d["pages"]) for d in document] == [("68570", "doc-old", "2")]
    assert [(p["page"], p["heading"], p["chars"], p["page_kind"], p["has_large_image"]) for p in pages] == [
        ("1", "1Q表紙", "4", "no_text", "0"), ("2", "受注と為替", "13", "title_only_with_image", "1")]

    _, is_error = m.call_tool("briefing_toc", {"document_id": "doc-new", "as_of": "2026-10-28T15:29"})
    assert is_error


def test_briefing_page_returns_text_and_optional_png_image(share: Path) -> None:
    _seed(share)
    text, is_error = m.call_tool("briefing_page", {"document_id": "doc-old", "page": 2})
    assert not is_error
    body = json.loads(text)
    assert body["heading"] == "受注と為替" and "為替" in body["text"]

    blocks, is_error = m.call_tool_content(
        "briefing_page",
        {"document_id": "doc-old", "page": 2, "include_image": True, "dpi": 96},
    )
    assert not is_error
    assert len(blocks) == 2
    assert blocks[0]["type"] == "text"
    assert blocks[1]["type"] == "image" and blocks[1]["mimeType"] == "image/png"
    assert base64.b64decode(blocks[1]["data"]).startswith(b"\x89PNG\r\n\x1a\n")

    _, is_error = m.call_tool("briefing_page", {"document_id": "doc-new", "page": 1, "as_of": "2026-10-28T15:29"})
    assert is_error


def test_briefing_page_の_pages_は複数ページを番号順に_1_度で返す(share: Path) -> None:
    _seed(share)
    text, is_error = m.call_tool("briefing_page", {"document_id": "doc-old", "pages": [2, 1, 2]})
    assert not is_error, text
    body = json.loads(text)
    assert (body["document_id"], body["code"], body["title"], body["total_pages"]) == ("doc-old", "68570", "1Q決算説明資料", 2)
    assert [p["page"] for p in body["pages"]] == [1, 2]
    assert [p["heading"] for p in body["pages"]] == ["1Q表紙", "受注と為替"]
    assert "為替" in body["pages"][1]["text"]
    assert body["pages"][0]["page_kind"] == "no_text"

    one = json.loads(m.call_tool("briefing_page", {"document_id": "doc-old", "page": 2})[0])
    assert body["pages"][1] == {k: one[k] for k in body["pages"][1]}


def test_briefing_page_の_pages_と_include_image_はページ順にページ名と画像を並べる(share: Path) -> None:
    _seed(share)
    blocks, is_error = m.call_tool_content(
        "briefing_page", {"document_id": "doc-old", "pages": [2, 1], "include_image": True, "dpi": 72})
    assert not is_error, blocks
    assert [b["type"] for b in blocks] == ["text", "text", "image", "text", "image"]
    assert [p["page"] for p in json.loads(blocks[0]["text"])["pages"]] == [1, 2]
    assert (blocks[1]["text"], blocks[3]["text"]) == ("page 1", "page 2")
    single = m.call_tool_content("briefing_page", {"document_id": "doc-old", "page": 2, "include_image": True, "dpi": 72})[0]
    assert blocks[4]["data"] == single[1]["data"]
    assert blocks[2]["data"] != blocks[4]["data"]


@pytest.mark.parametrize(("args", "named"), [
    ({"pages": [1, 3, 5]}, "ページ 3, 5 が見つからない"),
    ({"page": 1, "pages": [1]}, "not both"),
    ({}, "page or pages is required"),
    ({"pages": []}, "1-20"),
    ({"pages": list(range(1, 22))}, "1-20"),
    ({"pages": [0]}, ">= 1"),
    ({"pages": ["1"]}, ">= 1"),
])
def test_briefing_page_の_page_と_pages_の誤りは名指しする(share: Path, args, named) -> None:
    _seed(share)
    text, is_error = m.call_tool("briefing_page", {"document_id": "doc-old", **args})
    assert is_error
    assert named in text


def test_briefing_tools_without_index_say_there_is_no_data_yet(share: Path) -> None:
    text, is_error = m.call_tool("briefing_search", {"query": "受注"})
    assert is_error and text == "説明資料のデータがまだ無い"
    assert not (share / "corpus").exists()


def test_briefing_page_は図表やベクタ描画の多いページで画像確認の注意を出す(share: Path) -> None:
    pdf_dir = share / "briefing" / "6857"
    pdf_dir.mkdir(parents=True)
    (pdf_dir / "chart.pdf").write_bytes(_build_pdf([{"lines": ["Regional Sales"]}, {"lines": ["Plain text"]}]))
    bi.store_document(
        bi.open_engine(),
        bi.SourceDocument("doc-chart", "tdnet", "68570", "2026-10-28 15:30:00", "2Q資料", "6857/chart.pdf", "local", "s5"),
        [
            bi.ExtractedPage(1, "地域別売上", "Taiwan 261.3 China 90.1", 20, False, 0.0, 80, bi.PAGE_KIND_TEXT_ONLY, False),
            bi.ExtractedPage(2, "要約", "本文だけのスライド。", 10, False, 0.0, 4, bi.PAGE_KIND_TEXT_ONLY, False),
        ],
        bi.ExtractedMeta(2, 2, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )
    chart_body = json.loads(m.call_tool("briefing_page", {"document_id": "doc-chart", "page": 1})[0])
    assert chart_body["path_count"] == 80
    assert "include_image=true" in chart_body["note"]

    plain_body = json.loads(m.call_tool("briefing_page", {"document_id": "doc-chart", "page": 2})[0])
    assert plain_body["path_count"] == 4
    assert "note" not in plain_body

    blocks, is_error = m.call_tool_content("briefing_page", {"document_id": "doc-chart", "page": 1, "include_image": True, "dpi": 72})
    assert not is_error
    assert "note" not in json.loads(blocks[0]["text"])
