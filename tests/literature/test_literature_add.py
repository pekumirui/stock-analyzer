from __future__ import annotations

import httpx
import pytest

from app import config
from app.literature import additions, db, store
from app.literature.db import IdKind, State
from deploy.alert_patterns import should_page

from tests.literature.world import Paper, Work


def _ask(c, raw: str) -> dict:
    r = c.post("/api/literature/requests", json={"id": raw})
    assert r.status_code == 200, r.text
    return r.json()


def _work(engine, number: str):
    work_id = store.work_id_of(engine, IdKind.ARXIV, number)
    return store.work(engine, work_id).work if work_id else None


def test_an_asked_paper_is_listed_without_waiting_for_the_judge(c, world, engine) -> None:
    world.papers = [Paper("2505.15155", "Crude oil futures")]
    world.relevance = {"Crude oil futures": 0.05}
    assert _ask(c, "2505.15155v2")["outcome"] == "queued" == _ask(c, "https://arxiv.org/pdf/2505.15155")["outcome"]
    assert _work(engine, "2505.15155") is None

    world.run("--steps", "add")
    assert _work(engine, "2505.15155").state is State.WANTED and world.asked == []

    world.run("--steps", "judge,fetch")
    work = _work(engine, "2505.15155")
    assert work.state is State.READY and work.tags["target"] == "stock_return"
    assert _ask(c, "2505.15155") == {"outcome": "already", "number": {"kind": "arxiv", "value": "2505.15155"}, "work_id": work.work_id,
                                     "note": "もう載っている。"}
    world.got.clear()
    world.run("--steps", "add")
    assert world.got == []


def _doi(engine, value: str):
    work_id = store.work_id_of(engine, IdKind.DOI, value)
    return store.work(engine, work_id).work if work_id else None


def test_a_doi_is_looked_up_in_openalex_and_the_paper_waits_for_a_pdf(c, world, engine) -> None:
    world.works = [Work("W7", "A paper of a journal we do not read", source="S999", doi="https://doi.org/10.1111/abc.7")]
    assert _ask(c, "https://doi.org/10.1111/ABC.7")["number"] == {"kind": "doi", "value": "10.1111/abc.7"}
    _ask(c, "10.1111/none")
    world.run("--steps", "add,judge,fetch")
    work = _doi(engine, "10.1111/abc.7")
    assert (work.state, work.venue_name) == (State.NO_TEXT, "手で足した論文")
    assert "その番号の論文が無い" in _ask(c, "10.1111/none")["note"]


def test_without_the_openalex_key_a_doi_waits_and_arxiv_goes_on(c, world, engine, monkeypatch, capsys) -> None:
    monkeypatch.setattr(config, "OPENALEX_API_KEY", "")
    world.papers = [Paper("2505.15155", "Wanted")]
    _ask(c, "10.1111/abc.7")
    _ask(c, "2505.15155")
    world.run("--steps", "add")
    assert "OPENALEX_API_KEY が無い" in capsys.readouterr().out and _work(engine, "2505.15155").state is State.WANTED

    monkeypatch.setattr(config, "OPENALEX_API_KEY", "oa-secret")
    world.works = [Work("W7", "A paper of a journal we do not read", source="S999", doi="https://doi.org/10.1111/abc.7")]
    world.run("--steps", "add")
    assert _doi(engine, "10.1111/abc.7").state is State.WANTED


@pytest.mark.parametrize("relevance", [0.05, 0.3])
def test_a_paper_we_left_out_is_listed_at_once(c, world, engine, relevance) -> None:
    world.papers = [Paper("2612.00001", "Left out")]
    world.relevance = {"Left out": relevance}
    world.run()
    assert _ask(c, "10.48550/arXiv.2612.00001")["outcome"] == "listed"
    assert _work(engine, "2612.00001").state is State.WANTED
    world.run()
    assert _work(engine, "2612.00001").state is State.READY


def test_a_number_nobody_has_is_reported_once_and_told_when_asked_again(c, world, engine, capsys) -> None:
    assert "前に" not in _ask(c, "2612.99999")["note"]
    world.run("--steps", "add")
    world.run("--steps", "add")
    out = capsys.readouterr().out
    assert out.count("add unknown arxiv=2612.99999") == 1 and world.got == ["/api/query"]
    assert not any(should_page("batch", line) for line in out.splitlines())
    assert "その番号の論文が無い" in _ask(c, "2612.99999")["note"]


def test_the_request_stays_when_arxiv_refuses(c, world, engine) -> None:
    world.papers = [Paper("2505.15155", "Wanted")]
    _ask(c, "2505.15155")
    world.refuse = {"/api/query": 429}
    world.run("--steps", "add")
    world.refuse = {}
    world.run("--steps", "add")
    assert _work(engine, "2505.15155").state is State.WANTED


def test_a_text_the_judge_refuses_does_not_hide_an_asked_paper(c, world, engine) -> None:
    world.papers = [Paper("2505.15155", "Asked", html=None, pdf=None)]
    _ask(c, "2505.15155")
    for _ in range(4):
        world.gemini = [httpx.Response(400, json={"error": {"code": "safety", "message": "blocked"}})]
        world.run("--steps", "add,judge")
    assert _work(engine, "2505.15155").state is State.WANTED


@pytest.mark.parametrize(("raw", "number"), [
    ("2505.15155", (IdKind.ARXIV, "2505.15155")), ("arXiv:2505.15155v3", (IdKind.ARXIV, "2505.15155")),
    ("https://arxiv.org/abs/q-fin/0501001v1", (IdKind.ARXIV, "q-fin/0501001")), ("math.PR/0309136", (IdKind.ARXIV, "math.pr/0309136")),
    ("https://arxiv.org/pdf/2505.15155v1.pdf", (IdKind.ARXIV, "2505.15155")), ("https://doi.org/10.48550/arXiv.2505.15155", (IdKind.ARXIV, "2505.15155")),
    ("https://doi.org/10.1111/JOFI.1", (IdKind.DOI, "10.1111/jofi.1")),
])
def test_numbers_are_read_in_the_forms_people_paste(raw, number) -> None:
    assert additions.parse(raw) == number


@pytest.mark.parametrize("raw", ["", " ", "momentum", "2505.1", "2505.15155,2505.15156", "2505.15155&start=0", "../1", "10.1111/a|10.1111/b", "10.1111/a,b", 7, None])
def test_anything_else_is_refused(c, engine, raw) -> None:
    assert c.post("/api/literature/requests", json={"id": raw}).status_code in (400, 422)


def test_only_the_machine_itself_can_ask(c, engine) -> None:
    for header in ("X-Forwarded-For", "X-Real-IP"):
        r = c.post("/api/literature/requests", json={"id": "2505.15155"}, headers={header: "203.0.113.5"})
        assert r.status_code == 403


def test_without_a_database_nothing_is_made(c, world) -> None:
    assert c.post("/api/literature/requests", json={"id": "2505.15155"}).status_code == 404 and not db.db_path().exists()
