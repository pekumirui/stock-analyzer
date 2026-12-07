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


def test_briefing_search_and_as_of_cutoff(share: Path) -> None:
    _seed(share)
    text, is_error = m.call_tool("briefing_search", {"query": "受注", "code": "6857"})
    assert not is_error
    body = json.loads(text)
    assert [h["document_id"] for h in body["hits"]] == ["doc-new", "doc-old"]
    assert body["indexed_documents"] == 3
    assert {d["document_id"] for d in body["no_text_documents"]} == {"doc-old", "doc-scan"}

    cut_text, is_error = m.call_tool("briefing_search", {"query": "受注", "code": "6857", "as_of": "2026-10-28T15:29"})
    assert not is_error
    cut = json.loads(cut_text)
    assert [h["document_id"] for h in cut["hits"]] == ["doc-old"]
    assert cut["indexed_documents"] == 2


def test_briefing_toc_lists_documents_and_pages_with_as_of(share: Path) -> None:
    _seed(share)
    list_text, is_error = m.call_tool("briefing_toc", {"code": "6857", "as_of": "2026-07-29T15:30"})
    assert not is_error
    docs = json.loads(list_text)["documents"]
    assert [d["document_id"] for d in docs] == ["doc-old", "doc-scan"]

    toc_text, is_error = m.call_tool("briefing_toc", {"document_id": "doc-old"})
    assert not is_error
    toc = json.loads(toc_text)
    assert toc["document"]["pages"] == 2
    assert [p["page"] for p in toc["pages"]] == [1, 2]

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


def test_briefing_tools_without_index_say_how_to_build(share: Path) -> None:
    text, is_error = m.call_tool("briefing_search", {"query": "受注"})
    assert is_error and "jobs/market/briefing_index.py" in text
    assert not (share / "corpus").exists()
