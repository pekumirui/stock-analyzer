from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m

from app import corpus
from app.corpus import JST, Document, Source


@pytest.fixture
def share(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    return tmp_path


def _seed() -> None:
    engine = corpus.open_engine()
    corpus.add(engine, Document(Source.TDNET, "081220261110570970", "27020", "quarterly",
                                datetime(2026, 11, 10, 15, 30, tzinfo=JST), "t-1", {"qualitative": "値上げで価格転嫁が進んだ。"}))
    corpus.add(engine, Document(Source.EDINET, "S100XS22", "27020", "annual", datetime(2026, 3, 19, 16, 10, tzinfo=JST),
                                "e-1", {"BusinessRisksTextBlock": "原材料の価格転嫁が遅れると利益が減る。"}))


def test_corpus_search_returns_hits_newest_first_and_cuts_by_as_of(share) -> None:
    _seed()

    text, is_error = m.call_tool("corpus_search", {"query": "価格転嫁", "code": "2702"})
    assert not is_error
    body = json.loads(text)
    assert body["count"] == 2
    assert [(h["source"], h["doc_id"], h["section"]) for h in body["hits"]] == [
        ("tdnet", "081220261110570970", "qualitative"), ("edinet", "S100XS22", "BusinessRisksTextBlock")]
    assert body["hits"][0]["available_at"] == "2026-11-10T15:30:00+09:00"
    assert "価格転嫁" in body["hits"][0]["snippet"]

    text, _ = m.call_tool("corpus_search", {"query": "価格転嫁", "as_of": "2026-11-10T15:29"})
    assert [h["doc_id"] for h in json.loads(text)["hits"]] == ["S100XS22"]
    text, _ = m.call_tool("corpus_search", {"query": "価格転嫁", "section": "qualitative", "until": "2026-11-10"})
    assert [h["doc_id"] for h in json.loads(text)["hits"]] == ["081220261110570970"]


@pytest.mark.parametrize("args", [{}, {"query": "価格", "limit": 0}, {"query": "価格", "as_of": "昨日"}, {"query": "価格", "since": "2026/1/1"}])
def test_corpus_search_refuses_bad_arguments(share, args) -> None:
    _seed()
    text, is_error = m.call_tool("corpus_search", args)
    assert is_error and "tool failed" not in text


def test_corpus_search_without_a_corpus_says_how_to_make_one(share) -> None:
    text, is_error = m.call_tool("corpus_search", {"query": "価格転嫁"})
    assert is_error and "jobs/corpus/tanshin.py" in text
    assert not (share / "corpus").exists()


def test_corpus_read_lists_sections_then_reads_one_in_pieces(share) -> None:
    _seed()
    engine = corpus.open_engine()
    corpus.add(engine, Document(Source.EDINET, "S100XS22", "27020", "annual", datetime(2026, 3, 19, 16, 10, tzinfo=JST),
                                "e-1", {"BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock": "店舗を増やす。"}))

    text, is_error = m.call_tool("corpus_read", {"doc_id": "S100XS22"})
    assert not is_error
    body = json.loads(text)
    assert body["code"] == "27020" and body["available_at"] == "2026-03-19T16:10:00+09:00"
    assert body["sections"] == [{"section": "BusinessRisksTextBlock", "chars": 19},
                                {"section": "BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock", "chars": 7}]

    text, _ = m.call_tool("corpus_read", {"doc_id": "S100XS22", "section": "BusinessRisksTextBlock", "max_chars": 8})
    first = json.loads(text)
    assert (first["text"], first["offset"], first["next_offset"]) == ("原材料の価格転嫁", 0, 8)
    text, _ = m.call_tool("corpus_read", {"doc_id": "S100XS22", "section": "BusinessRisksTextBlock",
                                          "offset": first["next_offset"], "max_chars": 100})
    rest = json.loads(text)
    assert first["text"] + rest["text"] == "原材料の価格転嫁が遅れると利益が減る。"
    assert rest["next_offset"] is None


def test_corpus_read_of_a_one_section_document_returns_its_text(share) -> None:
    _seed()
    text, is_error = m.call_tool("corpus_read", {"doc_id": "081220261110570970"})
    assert not is_error
    body = json.loads(text)
    assert (body["section"], body["text"], body["next_offset"]) == ("qualitative", "値上げで価格転嫁が進んだ。", None)


@pytest.mark.parametrize("args", [{}, {"doc_id": "S999"}, {"doc_id": "S100XS22", "section": "NoSuchTextBlock"},
                                  {"doc_id": "S100XS22", "section": "BusinessRisksTextBlock", "max_chars": 0}])
def test_corpus_read_refuses_bad_arguments(share, args) -> None:
    _seed()
    text, is_error = m.call_tool("corpus_read", args)
    assert is_error and "tool failed" not in text
