from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app import corpus
from app.corpus import JST, Document, Source
from app.corpus.tanshin_sections import split
from tools.corpus import tanshin_headings

TEXT = "１．経営成績等の概況\n（１）経営成績に関する説明\n売上が増えた。\n（セグメント別の状況）\n小売が伸びた。"


def test_counts_headings_by_document_and_shows_which_section_they_start(tmp_path: Path, capsys) -> None:
    path = tmp_path / "corpus.db"
    engine = corpus.open_engine(path)
    for i in range(2):
        corpus.add(engine, Document(Source.TDNET, f"T{i}", "11110", "quarterly", datetime(2026, 11, 10, tzinfo=JST),
                                    "split-2", split(TEXT)))
    corpus.add(engine, Document(Source.EDINET, "S1", "11110", "annual", datetime(2026, 6, 1, tzinfo=JST), "e-1",
                                {"BusinessRisksTextBlock": "（有報の見出し）\n本文。"}))

    assert tanshin_headings.main(["--corpus", str(path), "--min-docs", "2"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "書類 2 通"
    assert sorted(out[1:]) == ["2\t-\tセグメント別の状況", "2\tresults\t経営成績に関する説明", "2\tresults\t経営成績等の概況"]

    assert tanshin_headings.main(["--corpus", str(path), "--min-docs", "2", "--unmapped"]) == 0
    assert capsys.readouterr().out.splitlines()[1:] == ["2\t-\tセグメント別の状況"]
