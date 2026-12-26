from __future__ import annotations

import multiprocessing
import os
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.literature import additions, db, store
from app.literature.db import IdKind, Lane, State, lane
from app.literature.judge import day_start
from app.literature.store import Record
from jobs.literature import literature
from tools.jobs.crontab import parse

from tests.literature.world import ARTICLE, PNG, Paper, World

ROOT = Path(__file__).resolve().parents[2]
TITLE = "Machine Learning and the Cross-Section of Stock Returns"
RECORD = Record({IdKind.ARXIV: "2612.00001"}, TITLE, ("Hanako Yamada",), "We forecast stock returns.", "2026-12-01", "arxiv", arxiv_version=1)
JOURNAL = Record({IdKind.DOI: "10.1/x"}, TITLE, ("Hanako Yamada",), "We forecast stock returns.", "2026-12-01", "arxiv")


def _drawn(*names: str, says: str = "Momentum pays.") -> str:
    figure = '<figure class="ltx_figure"><img src="v/{0}"><figcaption class="ltx_caption">About {0}</figcaption></figure>'
    return ARTICLE.replace("<p>Momentum pays.</p>", f"<p>{says}</p>" + "".join(map(figure.format, names)))


def _only(engine):
    (hit,) = store.search(engine, states=tuple(State)).hits
    return store.work(engine, hit.work.work_id)


def _text(engine) -> str:
    return store.section(engine, _only(engine).work.work_id, 1).text


def _images(world: World) -> list[str]:
    return [p.rsplit("/", 1)[-1] for p in world.got if p.endswith(".png")]


def _second_version(engine, paper: Paper, html: str) -> Callable[[], None]:
    def come() -> None:
        paper.version, paper.html = 2, html
        store.put_record(engine, replace(RECORD, arxiv_version=2))

    return come


@pytest.fixture
def paper(world, engine) -> Paper:
    made = Paper("2612.00001", TITLE, html=_drawn("a.png", "b.png", "c.png"))
    world.papers = [made]
    world.images = {"a.png": PNG + b"a", "b.png": PNG + b"b", "c.png": PNG + b"c"}
    world.run("--steps", "collect,judge")
    world.got.clear()
    return made


def test_the_text_is_readable_after_one_request_and_the_figures_come_later(world, engine, paper) -> None:
    world.run("--steps", "fetch")
    assert world.got == ["/html/2612.00001v1"]
    before = _only(engine)
    assert (before.work.state, before.awaited_figures) == (State.READY, 3)
    assert "![About a.png](pending:https://arxiv.org/html/v/a.png)" in _text(engine) and store.search(engine, "Momentum").total == 1

    world.run("--steps", "figures")

    after = _only(engine)
    assert (after.work.state, after.awaited_figures) == (State.READY, 0) and "pending:" not in _text(engine)
    assert "![About a.png](figures/f01.png)" in _text(engine) and "![About c.png](figures/f03.png)" in _text(engine)
    assert store.search(engine, "About").total == 1 and store.search(engine, "pending").total == 0
    world.got.clear()
    world.run("--steps", "fetch,figures")
    assert world.got == []


def test_a_crash_among_the_figures_goes_on_from_the_next_figure(world, engine, paper) -> None:
    def fall() -> None:
        raise KeyboardInterrupt

    world.run("--steps", "fetch")
    world.meanwhile["b.png"] = fall
    with pytest.raises(KeyboardInterrupt):
        world.run("--steps", "figures")
    assert _only(engine).awaited_figures == 3

    world.run("--steps", "figures")

    assert _images(world) == ["a.png", "b.png", "b.png", "c.png"] and _only(engine).awaited_figures == 0


def test_a_crash_while_the_figures_are_put_in_costs_no_new_request(world, engine, paper, monkeypatch) -> None:
    keep = store.settle_figures
    world.run("--steps", "fetch")
    monkeypatch.setattr(store, "settle_figures", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        world.run("--steps", "figures")
    monkeypatch.setattr(store, "settle_figures", keep)

    world.run("--steps", "figures")

    assert _images(world) == ["a.png", "b.png", "c.png"] and _only(engine).awaited_figures == 0
    folder = db.work_dir(engine, _only(engine).work.work_id)
    assert sorted(p.name for p in folder.iterdir()) == [store.FIGURES, store.SOURCE_HTML]


def test_the_figures_let_go_when_the_time_is_up_and_the_next_run_goes_on(world, engine, paper, capsys) -> None:
    world.run("--steps", "fetch")
    world.meanwhile["b.png"] = lambda: world.sleep(120)
    world.run("--steps", "figures", "--minutes", "1")
    assert _images(world) == ["a.png", "b.png"] and "決めた時間を使った" in capsys.readouterr().out
    world.run("--steps", "figures", "--minutes", "1")
    assert _images(world) == ["a.png", "b.png", "c.png"] and _only(engine).awaited_figures == 0


def test_a_text_that_becomes_wanted_among_the_figures_goes_before_the_next_paper(world, engine, paper) -> None:
    world.papers.append(Paper("2612.00002", "Another", html=_drawn("a.png"), submitted=paper.submitted - timedelta(days=1)))
    world.run("--steps", "collect,judge,fetch")
    world.got.clear()

    def judged() -> None:
        world.papers.append(Paper("2612.00003", "Asked for", html=ARTICLE))
        store.put_record(engine, replace(RECORD, ids={IdKind.ARXIV: "2612.00003"}, title="Asked for"), asked=True)

    world.meanwhile["b.png"] = judged
    world.run("--steps", "fetch,figures")
    assert [p.rsplit("/", 1)[-1] for p in world.got] == ["a.png", "b.png", "c.png", "2612.00003v1", "a.png"]


def test_a_figure_that_keeps_failing_is_dropped_on_the_third_day_and_the_rest_stay(world, engine, paper, next_day) -> None:
    world.refuse = {"b.png": 500}
    world.run("--steps", "fetch,figures")
    assert _only(engine).work.state is State.READY and _only(engine).awaited_figures == 3
    world.got.clear()
    world.run("--steps", "figures")
    assert world.got == []
    for left in (3, 0):
        next_day()
        world.run("--steps", "figures")
        assert _only(engine).awaited_figures == left
    assert "![About a.png](figures/f01.png)" in _text(engine) and "\n\nAbout b.png\n\n" in _text(engine)
    assert _only(engine).work.fail_reason is None


def test_a_version_that_comes_while_the_old_one_is_read_is_not_lost(world, engine, paper) -> None:
    world.meanwhile["/html/2612.00001v1"] = _second_version(engine, paper, _drawn("a.png", says="Reversal pays."))
    world.run("--steps", "fetch")
    assert _only(engine).work.state is State.WANTED and world.got == ["/html/2612.00001v1"]

    world.run("--steps", "fetch")
    work = _only(engine).work
    assert (work.state, work.arxiv_version) == (State.READY, 2) and "Reversal pays." in _text(engine)


@pytest.mark.parametrize("read_too", [False, True])
def test_figures_of_an_old_version_never_reach_the_new_text(world, engine, paper, read_too) -> None:
    world.run("--steps", "fetch")
    come = _second_version(engine, paper, _drawn("d.png", "a.png", says="Reversal pays."))
    world.images["d.png"] = PNG + b"d"

    def later() -> None:
        come()
        if read_too:
            work, = store.awaiting_text(engine)
            literature.from_arxiv(engine, world.sites().arxiv, work)

    world.meanwhile["b.png"] = later
    world.run("--steps", "figures")
    assert _only(engine).work.state is (State.READY if read_too else State.WANTED)

    world.run("--steps", "fetch,figures")

    work = _only(engine).work
    assert (work.state, work.arxiv_version) == (State.READY, 2) and "![About d.png](figures/f01.png)" in _text(engine)
    assert [store.figure_path(engine, work.work_id, f"f0{n}.png").read_bytes()[-1:] for n in (1, 2)] == [b"d", b"a"]
    assert store.figure_path(engine, work.work_id, "f03.png") is None


def test_the_pdf_the_owner_attaches_wins_over_the_one_being_fetched(world, engine, paper) -> None:
    paper.html = None
    work_id = _only(engine).work.work_id
    world.meanwhile["/pdf/"] = lambda: store.attach_pdf(engine, work_id, b"%PDF-1.7 from the owner")
    world.run("--steps", "fetch")
    assert _only(engine).work.state is State.HAS_PDF
    assert (db.work_dir(engine, work_id) / store.ORIGINAL_PDF).read_bytes() == b"%PDF-1.7 from the owner"


@pytest.mark.parametrize("trouble", [404, 500])
def test_a_failure_of_the_old_version_does_not_mark_the_new_one(world, engine, paper, trouble) -> None:
    world.refuse = {"2612.00001v1": trouble}
    world.meanwhile["/html/2612.00001v1"] = _second_version(engine, paper, paper.html)
    world.run("--steps", "fetch")
    work = _only(engine).work
    assert (work.state, work.fail_reason) == (State.WANTED, None)


def test_a_judgement_of_words_that_changed_meanwhile_is_thrown_away(world, engine) -> None:
    world.papers = [Paper("2612.00001", TITLE)]
    world.run("--steps", "collect")
    world.meanwhile[TITLE] = lambda: store.put_record(engine, replace(RECORD, title="A paper about crude oil"))
    world.relevance = {"A paper about crude oil": 0.01}
    world.run("--steps", "judge")
    assert _only(engine).work.state is State.FOUND
    world.run("--steps", "judge")
    assert _only(engine).work.state is State.REJECTED


def test_a_paper_asked_for_during_its_judgement_stays_listed(world, engine) -> None:
    world.papers = [Paper("2612.00001", TITLE)]
    world.relevance = {TITLE: 0.01}
    world.run("--steps", "collect")
    world.meanwhile[TITLE] = lambda: additions.ask(engine, (IdKind.ARXIV, "2612.00001"))
    world.run("--steps", "judge")
    assert _only(engine).work.state is State.WANTED


def test_a_vector_of_words_that_changed_meanwhile_is_thrown_away(world, engine, paper) -> None:
    world.meanwhile[TITLE] = lambda: store.put_record(engine, replace(RECORD, title="Renamed at the journal"))
    world.run("--steps", "relate")
    world.run("--steps", "relate")
    assert world.embedded == [TITLE, "Renamed at the journal"]


@pytest.mark.parametrize(("step", "where"), [("judge", TITLE), ("fetch", "/html/"), ("relate", TITLE)])
def test_two_rows_that_become_one_during_a_step_do_not_stop_it(world, engine, step, where) -> None:
    journal = store.put_record(engine, replace(JOURNAL, title="A working title of the paper")).work_id
    store.save_judgement(engine, journal, 0.9, {}, question_set="q", model="m")
    store.attach_pdf(engine, journal, b"%PDF-1.7 body")
    world.papers = [Paper("2612.00001", TITLE)]
    world.run("--steps", {"judge": "collect", "fetch": "collect,judge", "relate": "collect,judge"}[step])
    world.meanwhile[where] = lambda: store.put_record(engine, replace(RECORD, ids={**RECORD.ids, IdKind.DOI: "10.1/x"}))

    world.run("--steps", step)

    assert _only(engine).work.work_id == journal
    with engine.connect() as conn:
        for table in (db.SectionRow, db.EmbeddingRow, db.JudgementRow):
            assert set(conn.scalars(select(table.work_id))) <= {journal}


def test_two_collections_that_meet_store_the_paper_once(engine, monkeypatch) -> None:
    looked, other = threading.Event(), {}
    keep = store._matching

    def second() -> None:
        looked.wait()
        other["added"] = store.put_record(engine, JOURNAL)

    def matching(*args):
        found = keep(*args)
        if threading.current_thread() is threading.main_thread():
            looked.set()
            thread.join(0.5)
            assert thread.is_alive()
        return found

    monkeypatch.setattr(store, "_matching", matching)
    thread = threading.Thread(target=second)
    thread.start()
    first = store.put_record(engine, RECORD)
    thread.join()
    assert first.created and not other["added"].created and other["added"].work_id == first.work_id
    assert dict(_only(engine).ids) == {IdKind.ARXIV: ("2612.00001",), IdKind.DOI: ("10.1/x",)}


def _put_many(path: str, start: threading.Event, offset: int) -> None:
    os.environ["LITERATURE_DB"] = path
    start.wait()
    engine = db.open_engine()
    for n in range(40):
        number = (n + offset) % 40
        store.put_record(engine, replace(RECORD, ids={IdKind.ARXIV: f"2612.{number:05d}"}, title=f"{TITLE} part {number}"))
        store.save_judgement(engine, number + 1, 0.9, {}, question_set="q", model="m")


def test_processes_writing_at_once_wait_for_each_other_even_on_a_new_database(world) -> None:
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    workers = [context.Process(target=_put_many, args=(str(db.db_path()), start, n * 10)) for n in range(4)]
    for w in workers:
        w.start()
    start.set()
    for w in workers:
        w.join()
    assert [w.exitcode for w in workers] == [0] * 4
    engine = db.read_engine()
    assert sum(store.counts(engine).values()) == 40 and store.search(engine, "Machine", states=tuple(State)).total == 40
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(db.WorkIdRow)) == 40


@pytest.mark.parametrize("taken", [Lane.ARXIV, Lane.JUDGE])
def test_only_the_steps_whose_place_is_taken_are_skipped(world, paper, capsys, taken) -> None:
    world.papers.append(Paper("2612.00002", "Another"))
    world.asked.clear()
    world.run("--steps", "collect" if taken is Lane.ARXIV else "relate")
    world.got.clear()
    capsys.readouterr()
    with lane(taken) as held:
        assert held and world.run("--steps", "collect,judge,fetch,figures,relate") == 0
    skipped = {line.split()[1] for line in capsys.readouterr().out.splitlines() if line.startswith("busy ")}
    if taken is Lane.ARXIV:
        assert skipped == {"collect", "fetch", "figures"} and world.got == [] and len(world.asked) == 1
    else:
        assert skipped == {"judge"} and world.asked == [] and "/html/2612.00001v1" in world.got


def test_the_day_of_the_free_plan_starts_at_midnight_in_california() -> None:
    summer, winter = datetime(2026, 7, 2, 12, tzinfo=timezone.utc), datetime(2026, 12, 27, 7, 59, tzinfo=timezone.utc)
    assert day_start(summer) == datetime(2026, 7, 2, 16) and day_start(winter) == datetime(2026, 12, 26, 17)
    assert day_start(winter + timedelta(minutes=1)) == datetime(2026, 12, 27, 17)


def test_the_long_steps_let_go_of_arxiv_before_the_daily_list_is_read() -> None:
    _, runs = parse((ROOT / "deploy" / "crontab").read_text(encoding="utf-8"))
    ours = [(run, literature.parse_args(run.args.split())) for run in runs if run.job.endswith("literature.py")]
    (daily,) = [run for run, args in ours if "collect" in args.steps and any(v.via == "arxiv" for v in args.venues)]
    ((hour, minute),) = daily.fires
    listed = hour * 60 + minute
    reading = [(run, args) for run, args in ours if {"fetch", "figures"} & set(args.steps)]
    assert reading and all(args.minutes for _, args in reading)
    for run, args in reading:
        assert not [at for at in (h * 60 + m for h, m in run.fires) if listed - args.minutes - 20 < at < listed + 20]
    judged = {fire for run, args in ours if "judge" in args.steps and len(run.dows) == 7 for fire in run.fires}
    assert len(judged) >= 2
