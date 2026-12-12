from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import event, text

from app import corpus
from app.corpus import JST, Document, Source
from app.corpus.plain import prose


def _doc(doc_id: str, at: str, sections: dict[str, str], *, code: str = "72030", extractor: str = "x-1",
         source: Source = Source.EDINET) -> Document:
    return Document(source, doc_id, code, "annual", datetime.fromisoformat(at).replace(tzinfo=JST), extractor, sections)


@pytest.fixture
def engine(tmp_path: Path):
    e = corpus.open_engine(tmp_path / "corpus.db")
    corpus.add(e, _doc("S1", "2025-06-20 15:00", {"BusinessRisksTextBlock": "原材料の価格転嫁が遅れた。為替の影響も受けた。"}))
    corpus.add(e, _doc("S2", "2026-06-19 15:00", {
        "BusinessRisksTextBlock": "人手不足で受注を断った。",
        "DescriptionOfBusinessTextBlock": "自動車を作り、価格転嫁を進めている。",
    }))
    corpus.add(e, _doc("S3", "2026-06-25 09:00", {"BusinessRisksTextBlock": "為替の変動が利益を押し下げる。"}, code="27020"))
    return e


def _ids(hits) -> list[tuple[str, str]]:
    return [(h.doc_id, h.section) for h in hits]


def test_adding_the_same_document_again_adds_nothing(engine) -> None:
    again = _doc("S1", "2025-06-20 15:00", {"BusinessRisksTextBlock": "原材料の価格転嫁が遅れた。為替の影響も受けた。"})
    assert corpus.add(engine, again) == 0
    assert corpus.sizes(engine) == {"sections": 4, "indexed": 4}
    assert corpus.extracted(engine, Source.EDINET, "x-1") == {"S1", "S2", "S3"}
    assert corpus.extracted(engine, Source.TDNET, "x-1") == set()


def test_a_new_extractor_adds_rows_and_only_the_newest_is_read_and_searched(engine) -> None:
    corpus.add(engine, _doc("S1", "2025-06-20 15:00", {"BusinessRisksTextBlock": "直した抽出器の文章。価格改定を進めた。"},
                            extractor="x-2"))

    assert corpus.sizes(engine) == {"sections": 5, "indexed": 4}
    risks = {e.doc_id: e for e in corpus.latest(engine, Source.EDINET, "BusinessRisksTextBlock")}
    assert risks["S1"].extractor == "x-2" and risks["S1"].chars == len("直した抽出器の文章。価格改定を進めた。")
    assert corpus.text_of(engine, risks["S1"]) == "直した抽出器の文章。価格改定を進めた。"
    assert _ids(corpus.search("価格改定", engine=engine)) == [("S1", "BusinessRisksTextBlock")]
    assert "S1" not in {h.doc_id for h in corpus.search("価格転嫁", engine=engine)}
    assert "S1" not in {h.doc_id for h in corpus.search("為替", engine=engine)}


def _latest_rows(engine) -> int:
    with engine.connect() as conn:
        return conn.scalar(text("SELECT count(*) FROM latest_sections"))


def test_a_new_extractor_with_new_section_names_replaces_the_whole_document(engine) -> None:
    corpus.add(engine, _doc("S2", "2026-06-19 15:00", {"Results": "人手不足で受注を断った。", "Outlook": "価格転嫁を進める。"},
                            extractor="x-2"))

    assert [(e.section, e.extractor) for e in corpus.document("S2", engine=engine)] == [("Results", "x-2"), ("Outlook", "x-2")]
    assert _ids(corpus.search("人手不足", engine=engine)) == [("S2", "Results")]
    assert corpus.latest(engine, Source.EDINET, "DescriptionOfBusinessTextBlock") == []
    assert [e.doc_id for e in corpus.latest(engine, Source.EDINET, "BusinessRisksTextBlock")] == ["S3", "S1"]
    assert corpus.sizes(engine) == {"sections": 6, "indexed": 4} and _latest_rows(engine) == 4


def test_a_document_with_only_the_old_extractor_keeps_reading_it(engine) -> None:
    corpus.add(engine, _doc("S2", "2026-06-19 15:00", {"Results": "人手不足で受注を断った。"}, extractor="x-2"))

    assert [e.extractor for e in corpus.document("S1", engine=engine)] == ["x-1"]
    assert _ids(corpus.search("為替", engine=engine)) == [("S3", "BusinessRisksTextBlock"), ("S1", "BusinessRisksTextBlock")]


def test_a_new_extractor_with_no_sections_leaves_the_old_one_readable(engine) -> None:
    assert corpus.add(engine, _doc("S2", "2026-06-19 15:00", {"Results": ""}, extractor="x-2")) == 0

    assert "S2" in corpus.extracted(engine, Source.EDINET, "x-2")
    assert [e.section for e in corpus.document("S2", engine=engine)] == ["BusinessRisksTextBlock", "DescriptionOfBusinessTextBlock"]
    assert corpus.sizes(engine) == {"sections": 4, "indexed": 4} and _latest_rows(engine) == 4


def test_going_back_to_an_older_extractor_puts_its_rows_back_in_the_index(engine) -> None:
    corpus.add(engine, _doc("S2", "2026-06-19 15:00", {"Results": "直した版の文章。"}, extractor="x-2"))
    corpus.add(engine, _doc("S2", "2026-06-19 15:00", {"Outlook": "古い版に足した章。"}))

    assert [e.section for e in corpus.document("S2", engine=engine)] == [
        "BusinessRisksTextBlock", "DescriptionOfBusinessTextBlock", "Outlook",
    ]
    assert _ids(corpus.search("人手不足", engine=engine)) == [("S2", "BusinessRisksTextBlock")]
    assert corpus.search("直した版", engine=engine) == []
    assert corpus.sizes(engine)["indexed"] == _latest_rows(engine) == 5


OLD_TRIGGER = (
    "CREATE TRIGGER sections_latest_only AFTER INSERT ON sections BEGIN "
    "INSERT INTO sections_fts(sections_fts, rowid, text) "
    "SELECT 'delete', s.id, s.text FROM sections s WHERE s.id = ("
    "SELECT max(p.id) FROM sections p WHERE p.source = new.source AND p.doc_id = new.doc_id "
    "AND p.section = new.section AND p.id < new.id); "
    "INSERT INTO sections_fts(rowid, text) VALUES (new.id, new.text); END"
)


def test_reopening_a_corpus_made_with_the_per_section_trigger_replaces_it(engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER sections_latest_only")
        conn.exec_driver_sql(OLD_TRIGGER)
    again = corpus.open_engine(Path(engine.url.database))
    assert corpus.sizes(again) == {"sections": 4, "indexed": 4}
    corpus.add(again, _doc("S1", "2025-06-20 15:00", {"Results": "新しい版。"}, extractor="x-2"))
    assert corpus.sizes(again)["indexed"] == _latest_rows(again) == 4


def test_latest_lists_newest_first_and_cuts_by_since(engine) -> None:
    got = corpus.latest(engine, Source.EDINET, "BusinessRisksTextBlock", since=date(2026, 1, 1))
    assert [e.doc_id for e in got] == ["S3", "S2"]
    assert got[0].available_at == datetime(2026, 6, 25, 9, 0, tzinfo=JST)
    assert got[0].sha256 == corpus.sha256("為替の変動が利益を押し下げる。")


def test_search_finds_three_or_more_characters_through_the_index_and_shorter_ones_by_scan(engine) -> None:
    assert _ids(corpus.search("価格転嫁", engine=engine)) == [("S2", "DescriptionOfBusinessTextBlock"), ("S1", "BusinessRisksTextBlock")]
    assert _ids(corpus.search("為替", engine=engine)) == [("S3", "BusinessRisksTextBlock"), ("S1", "BusinessRisksTextBlock")]
    assert _ids(corpus.search("為替 価格転嫁", engine=engine)) == [("S1", "BusinessRisksTextBlock")]
    assert corpus.search("見つからない言葉", engine=engine) == []


def test_search_never_returns_what_was_not_yet_disclosed_at_as_of(engine) -> None:
    as_of = datetime(2026, 6, 19, 6, 0, tzinfo=timezone.utc)
    assert _ids(corpus.search("価格転嫁", as_of=as_of, engine=engine)) == [("S2", "DescriptionOfBusinessTextBlock"), ("S1", "BusinessRisksTextBlock")]
    before = datetime(2026, 6, 19, 14, 59, tzinfo=JST)
    assert _ids(corpus.search("価格転嫁", as_of=before, engine=engine)) == [("S1", "BusinessRisksTextBlock")]
    with pytest.raises(ValueError):
        corpus.search("価格転嫁", as_of=datetime(2026, 6, 19), engine=engine)


def test_search_filters_by_code_section_and_dates(engine) -> None:
    assert _ids(corpus.search("為替", code="27020", engine=engine)) == [("S3", "BusinessRisksTextBlock")]
    assert _ids(corpus.search("価格転嫁", section="BusinessRisksTextBlock", engine=engine)) == [("S1", "BusinessRisksTextBlock")]
    assert _ids(corpus.search("為替", since=date(2026, 6, 25), engine=engine)) == [("S3", "BusinessRisksTextBlock")]
    assert _ids(corpus.search("為替", until=date(2026, 6, 24), engine=engine)) == [("S1", "BusinessRisksTextBlock")]
    assert len(corpus.search("為替", limit=1, engine=engine)) == 1


def test_search_returns_an_excerpt_around_the_hit(engine) -> None:
    body = "前置き。" * 40 + "人手不足が続く。" + "後書き。" * 40
    corpus.add(engine, _doc("S4", "2026-07-01 15:00", {"BusinessRisksTextBlock": body}))
    (hit,) = corpus.search("人手不足が", engine=engine)
    assert "人手不足が続く" in hit.snippet and hit.snippet.startswith("…") and hit.snippet.endswith("…")
    assert len(hit.snippet) < len(body)
    assert (hit.code, hit.doc_type, hit.source) == ("72030", "annual", Source.EDINET)


def test_rows_are_never_rewritten(engine) -> None:
    with engine.begin() as conn, pytest.raises(Exception, match="append only"):
        conn.execute(text("UPDATE sections SET text = 'x'"))
    with engine.begin() as conn, pytest.raises(Exception, match="append only"):
        conn.execute(text("DELETE FROM sections"))


def test_add_refuses_rows_off_the_shape(engine) -> None:
    with pytest.raises(ValueError):
        corpus.add(engine, _doc("S9", "2026-01-01 00:00", {"a": "b"}, code="7203"))
    with pytest.raises(ValueError):
        corpus.add(engine, Document(Source.EDINET, "S9", "72030", "annual", datetime(2026, 1, 1), "x-1", {"a": "b"}))
    assert "S9" not in corpus.extracted(engine, Source.EDINET, "x-1")


def test_a_document_with_no_text_is_recorded_so_it_is_not_read_again(engine) -> None:
    assert corpus.add(engine, _doc("S5", "2026-07-01 15:00", {"BusinessRisksTextBlock": ""})) == 0
    assert "S5" in corpus.extracted(engine, Source.EDINET, "x-1")


def test_search_needs_an_existing_corpus(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        corpus.read_engine(tmp_path / "none.db")


def test_prose_drops_tables_scripts_and_footnotes() -> None:
    html = (
        "<html><head><script>var x;</script></head><body><h3>１ 【事業等のリスク】</h3>"
        "<p>為替の影響を受ける。</p><table><tr><td>売上高</td><td>1,234</td></tr></table>"
        "<p>(注) 金額は消費税を含まない。</p><p>（注）１．表の注記。</p><p>今後も注視する。</p></body></html>"
    )
    assert prose(html) == "１ 【事業等のリスク】\n為替の影響を受ける。\n今後も注視する。"


def test_document_reads_through_the_source_and_doc_id_index(engine) -> None:
    seen: list[tuple[str, tuple]] = []

    def capture(conn, cursor, statement, params, context, executemany) -> None:
        seen.append((statement, params))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        corpus.document("S2", as_of=datetime(2026, 7, 1, tzinfo=JST), engine=engine)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    statement, params = next((s, p) for s, p in seen if "FROM sections" in s)
    with engine.connect() as conn:
        plan = [r[-1] for r in conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", params)]
    outer = next(p for p in plan if p.startswith(("SCAN sections ", "SEARCH sections ")) or p == "SCAN sections")
    assert outer.startswith("SEARCH sections") and outer.endswith("sqlite_autoindex_sections_1 (source=? AND doc_id=?)"), plan


def test_a_writer_waits_for_the_lock_and_skips_without_writing_while_another_process_holds_it(tmp_path: Path,
                                                                                              monkeypatch, capsys) -> None:
    import fcntl
    import subprocess
    import sys

    path = tmp_path / "corpus.db"
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, sys, time; f = open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)",
         f"{path}.lock"], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        monkeypatch.setattr(corpus, "WRITE_LOCK_WAIT_SEC", 0.2)
        monkeypatch.setattr(corpus, "WRITE_LOCK_POLL_SEC", 0.05)
        with pytest.raises(SystemExit) as stop:
            corpus.open_engine(path)
        assert stop.value.code == 0
        assert "busy" in capsys.readouterr().out
        assert not path.exists()
    finally:
        holder.kill()
        holder.wait()

    first = corpus.open_engine(path)
    assert corpus.open_engine(path) is not first
    with open(f"{path}.lock", "a") as other:
        with pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
