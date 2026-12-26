from __future__ import annotations

import httpx
import pytest
from sqlalchemy import insert

from app import config
from app.literature import embed, related, store
from app.literature.db import CitationRow, IdKind, State
from deploy.alert_patterns import should_page

from tests.literature.world import Paper

LIMIT = "generativelanguage.googleapis.com/embed_content_free_tier_requests"


def _spent(quota: str, delay: str) -> httpx.Response:
    return httpx.Response(429, json={"error": {"code": 429, "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaMetric": LIMIT, "quotaId": quota}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}})


def _id(engine, title: str) -> int:
    return next(h.work.work_id for h in store.search(engine, states=tuple(State), limit=200).hits if h.work.title == title)


def _near(engine, title: str) -> list[str]:
    return [w.title for w in related.related(engine, _id(engine, title), 50).similar.works]


def _papers(world, *titles: str) -> None:
    world.papers += [Paper(f"2612.{len(world.papers) + n:05d}", title) for n, title in enumerate(titles, start=1)]


def test_near_papers_are_linked_in_both_directions_and_a_newcomer_moves_the_old_ones(world, engine) -> None:
    world.topics = {"A": {0: 1.0}, "B": {0: 0.9, 1: 0.44}, "Far": {0: 0.8, 5: 0.6}, "Newcomer": {0: 1.0, 1: 0.1}}
    _papers(world, "A", "B", "Far")
    world.run()
    assert (_near(engine, "A"), _near(engine, "B"), _near(engine, "Far")) == (["B"], ["A"], [])

    _papers(world, "Newcomer")
    world.run()
    assert _near(engine, "A") == ["Newcomer", "B"] and set(_near(engine, "B")) == {"A", "Newcomer"}
    assert _near(engine, "Newcomer") == ["A", "B"] and world.embedded.count("A") == 1


def test_only_the_eight_nearest_stay(world, engine) -> None:
    names = [f"Paper {n}" for n in range(12)]
    world.topics = {name: {0: 1.0, 1: n / 100} for n, name in enumerate(names)}
    _papers(world, *names)
    world.run("--steps", "collect,judge,relate")
    assert _near(engine, "Paper 0") == names[1:9]
    assert set(_near(engine, "Paper 11")) == set(names[3:11])


def test_a_reworded_paper_is_read_again(world, engine) -> None:
    world.topics = {"A": {0: 1.0}, "B": {0: 1.0}, "B2": {7: 1.0}}
    _papers(world, "A", "B")
    world.run()
    assert _near(engine, "A") == ["B"]
    world.papers[1].title = "B2"
    world.run()
    assert _near(engine, "A") == [] == _near(engine, "B2") and world.embedded.count("A") == 1


def test_rejected_papers_are_neither_read_nor_shown(world, engine) -> None:
    world.topics = {t: {0: 1.0} for t in ("In", "Unsure", "Out")}
    world.relevance = {"Unsure": 0.3, "Out": 0.05}
    _papers(world, "In", "Unsure", "Out")
    world.run()
    assert sorted(world.embedded) == ["In", "Unsure"] and _near(engine, "In") == ["Unsure"]


def test_running_again_reads_and_changes_nothing(world, engine, capsys) -> None:
    world.topics = {t: {0: 1.0} for t in "AB"}
    _papers(world, "A", "B")
    world.run()
    capsys.readouterr()
    world.run()
    assert "embedded=0 relinked=0" in capsys.readouterr().out and len(world.embedded) == 2


def test_the_minute_limit_waits_and_the_daily_limit_leaves_the_rest_for_the_next_run(world, engine, capsys, monkeypatch) -> None:
    monkeypatch.setattr(embed, "TEXTS_PER_REQUEST", 2)
    world.topics = {t: {0: 1.0} for t in "ABC"}
    _papers(world, *"ABC")
    world.embed_replies = [_spent("EmbedContentRequestsPerMinutePerUserPerProjectPerModel-FreeTier", "24s")]
    world.run("--steps", "collect,judge")
    world.run("--steps", "relate", "--limit", "2")
    assert 25.0 in world.slept and len(world.embedded) == 2

    world.embed_replies = [_spent("EmbedContentRequestsPerDayPerUserPerProjectPerModel-FreeTier", "24s")]
    assert world.run("--steps", "relate") == 0
    out = capsys.readouterr().out
    assert "relate stopped=daily_limit" in out and not any(should_page("batch", line) for line in out.splitlines())

    world.run("--steps", "relate")
    assert sorted(world.embedded) == ["A", "B", "C"] and set(_near(engine, "A")) == {"B", "C"}


def test_we_send_fewer_texts_a_minute_than_the_limit(world, monkeypatch) -> None:
    monkeypatch.setattr(embed, "TEXTS_PER_REQUEST", 2)
    monkeypatch.setattr(embed, "TEXTS_PER_MINUTE", 4)
    _papers(world, *(f"Paper {n}" for n in range(7)))
    world.run("--steps", "collect,judge")
    began = world.now
    world.run("--steps", "relate")
    assert len(world.embedded) == 7 and 60 <= world.now - began < 120


def test_a_failing_service_stops_after_three_and_raises_an_alert(world, engine, monkeypatch, capsys) -> None:
    monkeypatch.setattr(embed, "TEXTS_PER_REQUEST", 1)
    _papers(world, *(f"Paper {n}" for n in range(6)))
    world.embed_replies = [httpx.Response(500)] * 6
    world.run()
    assert len(world.embed_replies) == 3
    assert any(should_page("batch", line) for line in capsys.readouterr().out.splitlines())


def test_papers_are_not_blamed_while_the_api_refuses_everything(world, engine) -> None:
    world.topics = {t: {0: 1.0} for t in "AB"}
    _papers(world, "A", "B")
    world.run("--steps", "collect,judge,fetch")
    refused = httpx.Response(400, json={"error": {"code": 400, "message": "User location is not supported for the API use."}})
    for _ in range(4):
        world.embed_replies = [refused]
        world.run("--steps", "relate")
    works = [h.work for h in store.search(engine, states=tuple(State)).hits]
    assert {(w.state, w.fail_reason) for w in works} == {(State.READY, None)} and _near(engine, "A") == []

    world.run("--steps", "relate")
    assert _near(engine, "A") == ["B"]


def test_without_a_key_nothing_is_read(world, engine, monkeypatch, capsys) -> None:
    _papers(world, "A")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    assert world.run("--steps", "relate") == 0
    assert "GEMINI_API_KEY が無い" in capsys.readouterr().out and world.embedded == []


@pytest.fixture
def cited(world, engine) -> dict[str, int]:
    world.relevance = {"Rejected": 0.05}
    _papers(world, "Survey", "Classic", "Follower", "Rejected")
    world.run()
    ids = {title: _id(engine, title) for title in ("Survey", "Classic", "Follower", "Rejected")}
    numbers = {"Survey": "W1", "Classic": "W2", "Rejected": "W3"}
    for paper in world.papers:
        if paper.title in numbers:
            store.put_record(engine, store.Record({IdKind.ARXIV: paper.number, IdKind.OPENALEX: numbers[paper.title]}, paper.title,
                                                  paper.authors, paper.abstract, "2026-12-01", "arxiv"))
    rows = [("Survey", "W2"), ("Survey", "W3"), ("Survey", "W999"), ("Survey", "W1"), ("Follower", "W2"), ("Rejected", "W2")]
    with engine.begin() as conn:
        conn.execute(insert(CitationRow), [{"work_id": ids[a], "cited_openalex": b} for a, b in rows])
    return ids


def test_citations_show_only_papers_we_hold(c, cited) -> None:
    survey = c.get(f"/api/literature/{cited['Survey']}").json()["related"]
    classic = c.get(f"/api/literature/{cited['Classic']}").json()["related"]
    assert [i["work_id"] for i in survey["cites"]["items"]] == [cited["Classic"]] and survey["cited_by"] == {"total": 0, "items": []}
    assert {i["title"] for i in classic["cited_by"]["items"]} == {"Survey", "Follower"} and classic["cited_by"]["total"] == 2
    (item,) = survey["cites"]["items"]
    assert (item["published"], item["venue_name"]) == ("2026-12-01", "arXiv") and item["tags"]


def test_long_lists_are_cut_but_say_how_many_there_are(engine, cited) -> None:
    found = related.related(engine, cited["Classic"], 1)
    assert (len(found.cited_by.works), found.cited_by.total) == (1, 2)
