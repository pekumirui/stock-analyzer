from __future__ import annotations

import json
from dataclasses import replace

import pytest

from app.literature import db, store, venues
from app.literature.arxiv import is_withdrawn
from app.literature.db import IdKind, State, TextSource
from app.literature.markdown import Section
from app.literature.store import Record, Tag

LONG = "Machine Learning and the Cross-Section of Stock Returns"
ARXIV = Record({IdKind.ARXIV: "2612.00001"}, LONG, ("Taro Yamada", "Jane Doe"), "We rank stocks.", "2026-12-01", "arxiv",
               landing_url="https://arxiv.org/abs/2612.00001", arxiv_version=1)
JOURNAL = Record({IdKind.DOI: "https://doi.org/10.1/JF.1", IdKind.OPENALEX: "https://openalex.org/w9"},
                 "Machine learning and the cross‐section of stock returns", ("Yamada, Taro",), "", "2027-02", "jf",
                 landing_url="https://doi.org/10.1/jf.1")


@pytest.fixture(autouse=True)
def _two_venues(tmp_path, monkeypatch):
    path = tmp_path / "venues.json"
    path.write_text(json.dumps([
        {"key": "jf", "name": "Journal of Finance", "via": "openalex", "since": "2024-01-01", "ids": ["S5353659"]},
        {"key": "arxiv", "name": "arXiv", "via": "arxiv", "since": "2024-01-01", "ids": ["cat:q-fin.*"]},
    ]), encoding="utf-8")
    monkeypatch.setattr(venues, "LITERATURE_VENUES_PATH", path)
    venues.venues.cache_clear()
    yield
    venues.venues.cache_clear()


def _judge(engine, work_id: int, relevance: float = 0.9, tags: dict[str, Tag] | None = None) -> State:
    return store.save_judgement(engine, work_id, relevance, tags or {}, question_set="q", model="m")


def _ready(engine, record: Record, *sections: Section) -> int:
    work_id = store.put_record(engine, record).work_id
    _judge(engine, work_id)
    store.save_text(engine, work_id, sections or (Section("1 Intro", "body", "Momentum pays."),), TextSource.ARXIV_HTML)
    return work_id


@pytest.mark.parametrize("again", [
    replace(ARXIV, ids={IdKind.ARXIV: "arXiv:2612.00001v3"}, title="Renamed"),
    replace(ARXIV, ids={IdKind.DOI: "10.48550/arXiv.2612.00001"}, title="Renamed"),
    JOURNAL,
])
def test_the_same_paper_is_stored_once(engine, again) -> None:
    first = store.put_record(engine, ARXIV)
    second = store.put_record(engine, again)
    assert first.created and not second.created and second.work_id == first.work_id
    assert store.search(engine, states=tuple(State)).total == 1


@pytest.mark.parametrize("other", [
    replace(JOURNAL, authors=("Hanako Suzuki",)),
    replace(JOURNAL, title="Stock Returns"),
    replace(ARXIV, ids={IdKind.ARXIV: "2612.00002"}),
])
def test_papers_that_only_look_alike_stay_apart(engine, other) -> None:
    store.put_record(engine, ARXIV)
    assert store.put_record(engine, other).created


def test_the_journal_names_the_paper_and_arxiv_fills_the_gaps(engine) -> None:
    work_id = store.put_record(engine, JOURNAL).work_id
    store.put_record(engine, ARXIV)
    got = store.work(engine, work_id)
    assert (got.work.venue_name, got.work.published, got.work.landing_url) == ("Journal of Finance", "2027-02", JOURNAL.landing_url)
    assert got.work.abstract == "We rank stocks." and got.work.arxiv_version == 1
    assert dict(got.ids) == {IdKind.ARXIV: ("2612.00001",), IdKind.DOI: ("10.1/jf.1",), IdKind.OPENALEX: ("W9",)}


def test_two_rows_found_to_be_one_paper_join_the_one_further_along(engine) -> None:
    other = store.put_record(engine, replace(JOURNAL, title="Working title")).work_id
    ready = _ready(engine, ARXIV)

    store.put_record(engine, replace(ARXIV, ids={IdKind.ARXIV: "2612.00001", IdKind.DOI: "10.1/jf.1"}))

    assert store.work(engine, other) is None
    got = store.work(engine, ready)
    assert got.work.state is State.READY and got.ids[IdKind.OPENALEX] == ("W9",)
    assert store.search(engine, "Working").total == 0 and store.search(engine, "Momentum").total == 1


@pytest.mark.parametrize(("relevance", "state"), [(0.1, State.REJECTED), (0.15, State.BORDERLINE), (0.69, State.BORDERLINE), (0.7, State.WANTED)])
def test_a_title_alone_has_to_be_surer_to_be_listed(engine, relevance, state) -> None:
    work_id = store.put_record(engine, JOURNAL).work_id
    assert _judge(engine, work_id, relevance) is state


def test_an_abstract_that_arrives_later_is_judged_again(engine) -> None:
    work_id = store.put_record(engine, JOURNAL).work_id
    assert _judge(engine, work_id, 0.6) is State.BORDERLINE
    assert store.awaiting_judgement(engine, "q", "m") == []

    store.put_record(engine, ARXIV)

    assert [w.work_id for w in store.awaiting_judgement(engine, "q", "m")] == [work_id]
    assert _judge(engine, work_id, 0.6) is State.WANTED


def test_a_new_line_lists_what_was_left_borderline_and_nothing_else(engine, monkeypatch) -> None:
    works = {}
    monkeypatch.setattr(store, "WANTED_BY_TITLE_FROM", 1.1)
    for n, (relevance, abstract) in enumerate([(0.97, ""), (0.6, ""), (0.4, "We rank stocks."), (0.05, "")]):
        works[relevance] = store.put_record(engine, replace(
            JOURNAL, ids={IdKind.OPENALEX: f"W{n + 50}"}, title=f"Paper number {n} on the returns of stocks", abstract=abstract)).work_id
        _judge(engine, works[relevance], relevance)
    refused = store.put_record(engine, replace(JOURNAL, ids={IdKind.OPENALEX: "W99"}, title="A paper the judge refused to read at all")).work_id
    for _ in range(store.MAX_FAILURES):
        store.record_failure(engine, refused, "safety", give_up=State.BORDERLINE)
    monkeypatch.undo()

    assert store.settle_borderline(engine) == 1
    assert store.settle_borderline(engine) == 0

    states = {i: store.work(engine, i).work.state for i in (*works.values(), refused)}
    assert states == {works[0.97]: State.WANTED, works[0.6]: State.BORDERLINE, works[0.4]: State.BORDERLINE,
                      works[0.05]: State.REJECTED, refused: State.BORDERLINE}


def test_an_arxiv_number_found_later_opens_a_paper_without_text(engine) -> None:
    work_id = store.put_record(engine, replace(JOURNAL, abstract="We rank stocks.")).work_id
    _judge(engine, work_id)
    store.mark_no_text(engine, work_id, "PDF が無い")
    store.put_record(engine, ARXIV)
    assert [w.arxiv for w in store.awaiting_text(engine)] == ["2612.00001"]


def test_search_matches_words_short_words_and_case_but_not_references(engine) -> None:
    work_id = _ready(engine, ARXIV, Section("1 Intro", "body", "The AI model beats the market.\n業績を予想する。"),
                     Section("References", "references", "Zebrafish and Quagga (1999)"))
    store.put_record(engine, replace(ARXIV, ids={IdKind.ARXIV: "2612.00009"}, title="Not judged yet", abstract="The AI model."))

    (hit,) = store.search(engine, "MODEL AI").hits
    assert (hit.work.work_id, hit.seq, hit.section) == (work_id, 1, "1 Intro") and "AI model" in hit.snippet
    assert store.search(engine, "業績").total == 1 and store.search(engine, "cross-section").hits[0].seq == 0
    assert store.search(engine, "Zebrafish").total == 0 and store.search(engine, "Qu").total == 0
    assert store.search(engine, "100% \"AI").total == 0
    assert store.section(engine, work_id, 2).text.startswith("Zebrafish")


def test_the_list_is_newest_first_and_narrows(engine) -> None:
    old = store.put_record(engine, replace(ARXIV, published="2025-03-01")).work_id
    new = store.put_record(engine, replace(ARXIV, ids={IdKind.ARXIV: "2612.00002"}, title="Second")).work_id
    _judge(engine, old, tags={"target": Tag("earnings", 0.7)})
    _judge(engine, new, tags={"target": Tag("earnings", 0.5)})

    def ids(**kw) -> list[int]:
        return [h.work.work_id for h in store.search(engine, **kw).hits]

    assert ids() == [new, old] and ids(limit=1, offset=1) == [old]
    assert ids(year=2025) == [old] and ids(venue="jf") == [] and ids(tags={"target": "earnings"}) == [old]
    _judge(engine, old, tags={"target": Tag("volatility", 0.9)})
    assert ids(tags={"target": "earnings"}) == [] and ids(tags={"target": "volatility"}) == [old]


def test_a_pdf_can_be_attached_to_a_paper_without_text(engine) -> None:
    work_id = store.put_record(engine, JOURNAL).work_id
    with pytest.raises(ValueError, match="付けられない"):
        store.attach_pdf(engine, work_id, b"%PDF-1.7")
    _judge(engine, work_id, 0.3)
    with pytest.raises(ValueError, match="PDF ではない"):
        store.attach_pdf(engine, work_id, b"<html>")

    assert store.attach_pdf(engine, work_id, b"%PDF-1.7") is State.HAS_PDF
    reader = db.read_engine()
    assert (db.work_dir(reader, work_id) / store.ORIGINAL_PDF).read_bytes() == b"%PDF-1.7"
    assert store.work(reader, work_id).has_original_pdf


@pytest.mark.parametrize(("comment", "expected"), [
    ("This paper has been withdrawn by the author due to an error", True),
    ("Withdrawn by the authors", True),
    ("arXiv admin note: submission has been withdrawn by arXiv administrators", True),
    ("The authors have withdrawn this paper due to calibration errors", True),
    ("v3: correction notice added. Section V withdrawn. 7 pages", False),
    ("30 pages. All numerical results are withdrawn pending a corrected analysis", False),
    ("Second author has withdrawn from the project", False),
    ("", False),
])
def test_only_a_withdrawn_paper_is_marked(comment, expected) -> None:
    assert is_withdrawn(comment) is expected
