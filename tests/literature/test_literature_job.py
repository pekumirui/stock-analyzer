from __future__ import annotations

import gzip
import socket
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import config
from app.lake.decisions import ipv4_client
from app.literature import db, store
from app.literature.db import IdKind, State
from deploy.alert_patterns import should_page
from jobs.literature import literature

from tests.literature.world import ARTICLE, PNG, Paper

NOW = datetime.now(timezone.utc)


def _states(engine) -> dict[str, State]:
    page = store.search(engine, states=tuple(State), limit=100)
    return {h.work.title: h.work.state for h in page.hits}


def _only(engine):
    (hit,) = store.search(engine, states=tuple(State)).hits
    return hit.work


def test_papers_go_from_the_list_to_readable_text(world, engine, capsys) -> None:
    world.papers = [Paper("2612.00001", "Good"), Paper("2612.00002", "Bad"), Paper("2612.00003", "Unsure"),
                    Paper("2612.00004", "Only PDF", html=None), Paper("2612.00005", "Nothing", html=None, pdf=None)]
    world.relevance = {"Bad": 0.1, "Unsure": 0.3}

    assert world.run() == 0

    assert _states(engine) == {"Good": State.READY, "Bad": State.REJECTED, "Unsure": State.BORDERLINE,
                               "Only PDF": State.HAS_PDF, "Nothing": State.NO_TEXT}
    out = capsys.readouterr().out
    assert "errors=0 " in out and " new=5 " in out and not any(should_page("batch", line) for line in out.splitlines())
    good = store.work(engine, store.work_id_of(engine, IdKind.ARXIV, "arXiv:2612.00001v1"))
    assert [h.title for h in good.toc] == ["Good", "1 Introduction", "References"]
    assert dict(good.work.tags) == {"target": "stock_return", "material": "price", "method": "llm"}
    folder = db.work_dir(engine, good.work.work_id)
    assert gzip.decompress((folder / store.SOURCE_HTML).read_bytes()).decode() == ARTICLE
    pdf = store.work(engine, store.work_id_of(engine, IdKind.ARXIV, "2612.00004"))
    assert pdf.has_original_pdf and not good.has_original_pdf


def test_running_again_asks_nothing_and_adds_nothing(world, engine) -> None:
    world.papers = [Paper("2612.00001", "Good"), Paper("2612.00002", "Only PDF", html=None)]
    world.run()
    before, asked = _states(engine), len(world.asked)
    world.got.clear()

    world.run()

    assert _states(engine) == before and len(world.asked) == asked
    assert set(world.got) == {"/api/query"}


def test_requests_to_arxiv_keep_three_seconds_apart(world) -> None:
    world.papers = [Paper("2612.00001", "Good")]
    world.run("--steps", "collect")
    assert len(world.got) > 1 and world.slept == [3.0] * (len(world.got) - 1)


def test_a_crash_between_steps_is_picked_up_by_the_next_run(world, engine, monkeypatch) -> None:
    world.papers = [Paper("2612.00001", "Good")]
    keep = store.save_text
    monkeypatch.setattr(store, "save_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("落ちた")))
    with pytest.raises(RuntimeError):
        world.run()
    assert _only(engine).state is State.WANTED

    monkeypatch.setattr(store, "save_text", keep)
    world.run()

    assert _only(engine).state is State.READY and len(world.asked) == 1


def test_a_new_version_is_fetched_again_and_the_old_text_stays_until_then(world, engine) -> None:
    paper = Paper("2612.00001", "Good")
    world.papers = [paper]
    world.run()
    paper.version, paper.updated = 2, NOW
    paper.html = ARTICLE.replace("Momentum pays.", "Reversal pays.")

    world.run("--steps", "collect")
    assert _only(engine).state is State.WANTED
    assert store.search(engine, "Momentum").total == 1

    world.run()
    assert _only(engine).state is State.READY and _only(engine).arxiv_version == 2
    assert store.search(engine, "Momentum").total == 0 and store.search(engine, "Reversal").total == 1


def test_an_old_paper_revised_today_is_seen_by_the_daily_run(world, engine) -> None:
    world.papers = [Paper("2612.00009", "Recent")]
    world.run()
    world.papers.append(Paper("2501.00001", "Old", version=3, submitted=datetime(2025, 1, 5, tzinfo=timezone.utc), updated=NOW))
    world.papers.append(Paper("2501.00002", "Old and still", submitted=datetime(2025, 1, 5, tzinfo=timezone.utc)))

    world.run("--steps", "collect")

    assert set(_states(engine)) == {"Recent", "Old"}
    world.run("--steps", "collect", "--since", "2025-01-01")
    assert set(_states(engine)) == {"Recent", "Old", "Old and still"}


def test_a_withdrawn_paper_is_marked_and_keeps_its_text(world, engine) -> None:
    ready, wanted = Paper("2612.00001", "Read before"), Paper("2612.00002", "Never read", comment="Withdrawn by the authors")
    world.papers = [ready, wanted]
    world.run()
    ready.version, ready.updated, ready.comment = 2, NOW, "This paper has been withdrawn by the author due to an error"
    ready.html = ready.pdf = None

    world.run()

    works = {h.work.title: h.work for h in store.search(engine, states=tuple(State)).hits}
    assert works["Read before"].withdrawn and works["Read before"].state is State.READY
    assert works["Never read"].withdrawn and works["Never read"].state is State.NO_TEXT


def test_long_lists_are_read_to_the_end(world, engine, monkeypatch) -> None:
    monkeypatch.setattr("app.literature.arxiv.PAGE", 2)
    world.papers = [Paper(f"2612.0000{n}", f"Paper {n}", submitted=NOW - timedelta(hours=n)) for n in range(1, 6)]
    world.run("--steps", "collect")
    assert len(_states(engine)) == 5


def test_a_broken_list_changes_nothing_and_raises_an_alert(world, engine, capsys) -> None:
    world.papers = [Paper("2612.00001", "Good")]
    world.refuse = {"/api/query": 503}
    assert world.run("--steps", "collect") == 0
    assert _states(engine) == {}
    assert any(should_page("batch", line) for line in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize(("status", "asked"), [(403, 1), (429, 5)])
def test_a_refusal_stops_the_site_for_the_run_and_the_next_run_goes_on(world, engine, status, asked) -> None:
    world.papers = [Paper("2612.00001", "One"), Paper("2612.00002", "Two")]
    world.refuse = {"/html/": status}
    world.run()
    assert len([p for p in world.got if "/html/" in p or "/pdf/" in p]) == asked
    assert set(_states(engine).values()) == {State.WANTED}

    world.refuse = {}
    world.run()
    assert set(_states(engine).values()) == {State.READY}


def test_a_busy_site_is_waited_for_and_nothing_is_lost(world, engine) -> None:
    world.papers = [Paper(f"2612.0000{n}", f"Paper {n}") for n in range(3)]
    world.busy = [httpx.Response(429, headers={"retry-after": "40"}), httpx.Response(429)]
    world.run()
    assert set(_states(engine).values()) == {State.READY}
    assert [s for s in world.slept if s >= 40] == [40, 300]


def test_a_paper_that_keeps_failing_gives_up_after_three_runs(world, engine) -> None:
    world.papers = [Paper("2612.00001", "Broken"), Paper("2612.00002", "Fine")]
    world.refuse = {"2612.00001": 500}
    for state in (State.WANTED, State.WANTED, State.NO_TEXT):
        world.run()
        assert _states(engine) == {"Broken": state, "Fine": State.READY}


def test_figures_are_saved_under_our_names_and_missing_ones_leave_the_caption(world, engine) -> None:
    figure = '<figure class="ltx_figure"><img src="v1/{0}"><figcaption class="ltx_caption">Figure {1}: About {0}</figcaption></figure>'
    figures = "".join(figure.format(name, n) for n, name in enumerate(("../../a.png", "b.png", "c.svg", "d.png"), start=1))
    world.papers = [Paper("2612.00001", "Good", html=ARTICLE.replace("<p>Momentum pays.</p>", figures))]
    world.images = {"a.png": PNG, "b.png": b"<html>not an image</html>", "c.svg": b"<svg xmlns='x'></svg>"}

    world.run()

    work = _only(engine)
    text = store.section(engine, work.work_id, 1).text
    assert "![Figure 1: About ../../a.png](figures/f01.png)" in text
    assert "\n\nFigure 2: About b.png\n\n" in text and "\n\nFigure 4: About d.png" in text
    assert "![Figure 3: About c.svg](figures/f03.svg)" in text
    assert work.state is State.READY
    assert store.figure_path(engine, work.work_id, "f01.png").read_bytes() == PNG
    assert store.figure_path(engine, work.work_id, "../literature.db") is None
    assert sorted(p.name for p in (db.work_dir(engine, work.work_id) / store.FIGURES).iterdir()) == ["f01.png", "f03.svg"]


def test_a_minute_limit_waits_and_goes_on(world, engine) -> None:
    world.papers = [Paper("2612.00001", "Good")]
    world.gemini = [httpx.Response(429, headers={"retry-after": "38"}, json={"error": {"message": "50000 input tokens per minute"}})]
    world.run("--steps", "collect,judge")
    assert 39.0 in world.slept and _states(engine) == {"Good": State.WANTED}


def test_a_daily_limit_ends_the_run_quietly_and_the_next_run_goes_on(world, engine, capsys) -> None:
    world.papers = [Paper("2612.00001", "One"), Paper("2612.00002", "Two")]
    spent = httpx.Response(429, json={"error": {"message": "Rate limit exceeded (limit: 10000 requests per day on Free Tier)"}})
    world.gemini = [spent]
    assert world.run("--steps", "collect,judge") == 0
    out = capsys.readouterr().out
    assert "stopped=daily_limit" in out and not any(should_page("batch", line) for line in out.splitlines())
    assert set(_states(engine).values()) == {State.FOUND} and len(world.asked) == 1

    world.run("--steps", "judge")
    assert set(_states(engine).values()) == {State.WANTED}


def test_our_own_count_stops_before_the_daily_limit(world, engine, monkeypatch) -> None:
    monkeypatch.setattr("app.literature.judge.REQUESTS_PER_DAY", 3)
    world.papers = [Paper(f"2612.0000{n}", f"Paper {n}") for n in range(5)]
    world.run("--steps", "collect,judge")
    world.run("--steps", "judge")
    assert len(world.asked) == 3


def test_tokens_stay_under_the_minute_limit(world, monkeypatch) -> None:
    monkeypatch.setattr("app.literature.judge.TOKENS_PER_MINUTE", 2500)
    world.papers = [Paper(f"2612.0000{n}", f"Paper {n}") for n in range(5)]
    world.run("--steps", "collect,judge")
    assert len(world.asked) == 5 and sum(s for s in world.slept if s > 3) >= 60


def test_a_text_the_api_refuses_ends_in_borderline_without_blocking_the_rest(world, engine) -> None:
    refused = httpx.Response(400, json={"error": {"code": "safety", "message": "blocked"}})
    world.papers = [Paper("2612.00001", "Refused", submitted=NOW - timedelta(hours=1)), Paper("2612.00002", "Fine", submitted=NOW - timedelta(hours=2))]
    for state in (State.FOUND, State.FOUND, State.BORDERLINE):
        world.gemini = [refused]
        world.run("--steps", "collect,judge")
        assert _states(engine) == {"Refused": state, "Fine": State.WANTED}
    asked = len(world.asked)
    world.run("--steps", "judge")
    assert len(world.asked) == asked


def test_a_bad_key_stops_the_judging_and_raises_an_alert(world, capsys) -> None:
    world.papers = [Paper(f"2612.0000{n}", f"Paper {n}") for n in range(6)]
    world.gemini = [httpx.Response(400, json={"error": {"code": 400, "message": "API key not valid"}})] * 6
    world.run("--steps", "collect,judge")
    assert len(world.asked) == 3
    assert any(should_page("batch", line) for line in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize("papers", [2, 6])
def test_papers_are_not_blamed_while_the_api_refuses_everything(world, engine, papers) -> None:
    refused = httpx.Response(400, json={"error": {"code": "invalid_request", "message": "User location is not supported"}})
    world.papers = [Paper(f"2612.0000{n}", f"Paper {n}") for n in range(papers)]
    for _ in range(4):
        world.gemini = [refused] * papers
        world.run("--steps", "collect,judge")
    assert set(_states(engine).values()) == {State.FOUND}

    world.gemini = []
    world.run("--steps", "judge")
    assert set(_states(engine).values()) == {State.WANTED}


def test_a_text_refused_while_others_pass_is_given_up(world, engine) -> None:
    world.unreadable = {"Odd"}
    world.papers = [Paper("2612.00001", "Odd", submitted=NOW - timedelta(hours=1))]
    for n in range(3):
        world.papers.append(Paper(f"2612.1000{n}", f"Fine {n}", submitted=NOW - timedelta(hours=2)))
        world.run("--steps", "collect,judge")
    assert _states(engine)["Odd"] is State.BORDERLINE


def test_gemini_is_called_over_ipv4() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server, ipv4_client() as client:
        port = server.getsockname()[1]
        with pytest.raises(httpx.ConnectError):
            client.get(f"http://[::1]:{port}/", timeout=2)
        with pytest.raises(httpx.ReadTimeout):
            client.get(f"http://127.0.0.1:{port}/", timeout=0.3)


def test_without_a_key_only_the_judging_is_skipped(world, engine, monkeypatch, capsys) -> None:
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    world.papers = [Paper("2612.00001", "Good")]
    assert world.run() == 0
    assert "GEMINI_API_KEY が無い" in capsys.readouterr().out
    assert _states(engine) == {"Good": State.FOUND} and world.asked == []


def test_a_new_question_set_asks_again_only_about_papers_left_out(world, engine, monkeypatch) -> None:
    world.papers = [Paper("2612.00001", "In"), Paper("2612.00002", "Out")]
    world.relevance = {"Out": 0.1}
    world.run()
    world.asked.clear()
    world.relevance = {"Out": 0.8}
    monkeypatch.setattr("app.literature.judge.QUESTION_SET", "next")

    world.run()

    assert [a.split("\n")[0] for a in world.asked] == ["Out"]
    assert _states(engine) == {"In": State.READY, "Out": State.READY}


def test_a_second_run_at_the_same_time_leaves_quietly(world, capsys) -> None:
    with db.job_lock() as held:
        assert held
        assert world.run() == 0
    assert "busy" in capsys.readouterr().out and world.got == []


def test_unknown_steps_are_refused() -> None:
    with pytest.raises(SystemExit):
        literature.parse_args(["--steps", "publish"])
