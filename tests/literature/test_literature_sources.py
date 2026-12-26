from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO

import pypdfium2
import pytest

from app import config
from app.literature import citations, db, openalex, store
from app.literature.db import IdKind, State
from app.literature.venues import chosen, venues
from deploy.alert_patterns import should_page
from jobs.literature import literature

from tests.literature.world import Paper, Work

TITLE = "Machine Learning and the Cross-Section of Stock Returns"
WEEKLY = ("--venues", "openalex,jalc")
JOURNALS = ("--venues", "openalex")
TODAY = f"{datetime.now(timezone.utc):%Y-%m-%d}"


def _pdf(pages: int = 1) -> bytes:
    document, out = pypdfium2.PdfDocument.new(), BytesIO()
    for _ in range(pages):
        document.new_page(200, 200)
    document.save(out)
    return out.getvalue()


def _japanese(doi: str, title: str, journal: str = "jafee", updated: str = TODAY, **more: object) -> dict:
    return {
        "journal": journal, "doi": doi, "url": f"https://doi.org/{doi}", "updated_date": updated,
        "title_list": [{"lang": "en", "title": "An English title"}, {"lang": "ja", "title": title}],
        "creator_list": [{"names": [{"lang": "en", "last_name": "YAMADA", "first_name": "Hanako"},
                                    {"lang": "ja", "last_name": "山田", "first_name": "花子"}]}],
        "publication_date": {"publication_year": "2026", "publication_month": "03"},
        "relation_list": [{"relation": "fullTextPdf", "content": "https://www.jstage.jst.go.jp/a/_pdf"}], **more,
    }


def _works(engine) -> dict[str, store.Work]:
    return {h.work.title: h.work for h in store.search(engine, states=tuple(State), limit=100).hits}


def _states(engine) -> dict[str, State]:
    return {title: work.state for title, work in _works(engine).items()}


def test_a_journal_paper_goes_from_the_list_to_its_stored_pdf(world, engine) -> None:
    pdf = _pdf()
    world.works = [Work("W1", "R&amp;D and <i>Stock</i> Returns", abstract="Abstract We rank stocks. " + "It pays. " * 20,
                        published="2026-11-01", precision="month", doi="https://doi.org/10.1/JF.1", pdf=pdf)]

    assert world.run(*JOURNALS) == 0

    (work,) = _works(engine).values()
    assert (work.title, work.authors, work.published) == ("R&D and Stock Returns", ("Hanako Yamada",), "2026-11")
    assert work.venue_name == "Journal of Finance" and work.landing_url == "https://doi.org/10.1/JF.1"
    assert work.abstract.startswith("We rank stocks. It pays.") and work.state is State.HAS_PDF
    assert (db.work_dir(engine, work.work_id) / store.ORIGINAL_PDF).read_bytes() == pdf
    assert store.work_id_of(engine, IdKind.DOI, "10.1/jf.1") == store.work_id_of(engine, IdKind.OPENALEX, "W1") == work.work_id


def test_only_papers_of_the_listed_places_since_2024_are_taken(world, engine) -> None:
    world.works = [
        Work("W1", "A paper on stocks"), Work("W2", "Issue information", kind="paratext"), Work("W3", "Cover and Front matter", authors=()),
        Work("W4", "An old paper", published="2023-12-31"), Work("W5", "Another journal", source="S1"),
        Work("W6", "Stocks at a large conference", source="S4363608991"), Work("W7", "Parsing trees", source="S4363608991", abstract=""),
    ]
    world.run(*JOURNALS, "--steps", "collect")
    assert set(_states(engine)) == {"A paper on stocks", "Stocks at a large conference"}


def test_a_long_list_is_read_to_the_end_and_reading_it_again_changes_nothing(world, engine, monkeypatch) -> None:
    monkeypatch.setattr(openalex, "PAGE", 2)
    world.works = [Work(f"W{n}", f"Paper number {n} on stock returns") for n in range(5)]
    world.japanese = [_japanese("10.1/a", "株式の論文")]
    world.run(*WEEKLY)
    before, asked = _works(engine), len(world.asked)
    assert len(before) == 6

    world.run(*WEEKLY)

    assert _works(engine) == before and len(world.asked) == asked


@pytest.mark.parametrize("journal", [
    Work("W1", TITLE, arxiv="2612.00001", authors=("H. Suzuki",)),
    Work("W1", TITLE.upper()),
])
@pytest.mark.parametrize("order", [("arxiv", "openalex"), ("openalex", "arxiv")])
def test_the_arxiv_and_journal_versions_are_one_paper_read_from_arxiv(world, engine, journal, order) -> None:
    world.works, world.papers = [journal], [Paper("2612.00001", TITLE)]
    for place in order:
        world.run("--venues", place, "--steps", "collect")
    world.run("--steps", "judge,fetch,pdf")
    (work,) = _works(engine).values()
    assert (work.title, work.venue, work.arxiv_version, work.state) == (journal.title, "jf", 1, State.READY)


def test_a_paper_known_to_be_on_arxiv_is_read_there_even_without_a_version(world, engine) -> None:
    world.works = [Work("W1", TITLE, arxiv="2612.00001", pdf=_pdf())]
    world.papers = [Paper("2612.00001", TITLE)]
    world.run(*JOURNALS)
    assert _states(engine) == {TITLE: State.READY} and not [p for p in world.got if "W1.pdf" in p]


@pytest.mark.parametrize("bad", [b"<html>sign in</html>", b"%PDF-1.7 cut off", _pdf(3)], ids=["html", "broken", "pages"])
def test_a_pdf_that_cannot_be_used_is_not_bought_twice(world, engine, monkeypatch, bad) -> None:
    monkeypatch.setattr("app.literature.fetch.MAX_PAGES", 2)
    world.works = [Work("W1", TITLE, pdf=bad)]
    world.run(*JOURNALS)
    world.run(*JOURNALS)
    assert _states(engine) == {TITLE: State.NO_TEXT} and len([p for p in world.got if p.endswith(".pdf")]) == 1


def test_a_pdf_over_the_size_limit_is_dropped(world, engine, monkeypatch) -> None:
    monkeypatch.setattr(openalex, "MAX_PDF_BYTES", 100)
    world.works = [Work("W1", TITLE, pdf=_pdf())]
    world.run(*JOURNALS)
    assert _states(engine) == {TITLE: State.NO_TEXT} and "100 バイト" in _works(engine)[TITLE].fail_reason


def test_a_paper_without_a_pdf_is_listed_and_picked_up_when_one_appears(world, engine) -> None:
    world.works = [Work("W1", TITLE)]
    world.run(*JOURNALS)
    assert _states(engine) == {TITLE: State.NO_TEXT} and not [p for p in world.got if p.endswith(".pdf")]

    world.works[0].pdf = _pdf()
    world.run(*JOURNALS)
    assert _states(engine) == {TITLE: State.HAS_PDF}


def test_pdfs_stop_before_the_free_dollar_runs_out_and_the_next_day_goes_on(world, engine, capsys) -> None:
    world.works = [Work(f"W{n}", f"Paper number {n} on stock returns", pdf=_pdf()) for n in range(4)]
    world.run(*JOURNALS, "--steps", "collect,judge")
    world.left = openalex.KEPT_FOR_LISTS_USD + 0.025
    world.run("--steps", "fetch,pdf")
    out = capsys.readouterr().out
    assert sorted(_states(engine).values()) == [State.HAS_PDF] * 2 + [State.WANTED] * 2 and world.left >= openalex.KEPT_FOR_LISTS_USD
    assert "無料枠" in out and not any(should_page("batch", line) for line in out.splitlines())

    world.left = 1.0
    world.run("--steps", "fetch,pdf")
    assert set(_states(engine).values()) == {State.HAS_PDF}


def test_a_spent_dollar_ends_the_reading_without_losing_what_was_there(world, engine, capsys) -> None:
    world.left, world.works, world.japanese = 0.0, [Work("W1", TITLE)], [_japanese("10.1/a", "株式の論文")]
    assert world.run(*WEEKLY) == 0
    assert set(_states(engine)) == {"株式の論文"} and "無料枠" in capsys.readouterr().out


@pytest.mark.parametrize("status", [403, 429, 500])
def test_trouble_at_openalex_leaves_arxiv_running_and_never_shows_the_key(world, engine, capsys, status) -> None:
    world.works = [Work(f"W{n}", f"Paper number {n} on stock returns", pdf=_pdf()) for n in range(4)]
    world.papers = [Paper("2612.00001", TITLE)]
    world.run("--venues", "openalex,arxiv", "--steps", "collect,judge")
    world.refuse = {".pdf": status}

    world.run("--steps", "fetch,pdf")

    states = _states(engine)
    assert states.pop(TITLE) is State.READY and set(states.values()) == {State.WANTED}
    out = capsys.readouterr().out
    assert any(should_page("batch", line) for line in out.splitlines())
    assert "oa-secret" not in out + "".join(w.fail_reason or "" for w in _works(engine).values())


def test_without_a_key_the_other_places_still_work(world, engine, monkeypatch, capsys) -> None:
    world.works = [Work("W1", TITLE, pdf=_pdf())]
    world.run(*JOURNALS, "--steps", "collect,judge")
    monkeypatch.setattr(config, "OPENALEX_API_KEY", "")
    world.japanese, world.got = [_japanese("10.1/a", "株式の論文")], []

    assert world.run(*WEEKLY, "--steps", "collect,judge,cite,pdf") == 0

    out = capsys.readouterr().out
    assert out.count("OPENALEX_API_KEY が無い") >= 3 and not any(should_page("batch", line) for line in out.splitlines())
    assert _states(engine) == {TITLE: State.WANTED, "株式の論文": State.BORDERLINE}


def test_japanese_papers_are_judged_by_title_and_kept_apart_without_touching_jstage(world, engine) -> None:
    world.japanese = [
        _japanese("10.1/A", "配当と&lt;株価&gt;の<i>予測</i>", relation_list=[{"relation": "fullTextPdf", "content": "https://www.jstage.jst.go.jp/a/_pdf"}]),
        _japanese("10.1/b", "巻頭言", creator_list=[]), _japanese("10.1/c", "年だけの論文", publication_date={"publication_year": "2025"}),
    ]
    world.run(*WEEKLY)
    works = _works(engine)
    assert set(works) == {"配当と<株価>の予測", "年だけの論文"} and works["年だけの論文"].published == "2025"
    work = works["配当と<株価>の予測"]
    assert (work.authors, work.published, work.venue, work.state) == (("山田 花子",), "2026-03", "jafee", State.BORDERLINE)
    assert work.landing_url == "https://doi.org/10.1/A" and work.pdf_url == "https://www.jstage.jst.go.jp/a/_pdf"
    assert not [p for p in world.got if "_pdf" in p]


def test_since_takes_japanese_papers_registered_after_that_day(world, engine, monkeypatch) -> None:
    monkeypatch.setattr("app.literature.jalc.PAGE", 2)
    world.japanese = [_japanese(f"10.1/{n}", f"論文その{n}", updated=f"2026-1{n}-01") for n in range(3)]
    world.run("--venues", "jafee", "--since", "2026-11-01", "--steps", "collect")
    assert set(_states(engine)) == {"論文その1", "論文その2"}
    world.run("--venues", "jafee", "--steps", "collect")
    assert len(_states(engine)) == 3


def test_references_are_kept_for_relevant_papers_and_arxiv_papers_get_their_openalex_number(world, engine) -> None:
    world.papers = [Paper("2612.00001", TITLE), Paper("2612.00002", "Not relevant at all")]
    world.relevance = {"Not relevant at all": 0.0}
    world.works = [Work("W1", TITLE, source="S1", arxiv="2612.00001", cites=("W8", "W9")),
                   Work("W2", "Not relevant at all", source="S1", arxiv="2612.00002", cites=("W8",))]
    world.run("--steps", "collect,judge,cite")
    work_id = store.work_id_of(engine, IdKind.OPENALEX, "W1")
    assert work_id == store.work_id_of(engine, IdKind.ARXIV, "2612.00001")
    assert _cited(engine) == {(work_id, "W8"), (work_id, "W9")}

    world.works[0].cites = ("W9",)
    world.run("--steps", "cite")
    assert _cited(engine) == {(work_id, "W9")}


def _cited(engine) -> set[tuple[int, str]]:
    with engine.connect() as conn:
        return {tuple(r) for r in conn.exec_driver_sql("SELECT work_id, cited_openalex FROM citations")}


def test_old_papers_cited_by_many_relevant_ones_are_added_and_judged(world, engine, monkeypatch) -> None:
    monkeypatch.setattr(citations, "CITED_BY_AT_LEAST", 2)
    old = {"published": "1993-03-01", "source": "S1"}
    world.works = [
        Work("W1", "First new paper on stocks", cites=("W10", "W11", "W12", "W13")),
        Work("W2", "Second new paper on stocks", published="2024-01-01", precision="year", cites=("W10", "W12", "W13")),
        Work("W10", "Common risk factors", **old, cites=("W14",)), Work("W11", "Cited only once", **old),
        Work("W12", "New but from elsewhere", source="S1"), Work("W13", "An old paper of a listed journal", published="1997-03-01", cites=("W14",)),
        Work("W14", "Cited only by the old ones", **old),
    ]
    world.run(*JOURNALS, "--steps", "collect,judge,cite")
    works = _works(engine)
    assert {t: w.venue for t, w in works.items() if w.published < "2024"} == {"Common risk factors": "classic", "An old paper of a listed journal": "jf"}
    assert works["Common risk factors"].state is State.FOUND

    for _ in range(2):
        world.run("--steps", "judge,cite")
    assert len(_works(engine)) == 4 and _states(engine)["Common risk factors"] is State.WANTED


def test_the_bar_for_an_old_paper_rises_with_the_library(world, engine, monkeypatch) -> None:
    monkeypatch.setattr(citations, "CITED_BY_AT_LEAST", 1)
    monkeypatch.setattr(citations, "CITED_BY_SHARE", 0.5)
    old = {"published": "1993-03-01", "source": "S1"}
    world.works = [Work(f"W{n}", f"New paper number {n} on stocks", cites=("W10", "W11") if n < 2 else ("W10",)) for n in range(5)]
    world.works += [Work("W10", "Cited by all", **old), Work("W11", "Cited by two of five", **old)]
    world.run(*JOURNALS, "--steps", "collect,judge,cite")
    assert {t for t, w in _works(engine).items() if w.venue == "classic"} == {"Cited by all"}


def test_places_are_chosen_by_key_or_by_the_way_they_are_read() -> None:
    assert [v.key for v in chosen(["arxiv"])] == ["arxiv"] and len(chosen([])) == len(venues())
    assert {v.via for v in chosen(["jf", "jalc"])} == {"openalex", "jalc"}
    with pytest.raises(SystemExit):
        literature.parse_args(["--venues", "ssrn"])
