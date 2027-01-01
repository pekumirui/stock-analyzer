from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import httpx
import pandas as pd
import pytest

from app import corpus, lake
from app.corpus import JST, Document, Source
from app.corpus import tanshin as corpus_tanshin
from app.lake import tanshin
from app.lake.decisions import request_body
from jobs.lake import tanshin_decisions

BLOCKED = {"error": {"code": "safety", "message": "Request blocked due to safety violations (harmful content)."}}
TEXTS = {"T0": "値上げが進んだ\n今後の見通し 強気", "T1": "危ない話", "T2": "前期の話"}
PROBS = {"0": 0.05, "4": 0.4, "2": 0.1, "1": 0.05, "3": 0.4}


@pytest.fixture
def corpus_path(tmp_path: Path) -> Path:
    path = tmp_path / "corpus.db"
    engine = corpus.open_engine(path)
    for i, (doc_id, body) in enumerate(TEXTS.items()):
        corpus.add(engine, Document(
            Source.TDNET, doc_id, f"{i + 1}" * 4 + "0", "quarterly", datetime(2026, 11, 10 - i, 15, 0, tzinfo=JST),
            corpus_tanshin.EXTRACTOR, {corpus_tanshin.WHOLE: body},
        ))
    corpus.add(engine, Document(Source.EDINET, "S100", "11110", "annual", datetime(2026, 11, 10, tzinfo=JST),
                                "e-1", {corpus_tanshin.WHOLE: "有報は採点しない"}))
    return path


def _api(seen: list[dict]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"key": request.headers["x-goog-api-key"], **body})
        if "危ない話" in body["input"]:
            return httpx.Response(400, json=BLOCKED)
        answers = {
            k: {"type": "score", "score": 2.0, "legend": {}, "probabilities": PROBS, "confidence": 0.4}
            for k in body["questions"]
        }
        return httpx.Response(200, json={"answers": answers, "usage": {"total_tokens": 1}})

    return httpx.Client(transport=httpx.MockTransport(handle))


def _run(corpus_path: Path, dest: Path, *extra: str, seen: list[dict] | None = None) -> int:
    args = ["--corpus", str(corpus_path), "--dest", str(dest), *extra]
    with patch.object(tanshin_decisions, "datetime") as clock:
        clock.now.return_value = pd.Timestamp("2026-12-01", tz="UTC").to_pydatetime()
        return tanshin_decisions.main(args, client=_api([] if seen is None else seen))


def test_job_scores_corpus_text_and_skips_the_blocked_document(corpus_path, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    seen: list[dict] = []
    dest = tmp_path / "lake"

    assert _run(corpus_path, dest, "--since", "2026-11-09", seen=seen) == 0

    assert [s["input"] for s in seen] == [TEXTS["T0"], TEXTS["T1"]] and {s["key"] for s in seen} == {"k"}
    first = seen[0]
    assert first["model"] == "gemini-decision-1"
    assert set(first["questions"]) == {"outlook", "pass_through", "cost_burden"}
    assert all(q["type"] == "score" and len(q["criteria"]) == 5 for q in first["questions"].values())
    assert "rejected key=T1 code=22220 reason=safety" in capsys.readouterr().out

    got = lake.read(tanshin.SOURCE, pd.Timestamp("2027-01-01", tz="UTC"), root=dest)
    assert set(got["key"]) == {"T0"} and set(got["code"]) == {"11110"}
    assert sorted(got["question"]) == ["cost_burden", "outlook", "pass_through"]
    assert set(got["value"]) == {2.0} and set(got["confidence"]) == {0.4}
    assert [list(p) for p in got["probabilities"]] == [[0.05, 0.05, 0.1, 0.4, 0.4]] * 3
    assert set(got["input_sha256"]) == {corpus.sha256(TEXTS["T0"])}
    assert set(got["available_at"]) == {pd.Timestamp("2026-11-10 15:00", tz="Asia/Tokyo")}


def test_rerun_asks_only_for_documents_not_yet_scored(corpus_path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    dest = tmp_path / "lake"
    _run(corpus_path, dest, "--limit", "0")
    seen: list[dict] = []

    _run(corpus_path, dest, "--limit", "0", seen=seen)

    assert [s["input"] for s in seen] == [TEXTS["T1"]]
    got = lake.read(tanshin.SOURCE, pd.Timestamp("2027-01-01", tz="UTC"), root=dest)
    assert sorted(set(got["key"])) == ["T0", "T2"] and len(got) == 6


def test_without_a_key_the_job_stops_before_calling_the_api(corpus_path, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    seen: list[dict] = []

    assert _run(corpus_path, tmp_path / "lake", seen=seen) == 1
    assert seen == [] and "GEMINI_API_KEY" in capsys.readouterr().out


def test_without_a_corpus_the_job_says_where_to_start(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    assert _run(tmp_path / "none.db", tmp_path / "lake") == 1
    assert "jobs/corpus/tanshin.py" in capsys.readouterr().out


def test_dry_run_counts_without_calling_the_api(corpus_path, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    seen: list[dict] = []
    dest = tmp_path / "lake"

    assert _run(corpus_path, dest, "--dry-run", "--since", "2026-11-09", seen=seen) == 0
    assert seen == [] and not any(dest.rglob("*.parquet"))
    out = capsys.readouterr().out
    assert "未採点 2 件" in out and f"文字 {len(TEXTS['T0']) + len(TEXTS['T1'])} " in out


def test_a_document_split_into_sections_is_scored_once_as_its_sections_joined(corpus_path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    dest = tmp_path / "lake"
    _run(corpus_path, dest, "--limit", "0")
    engine = corpus.open_engine(corpus_path)
    split = {"results": "値上げが進んだ", "outlook": "今後の見通し 強気"}
    corpus.add(engine, Document(Source.TDNET, "T0", "11110", "quarterly", datetime(2026, 11, 10, 15, 0, tzinfo=JST),
                                "split-2", split))
    corpus.add(engine, Document(Source.TDNET, "T3", "44440", "quarterly", datetime(2026, 11, 11, 15, 0, tzinfo=JST),
                                "split-2", {"results": "増収", "notes": "該当事項はありません。"}))
    seen: list[dict] = []

    _run(corpus_path, dest, "--limit", "0", seen=seen)

    assert [s["input"] for s in seen] == ["増収\n該当事項はありません。", TEXTS["T1"]]
    got = lake.read(tanshin.SOURCE, pd.Timestamp("2027-01-01", tz="UTC"), root=dest)
    assert set(got.loc[got["key"] == "T3", "input_sha256"]) == {corpus.sha256("増収\n該当事項はありません。")}
    (doc,) = [d for d in corpus.latest_documents(engine, Source.TDNET) if d.doc_id == "T0"]
    assert doc.chars == len(TEXTS["T0"]) and corpus.document_text(engine, doc) == TEXTS["T0"]


def test_the_question_set_and_the_request_stay_what_the_stored_scores_used() -> None:
    sent = json.dumps(request_body("本文", tanshin.QUESTIONS), ensure_ascii=False)
    assert tanshin.QUESTION_SET == "0d440d317e11"
    assert corpus.sha256(sent) == "3cc174cdf54d6fd5a633843788d519f175169c6671298a6a3c8a382d0a0e91a4"
