from __future__ import annotations

from dataclasses import replace

import pytest

from app.lake.decisions import Choice
from app.literature import labels, store
from app.literature.db import IdKind, State, TextSource
from app.literature.judge import QUESTIONS
from app.literature.markdown import Section
from app.literature.store import Record, Tag

from tests.literature.paper_pdf import make_pdf
from tests.literature.world import Article, put_figures

SCRIPT = "<script>alert(1)</script>"
PAPER = Record(ids={IdKind.ARXIV: "2612.00001"}, title="Momentum in stock returns", authors=("Hanako Yamada", "J. Doe"),
               abstract="We forecast stock returns.", published="2026-12-20", venue="arxiv",
               landing_url="https://arxiv.org/abs/2612.00001", pdf_url="https://arxiv.org/pdf/2612.00001")
SURE = {"target": Tag("stock_return", 0.9), "country": Tag("japan", 0.9), "method": Tag("llm", 0.3)}


def _put(engine, number: str, *, relevance: float = 0.9, tags=SURE, **changed) -> int:
    work_id = store.put_record(engine, replace(PAPER, ids={IdKind.ARXIV: number}, **changed)).work_id
    store.save_judgement(engine, work_id, relevance, tags, question_set="q", model="m")
    return work_id


@pytest.fixture
def ready(engine) -> int:
    work_id = _put(engine, "2612.00001")
    store.save_text(engine, work_id, [Section("1 Intro", "body", "The AI model beats the market."),
                                      Section("2 Data", "body", "Daily prices beat the market."),
                                      Section("References", "references", "Zebrafish (1999)")], TextSource.ARXIV_HTML)
    return work_id


def _list(c, **params) -> dict:
    r = c.get("/api/literature", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _ids(c, **params) -> list[int]:
    return [i["work_id"] for i in _list(c, **params)["items"]]


def _counts(body: dict, key: str) -> dict[str, tuple[str, int]]:
    facet = next(f for f in body["facets"] if f["key"] == key)
    return {o["value"]: (o["name"], o["count"]) for o in facet["options"]}


def test_every_tag_the_judge_can_give_has_a_japanese_name() -> None:
    asked = {q.key: {value for value, _ in q.criteria} for q in QUESTIONS if isinstance(q, Choice)}
    assert {key: set(kind.values) for key, kind in labels.TAGS.items()} == asked
    names = [name for kind in labels.TAGS.values() for name in kind.values.values()]
    assert len(names) == len(set(names)), "札は種類の名前なしで並ぶので、日本語名を重ねない"


def test_list_shows_new_papers_first_and_only_the_listed_states(c, engine, ready) -> None:
    older = _put(engine, "2501.00001", title="Earnings surprises", published="2025-01")
    unsure = _put(engine, "2612.00003", title="Unsure", relevance=0.3)
    _put(engine, "2612.00004", title="Unrelated", relevance=0.01)

    body = _list(c)

    assert [i["work_id"] for i in body["items"]] == [ready, older]
    assert (body["total"], body["views"]) == (2, {"listed": 2, "borderline": 1})
    first, second = body["items"]
    assert first["venue_name"] == "arXiv" and first["match"] is None and first["marks"] == []
    assert first["tags"] == [{"key": "target", "value": "stock_return", "name": "個別株のリターン"},
                             {"key": "country", "value": "japan", "name": "日本"}]
    assert [m["name"] for m in second["marks"]] == ["本文なし"]
    (item,) = _list(c, view="borderline")["items"]
    assert item["work_id"] == unsure and [m["name"] for m in item["marks"]] == ["微妙", "本文なし"]


def test_a_paper_listed_by_its_title_alone_says_so(c, engine) -> None:
    _put(engine, "2612.00005", title="Trust and momentum", abstract="", relevance=0.92)
    (item,) = _list(c)["items"]
    assert [m["name"] for m in item["marks"]] == ["題名だけで判定", "本文なし"]


def test_filters_narrow_and_each_choice_counts_with_the_other_filters_on(c, engine, ready) -> None:
    japan = _put(engine, "2501.00001", published="2025-01-01", tags={"target": Tag("earnings", 0.9), "country": Tag("japan", 0.9)})
    us = _put(engine, "2501.00002", published="2025-02-01", tags={"target": Tag("earnings", 0.9), "country": Tag("us", 0.9)})

    assert _ids(c, year="2025") == [us, japan] and _ids(c, text="yes") == [ready] and _ids(c, text="no") == [us, japan]
    assert _ids(c, venue="arxiv", target="earnings", country="japan") == [japan] and _ids(c, venue="nobody") == []

    body = _list(c, target="earnings", country="japan")
    assert _counts(body, "target") == {"stock_return": ("個別株のリターン", 1), "earnings": ("業績・決算", 1)}
    assert _counts(body, "country") == {"us": ("米国", 1), "japan": ("日本", 1)}
    assert _counts(body, "year") == {"2025": ("2025年", 1)}
    assert _counts(_list(c, year="1999"), "year") == {"2026": ("2026年", 1), "2025": ("2025年", 2), "1999": ("1999年", 0)}


def test_sorting_and_paging(c, engine, ready) -> None:
    strong = _put(engine, "2401.00001", published="2024-01-01", relevance=0.99)
    assert _ids(c) == [ready, strong] and _ids(c, sort="relevance") == [strong, ready] == _ids(c, sort="added")
    assert _ids(c, limit=1, offset=1) == [strong] and _ids(c, offset=9) == []


def test_search_says_where_it_matched_and_short_words_look_only_at_the_abstract(c, engine, ready) -> None:
    body = _list(c, q="beat market")
    (item,) = body["items"]
    assert item["match"] == {"seq": 1, "section": "1 Intro", "snippet": "The AI model beats the market.", "sections": 2}
    assert body["abstract_only"] is False and _ids(c, q="Zebrafish") == []

    short = _list(c, q="AI")
    assert short["abstract_only"] is True and short["total"] == 0
    assert _ids(c, q="AI model") == [ready]
    for odd in ('"', "*", "zz OR", "NEAR(", "%", "🙂🙂🙂"):
        assert _list(c, q=odd)["total"] == 0
    _list(c, q="\x00")


def test_a_paper_opens_with_its_contents_and_sections(c, ready) -> None:
    body = c.get(f"/api/literature/{ready}").json()
    assert (body["title"], body["authors"], body["abstract"]) == (PAPER.title, list(PAPER.authors), PAPER.abstract)
    assert body["ids"] == [{"kind": "arxiv", "value": "2612.00001"}]
    assert (body["landing_url"], body["source_pdf_url"], body["pdf_url"]) == (PAPER.landing_url, PAPER.pdf_url, None)
    assert (body["has_text"], body["text_note"]) == (True, "")
    assert [(h["seq"], h["title"], h["kind"]) for h in body["toc"]] == [
        (1, "1 Intro", "body"), (2, "2 Data", "body"), (3, "References", "references")]
    assert c.get(f"/api/literature/{ready}/sections/1").json() == {
        "seq": 1, "title": "1 Intro", "kind": "body", "text": "The AI model beats the market."}


def test_a_paper_without_text_says_why_and_a_pdf_conversion_says_what_to_check(c, engine) -> None:
    work_id = _put(engine, "2612.00005", withdrawn=True)
    store.mark_no_text(engine, work_id, "arXiv で取り下げ")
    body = c.get(f"/api/literature/{work_id}").json()
    assert body["has_text"] is False and body["toc"] == [] and body["text_note"] == labels.WITHOUT_TEXT[State.NO_TEXT]
    assert [m["key"] for m in body["marks"]] == ["no_text", "withdrawn"]

    store.attach_pdf(engine, work_id, b"%PDF-1.7 body")
    store.save_text(engine, work_id, [Section("1", "body", "x")], TextSource.PDF_AI, needs_review=True)
    body = c.get(f"/api/literature/{work_id}").json()
    assert body["text_note"] == labels.FROM_PDF + labels.NEEDS_REVIEW and "needs_review" in [m["key"] for m in body["marks"]]
    pdf = c.get(body["pdf_url"])
    assert (pdf.status_code, pdf.content, pdf.headers["content-type"]) == (200, b"%PDF-1.7 body", "application/pdf")
    assert pdf.headers["x-content-type-options"] == "nosniff" and pdf.headers["content-disposition"].startswith("inline")


def test_a_paper_from_jstage_says_it_is_waiting_and_then_names_the_source(c, world, engine) -> None:
    article = Article("10.11517/x1", make_pdf([["Momentum pays."]]))
    work_id = store.put_record(engine, replace(PAPER, ids={IdKind.DOI: article.doi}, venue="jsai_sig",
                                               pdf_url=f"https://www.jstage.jst.go.jp{article.folder}/_pdf"), asked=True).work_id
    store.mark_no_text(engine, work_id, store.NOTHING_TO_FETCH)
    body = c.get(f"/api/literature/{work_id}").json()
    assert (body["text_note"], body["credit"]) == (labels.AWAITS_JSTAGE, None) and body["attach"]

    world.articles = [article]
    world.run("--steps", "jstage")

    body = c.get(f"/api/literature/{work_id}").json()
    assert body["credit"] == {"name": "J-STAGE", "url": "https://www.jstage.jst.go.jp/browse/-char/ja"}
    assert body["text_note"] == labels.WITHOUT_TEXT[State.HAS_PDF]


def test_a_figure_opened_directly_cannot_run_scripts(c, engine, ready) -> None:
    put_figures(engine, ready, {"f01.svg": f"<svg xmlns='http://www.w3.org/2000/svg'>{SCRIPT}</svg>".encode(),
                                 "f02.png": b"\x89PNG\r\n\x1a\n"})
    svg = c.get(f"/api/literature/{ready}/figures/f01.svg")
    assert (svg.status_code, svg.headers["content-type"]) == (200, "image/svg+xml")
    assert svg.headers["content-security-policy"] == "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    assert svg.headers["x-content-type-options"] == "nosniff"
    assert c.get(f"/api/literature/{ready}/figures/f02.png").headers["content-type"] == "image/png"


def test_a_paper_whose_figures_are_still_to_come_says_so(c, engine) -> None:
    work_id = _put(engine, "2612.00006")
    text = "Text. ![A](pending:https://arxiv.org/html/1/a.png) ![A again](pending:https://arxiv.org/html/1/a.png) ![B](pending:https://arxiv.org/html/1/b.png)"
    store.save_text(engine, work_id, [Section("1", "body", text)], TextSource.ARXIV_HTML)
    body = c.get(f"/api/literature/{work_id}").json()
    assert body["has_text"] is True and body["text_note"] == labels.AWAITS_FIGURES.format(2)


@pytest.mark.parametrize("path", [
    "999", "999/sections/1", "999/pdf", "999/figures/f01.png", "{id}/sections/99", "{id}/pdf", "{id}/figures/f01.png",
    "{id}/figures/original.pdf", "{id}/figures/..%2Foriginal.pdf", "{id}/figures/%2e%2e%2f%2e%2e%2fliterature.db",
    "{id}/figures/f01.png%00.svg", "{id}/figures/f٠١.png",
])
def test_unknown_papers_and_crafted_paths_are_not_found(c, ready, path) -> None:
    assert c.get(f"/api/literature/{path.format(id=ready)}").status_code == 404


@pytest.mark.parametrize("path", ["0", "-1", "abc", "1e3", "99999999999999999999", "..%2f1/pdf",
                                  "1/sections/99999999999999999999", "?limit=0", "?limit=9999", "?year=20x6", "?sort=x"])
def test_values_out_of_range_are_refused(c, ready, path) -> None:
    joint = "" if path.startswith("?") else "/"
    assert c.get(f"/api/literature{joint}{path}").status_code in (404, 422)


def test_without_a_database_the_api_answers_not_found(c, world) -> None:
    for path in ("", "/1", "/1/pdf", "/1/figures/f01.png"):
        r = c.get(f"/api/literature{path}")
        assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND")
