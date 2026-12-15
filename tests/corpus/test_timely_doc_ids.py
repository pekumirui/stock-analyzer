from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from app import corpus
from app.corpus import JST, Document, Source, timely
from tools.corpus import timely_doc_ids

OLD = {"140120260212558113": timely.EXTRACTOR, "081220261211595196": timely.ZIP_EXTRACTOR}


def _add(engine, doc_id: str, extractor: str, text: str, source: Source = Source.TIMELY) -> None:
    corpus.add(engine, Document(source, doc_id, "98280", "borrowing", datetime(2026, 2, 13, 19, tzinfo=JST), extractor,
                                {timely.SECTION: text}))


@pytest.fixture
def made(tmp_path: Path) -> tuple[Path, Path]:
    path, dest = tmp_path / "corpus.db", tmp_path / "timely"
    engine = corpus.open_engine(path)
    for doc_id, extractor in OLD.items():
        _add(engine, doc_id, extractor, f"資金の借入に関するお知らせ {doc_id}")
    _add(engine, "20211215452790", timely.HTML_EXTRACTOR, "配当予想の修正 20211215452790")
    _add(engine, "081220261211500009", "tanshin-zip-1", "決算短信の添付資料", Source.TDNET)
    engine.dispose()
    folder = dest / "9828"
    folder.mkdir(parents=True)
    (folder / "140120260212558113.pdf").write_bytes(b"%PDF a")
    (folder / "140120260101000001.pdf").write_bytes(b"%PDF b")
    (folder / "20260101000001.pdf").write_bytes(b"%PDF b")
    (folder / "140120260101000002.pdf").write_bytes(b"%PDF c")
    (folder / "20260101000002.pdf").write_bytes(b"%PDF other")
    return path, dest


def _run(path: Path, dest: Path, *extra: str) -> int:
    return timely_doc_ids.main(["--corpus", str(path), "--dest", str(dest), *extra])


def _ids(path: Path) -> dict[str, set[str]]:
    con = sqlite3.connect(path)
    try:
        return {t: {r[0] for r in con.execute(f"SELECT source || ':' || doc_id FROM {t}")}  # nosec B608
                for t in ("sections", "extractions", "documents")}
    finally:
        con.close()


def test_dry_run_counts_and_writes_nothing(made, capsys) -> None:
    path, dest = made
    before, files = _ids(path), sorted(p.name for p in dest.rglob("*.pdf"))
    assert _run(path, dest) == 0
    out = capsys.readouterr().out
    assert "corpus sections=2 extractions=2 documents=2 prefixes=0812:1,1401:1" in out
    assert "pdfs rename=1 duplicate_same=1 duplicate_differ=1" in out
    assert _ids(path) == before and sorted(p.name for p in dest.rglob("*.pdf")) == files


def test_apply_moves_timely_ids_to_14_digits_and_keeps_search_and_append_only(made, capsys) -> None:
    path, dest = made
    assert _run(path, dest, "--apply") == 0
    assert "timely_doc_ids apply=True sections=2 extractions=2 documents=2" in capsys.readouterr().out
    want = {"timely:20260212558113", "timely:20261211595196", "timely:20211215452790", "tdnet:081220261211500009"}
    assert _ids(path) == {"sections": want, "extractions": want, "documents": want}
    engine = corpus.read_engine(path)
    assert [h.doc_id for h in corpus.search("資金の借入", engine=engine)] == ["20261211595196", "20260212558113"]
    assert corpus.document("20260212558113", engine=engine)[0].extractor == timely.EXTRACTOR
    con = sqlite3.connect(path)
    try:
        con.execute("INSERT INTO sections_fts(sections_fts) VALUES('integrity-check')")
        assert con.execute("SELECT count(*) FROM sections_fts_docsize").fetchone() == \
            con.execute("SELECT count(*) FROM latest_sections").fetchone()
        with pytest.raises(sqlite3.IntegrityError, match="append only"):
            con.execute("UPDATE sections SET doc_id = 'x'")
    finally:
        con.close()
    assert sorted(p.name for p in dest.rglob("*.pdf")) == [
        "140120260101000002.pdf", "20260101000001.pdf", "20260101000002.pdf", "20260212558113.pdf"]
    assert _run(path, dest, "--apply") == 0
    assert "sections=0 extractions=0 documents=0" in capsys.readouterr().out
    with sqlite3.connect(path) as con:
        assert con.execute("SELECT count(*) FROM sections_fts_docsize").fetchone()[0] == 4


def test_apply_stops_when_the_same_disclosure_is_also_in_with_14_digits(made, capsys) -> None:
    path, dest = made
    engine = corpus.open_engine(path)
    _add(engine, "20260212558113", timely.HTML_EXTRACTOR, "同じ開示")
    before = _ids(path)
    assert _run(path, dest, "--apply") == 1
    assert "stopped=collision" in capsys.readouterr().out
    assert _ids(path) == before
