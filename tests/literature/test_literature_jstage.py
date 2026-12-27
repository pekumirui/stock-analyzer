from __future__ import annotations

from datetime import timedelta
from io import BytesIO
from pathlib import Path

import pypdfium2
import pytest
from sqlalchemy import text

from app.literature import db, jstage, store
from app.literature.db import IdKind, Lane, State, lane
from app.literature.store import Record
from deploy.alert_patterns import should_page
from jobs.literature import literature
from tools.jobs.crontab import parse

from tests.literature.world import Article, Work

ROOT = Path(__file__).resolve().parents[2]
TITLE = "大きな株主の届け出のあとに株価がどう動くかを日次で調べた研究"
DOI = "10.11517/Made.Up-87"
STEP = ("--steps", "jstage")


def _pdf(width: int = 200) -> bytes:
    document, out = pypdfium2.PdfDocument.new(), BytesIO()
    document.new_page(width, 200)
    document.save(out)
    return out.getvalue()


PDF = _pdf()
OWNERS = _pdf(500)


def _record(article: Article, title: str = TITLE, **more: object) -> Record:
    return Record({IdKind.DOI: article.doi}, title, ("山田 花子",), "", "2026-10-06", "jsai_sig", landing_url=f"https://doi.org/{article.doi}",
                  pdf_url=f"https://www.jstage.jst.go.jp{article.folder}/_pdf", **more)


def _listed(engine, article: Article, title: str = TITLE, relevance: float = 0.9) -> int:
    work_id = store.put_record(engine, _record(article, title)).work_id
    store.save_judgement(engine, work_id, relevance, {}, question_set="q", model="m")
    return work_id


def _state(engine, work_id: int) -> State:
    return store.work(engine, work_id).work.state


def _pdfs(world) -> list[str]:
    return [path for _, path in world.visits if path.endswith("/_pdf")]


def _searches(world) -> list[str]:
    return [path for _, path in world.visits if not path.endswith("/_pdf")]


def _later(engine, days: float) -> None:
    with db.writing(engine) as conn:
        conn.execute(text("UPDATE jstage SET asked_at = datetime(asked_at, :by)"), {"by": f"-{days * 24} hours"})
        conn.execute(text("UPDATE works SET updated_at = datetime(updated_at, :by)"), {"by": f"-{days * 24} hours"})


@pytest.fixture
def paper(world, engine) -> tuple[Article, int]:
    article = Article(DOI, PDF)
    world.articles = [article]
    return article, _listed(engine, article)


def test_listed_papers_are_found_by_one_search_and_taken_once_ten_seconds_apart(world, engine) -> None:
    world.articles = [Article(f"10.11517/x{n}", _pdf(200 + n)) for n in range(4)]
    wanted, checked, borderline, rejected = (
        _listed(engine, a, f"論文その{n}", relevance) for n, (a, relevance) in enumerate(zip(world.articles, (0.9, 0.9, 0.4, 0.05))))
    store.mark_no_text(engine, checked, store.NOTHING_TO_FETCH)

    world.run(*STEP)

    assert _searches(world) == ["jsaisigtwo 2026 1"] and sorted(_pdfs(world)) == [f"{a.folder}/_pdf" for a in world.articles[:2]]
    assert [_state(engine, i) for i in (wanted, checked, borderline, rejected)] == [
        State.HAS_PDF, State.HAS_PDF, State.BORDERLINE, State.REJECTED]
    assert (db.work_dir(engine, wanted) / store.ORIGINAL_PDF).read_bytes() == world.articles[0].pdf
    times = [0.0, *(at for at, _ in world.visits)]
    assert times[1] >= 10 and all(later - (before + 5) >= 10 for before, later in zip(times[1:], times[2:]))

    world.visits.clear()
    world.run(*STEP)
    assert world.visits == []


def test_a_paper_openalex_can_give_is_never_asked_of_jstage(world, engine) -> None:
    both, only_here = Article("10.1527/a", PDF, "tjsai", "41"), Article("10.1527/b", PDF, "tjsai", "41")
    world.articles = [both, only_here]
    world.works = [Work("W1", "Both places", doi=f"https://doi.org/{both.doi}", pdf=PDF), Work("W2", "Only J-STAGE", doi=f"https://doi.org/{only_here.doi}")]
    ids = [store.put_record(engine, Record({IdKind.DOI: a.doi, IdKind.OPENALEX: w.number}, w.title, ("A Sato",), "", "2026", "tjsai",
                                           pdf_url=f"https://www.jstage.jst.go.jp{a.folder}/_pdf"), asked=True).work_id
           for a, w in zip(world.articles, world.works)]
    world.run(*STEP)
    assert world.visits == []

    world.run("--steps", "pdf,jstage")

    assert _pdfs(world) == [f"{only_here.folder}/_pdf"] and [_state(engine, i) for i in ids] == [State.HAS_PDF] * 2


def _renamed(world, engine, article: Article, work_id: int) -> None:
    store.put_record(engine, _record(article, "題名を直した、大きな株主の届け出と株価の動きを調べた研究"))


def _abstract_came(world, engine, article: Article, work_id: int) -> None:
    store.put_record(engine, Record({IdKind.DOI: article.doi}, TITLE, ("山田 花子",), "要旨が後から付いた。", "2026-10-06", "jsai_sig"))


def _judged_again(world, engine, article: Article, work_id: int) -> None:
    store.save_judgement(engine, work_id, 0.01, {}, question_set="another", model="m")


def _owner_attached_another(world, engine, article: Article, work_id: int) -> None:
    store.attach_pdf(engine, work_id, OWNERS)


def _joined_with_another(world, engine, article: Article, work_id: int) -> None:
    other = store.put_record(engine, Record({IdKind.DOI: "10.1527/journal"}, "Journal version", ("Hanako Yamada",), "", "2026-12", "asked"),
                             asked=True).work_id
    store.attach_pdf(engine, other, OWNERS)
    store.put_record(engine, Record({IdKind.DOI: article.doi, IdKind.OPENALEX: "W1"}, TITLE, ("山田 花子",), "", "2026-10-06", "asked"))
    store.put_record(engine, Record({IdKind.DOI: "10.1527/journal", IdKind.OPENALEX: "W1"}, TITLE, ("山田 花子",), "", "2026-10-06", "asked"))
    assert sum(store.counts(engine).values()) == 1


def _original_lost(world, engine, article: Article, work_id: int) -> None:
    (db.work_dir(engine, work_id) / store.ORIGINAL_PDF).unlink()


def _back_to_no_text(world, engine, article: Article, work_id: int) -> None:
    with db.writing(engine) as conn:
        conn.execute(text("UPDATE works SET state = 'no_text', fail_reason = :why"), {"why": store.NOTHING_TO_FETCH})


def _saved_pdf_lost_too(world, engine, article: Article, work_id: int) -> None:
    jstage.kept_pdf(engine, article.doi.lower()).unlink()
    _back_to_no_text(world, engine, article, work_id)


@pytest.mark.parametrize("change", [
    _renamed, _abstract_came, _judged_again, _owner_attached_another, _joined_with_another, _original_lost, _back_to_no_text, _saved_pdf_lost_too])
def test_a_pdf_once_received_is_never_asked_for_again(world, engine, paper, change) -> None:
    article, work_id = paper
    world.run(*STEP)
    assert len(_pdfs(world)) == 1
    world.visits.clear()

    change(world, engine, article, work_id)
    for _ in range(3):
        _later(engine, 30)
        world.run("--steps", "judge,pdf,jstage")

    assert world.visits == []


def test_the_register_being_updated_every_week_asks_nothing_more(world, engine, paper) -> None:
    article, _ = paper
    world.run(*STEP)
    world.visits.clear()
    for day in ("2026-12-01", "2027-01-01"):
        world.japanese = [{
            "journal": "jsaisigtwo", "doi": article.doi, "url": f"https://doi.org/{article.doi}", "updated_date": day,
            "title_list": [{"lang": "ja", "title": f"{TITLE} {day}"}], "creator_list": [{"names": [{"lang": "ja", "last_name": "山田"}]}],
            "publication_date": {"publication_year": "2026"},
            "relation_list": [{"relation": "fullTextPdf", "content": f"https://www.jstage.jst.go.jp{article.folder}/_pdf"}]}]
        world.run("--venues", "jsai_sig", "--steps", "collect,judge,pdf,jstage")
        _later(engine, 30)
    assert world.visits == [] and [h.work.state for h in store.search(engine).hits] == [State.HAS_PDF]


def test_a_new_database_finds_the_pdfs_that_are_already_here(world, engine, paper) -> None:
    article, _ = paper
    world.run(*STEP)
    engine.dispose()
    for file in db.db_path().parent.glob("literature.db*"):
        file.unlink()
    world.visits.clear()

    again = db.open_engine()
    _listed(again, Article("10.1/first", PDF), "先に入った別の論文")
    work_id = _listed(again, article)
    world.articles = []
    world.run(*STEP)

    assert not _pdfs(world) and _state(again, work_id) is State.HAS_PDF and jstage.gave(again, store.work(again, work_id))
    assert (db.work_dir(again, work_id) / store.ORIGINAL_PDF).read_bytes() == PDF
    again.dispose()


def _fall(*_: object, **__: object) -> None:
    raise KeyboardInterrupt


def test_a_crash_before_the_answer_was_seen_is_not_followed_by_another_request(world, engine, paper) -> None:
    _, work_id = paper
    world.meanwhile["/_pdf"] = _fall
    with pytest.raises(KeyboardInterrupt):
        world.run(*STEP)
    assert len(_pdfs(world)) == 1
    for _ in range(3):
        _later(engine, 30)
        world.run(*STEP)
    assert len(_pdfs(world)) == 1 and _state(engine, work_id) is State.NO_TEXT


def test_a_crash_while_waiting_for_the_turn_does_not_give_up_the_paper(world, engine, paper) -> None:
    world.meanwhile["/searchapi/"] = lambda: world.meanwhile.update(sleep=_fall)
    with pytest.raises(KeyboardInterrupt):
        world.run(*STEP)
    assert _pdfs(world) == []
    world.run(*STEP)
    assert _state(engine, paper[1]) is State.HAS_PDF


@pytest.mark.parametrize("place", ["attach_pdf", "place_pdf"])
def test_a_crash_after_the_pdf_was_saved_goes_on_without_a_request(world, engine, paper, monkeypatch, place) -> None:
    _, work_id = paper
    with monkeypatch.context() as patch:
        patch.setattr(store, place, _fall)
        with pytest.raises(KeyboardInterrupt):
            world.run(*STEP)
    world.visits.clear()

    world.run(*STEP)

    assert world.visits == [] and _state(engine, work_id) is State.HAS_PDF


def test_a_crash_before_the_receipt_was_written_down_goes_on_without_a_request(world, engine, paper, monkeypatch) -> None:
    _, work_id = paper
    with monkeypatch.context() as patch:
        patch.setattr(jstage, "_received", _fall)
        with pytest.raises(KeyboardInterrupt):
            world.run(*STEP)
    world.visits.clear()
    world.run(*STEP)
    assert world.visits == [] and _state(engine, work_id) is State.HAS_PDF


def test_the_pdf_the_owner_attaches_meanwhile_wins_and_nothing_is_asked_again(world, engine, paper) -> None:
    _, work_id = paper
    world.meanwhile["/_pdf"] = lambda: store.attach_pdf(engine, work_id, OWNERS)
    world.run(*STEP)
    _later(engine, 30)
    world.run(*STEP)
    assert (db.work_dir(engine, work_id) / store.ORIGINAL_PDF).read_bytes() == OWNERS and len(_pdfs(world)) == 1


@pytest.mark.parametrize("answer", [None, b"<html>sign in</html>"], ids=["404", "not a pdf"])
def test_a_paper_that_cannot_be_taken_is_asked_three_times_a_week_apart_and_then_left(world, engine, paper, answer) -> None:
    article, work_id = paper
    article.pdf = answer
    asked = []
    for day in range(40):
        world.visits.clear()
        world.run(*STEP)
        if world.visits:
            asked.append(day)
        _later(engine, 1)
    assert len(asked) == 3 and all(b - a >= 7 for a, b in zip(asked, asked[1:]))
    work = store.work(engine, work_id).work
    assert work.state is State.NO_TEXT and not jstage.will_ask(work)


def test_a_pdf_that_cannot_be_read_is_kept_but_not_asked_for_again(world, engine, paper) -> None:
    article, work_id = paper
    article.pdf = b"%PDF-1.7 cut off"
    for _ in range(3):
        world.run(*STEP)
        _later(engine, 30)
    assert len(_pdfs(world)) == 1 and _state(engine, work_id) is State.NO_TEXT


def test_a_pdf_over_the_size_limit_is_asked_for_once(world, engine, paper, monkeypatch) -> None:
    monkeypatch.setattr(jstage, "MAX_PDF_BYTES", 100)
    for _ in range(3):
        world.run(*STEP)
        _later(engine, 30)
    assert len(_pdfs(world)) == 1 and _state(engine, paper[1]) is State.NO_TEXT


@pytest.mark.parametrize("status", [403, 429, 503])
@pytest.mark.parametrize("where", ["/_pdf", "/searchapi/"])
def test_a_refusal_ends_the_run_at_once_and_the_next_day_goes_on(world, engine, capsys, status, where) -> None:
    world.articles = [Article(f"10.11517/x{n}", PDF) for n in range(3)]
    works = [_listed(engine, a, f"論文その{n}") for n, a in enumerate(world.articles)]
    world.refuse = {where: status}
    world.run(*STEP)
    assert len(world.visits) == (1 if where == "/searchapi/" else 2) and sum(world.slept) == 10 * len(world.visits)
    assert any(should_page("batch", line) for line in capsys.readouterr().out.splitlines())

    world.refuse = {}
    for _ in range(8):
        _later(engine, 1)
        world.run(*STEP)
    assert [_state(engine, i) for i in works] == [State.HAS_PDF] * 3


def test_a_site_that_is_down_is_left_after_three_papers(world, engine) -> None:
    world.articles = [Article(f"10.11517/x{n}", PDF) for n in range(6)]
    for n, a in enumerate(world.articles):
        _listed(engine, a, f"論文その{n}")
    world.refuse = {"/_pdf": 500}
    world.run(*STEP)
    assert len(_pdfs(world)) == 3


def test_a_day_takes_twenty_five_however_often_it_is_run(world, engine) -> None:
    world.articles = [Article(f"10.11517/x{n}", PDF) for n in range(30)]
    for n, a in enumerate(world.articles):
        _listed(engine, a, f"論文その{n}")
    world.run(*STEP, "--limit", "3")
    assert len(_pdfs(world)) == 3
    world.run(*STEP)
    world.run(*STEP)
    assert len(_pdfs(world)) == 25 and len(_searches(world)) == 2
    _later(engine, 1)
    world.run(*STEP)
    assert len(_pdfs(world)) == 30 and store.counts(engine)[State.HAS_PDF] == 30


def test_a_paper_the_search_does_not_list_is_not_asked_for(world, engine, paper) -> None:
    _, work_id = paper
    world.articles = [Article("10.11517/another", PDF)]
    for _ in range(3):
        world.run(*STEP)
        world.run(*STEP)
        _later(engine, 8)
    world.run(*STEP)
    assert _pdfs(world) == [] and len(_searches(world)) == 3 and _state(engine, work_id) is State.NO_TEXT


def test_a_long_volume_is_read_to_the_end(world, engine, monkeypatch) -> None:
    monkeypatch.setattr(jstage, "PAGE", 2)
    world.articles = [Article(f"10.11517/x{n}", PDF) for n in range(5)]
    work_id = _listed(engine, world.articles[4])
    world.run(*STEP)
    assert _searches(world) == ["jsaisigtwo 2026 1", "jsaisigtwo 2026 3", "jsaisigtwo 2026 5"] and _state(engine, work_id) is State.HAS_PDF


@pytest.mark.parametrize("trouble", ["ERR_003", "SYS_ERR_009"])
def test_a_search_in_trouble_ends_the_run_and_blames_no_paper(world, engine, paper, trouble) -> None:
    world.search_says = trouble
    world.run(*STEP)
    assert len(world.visits) == 1
    world.search_says = ""
    world.run(*STEP)
    assert _state(engine, paper[1]) is State.HAS_PDF


def test_a_pdf_that_openalex_gets_later_is_taken_after_jstage_was_given_up(world, engine, paper) -> None:
    article, work_id = paper
    article.pdf = None
    for _ in range(4):
        world.run(*STEP)
        _later(engine, 8)
    world.works = [Work("W1", TITLE, doi=f"https://doi.org/{article.doi}", pdf=PDF)]
    store.put_record(engine, Record({IdKind.DOI: article.doi, IdKind.OPENALEX: "W1"}, TITLE, ("山田 花子",), "", "2026", "asked", text_available=True))
    world.visits.clear()
    world.run("--steps", "pdf,jstage")
    assert _state(engine, work_id) is State.HAS_PDF and world.visits == [] and not jstage.gave(engine, store.work(engine, work_id))


def test_only_one_run_at_a_time_talks_to_jstage(world, paper, capsys) -> None:
    with lane(Lane.JSTAGE) as held:
        assert held and world.run(*STEP) == 0
    assert world.visits == [] and "busy jstage" in capsys.readouterr().out


def test_jstage_is_visited_once_a_day_at_night_and_only_when_named() -> None:
    assert "jstage" not in literature.parse_args([]).steps
    _, runs = parse((ROOT / "deploy" / "crontab").read_text(encoding="utf-8"))
    ours = [run for run in runs if run.job.endswith("literature.py") and "jstage" in literature.parse_args(run.args.split()).steps]
    ((hour, _),) = [fire for run in ours for fire in run.fires]
    assert hour in range(1, 6) and timedelta(seconds=10) == timedelta(seconds=literature.GENTLE.interval_sec)
