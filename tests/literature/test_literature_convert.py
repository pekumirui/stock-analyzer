from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.literature import convert, markdown, store
from app.literature.convert import Answer, Part, Result
from app.literature.db import IdKind, State, TextSource

from tests.literature.paper_pdf import make_pdf, paragraph

RECORD = store.Record({IdKind.DOI: "10.1/a"}, "A long enough title about stock returns", ("A Sato",), "We forecast.", "2026-01-01", "arxiv")


def _page(n: int) -> list[str]:
    return [line for k in range(4) for line in paragraph(n, k)]


def _text(lines: list[str]) -> str:
    return "\n\n".join(lines)


def _source(*pages: list[str]) -> convert.Source:
    return convert.read_pdf(make_pdf(pages))


def _whole(source: convert.Source, text: str, stop: str = "end_turn") -> Answer:
    return Answer(Part(1, len(source.pages)), text, stop)


@pytest.fixture
def waiting(engine):
    work_id = store.put_record(engine, RECORD).work_id
    store.save_judgement(engine, work_id, 0.9, {}, question_set="q", model="m")

    def attach(data: bytes) -> tuple[int, str]:
        store.attach_pdf(engine, work_id, data)
        return work_id, convert.digest(data)

    return attach


def test_a_long_paper_is_cut_into_even_parts_that_cover_every_page() -> None:
    parts = convert.plan(_source(*[_page(n) for n in range(1, 39)]))
    assert [(p.first, p.last) for p in parts] == [(1, 13), (14, 26), (27, 38)]


def test_each_part_carries_the_neighbouring_pages_and_says_which_pages_it_owns() -> None:
    source = _source(*[_page(n) for n in range(1, 39)])
    part = convert.plan(source)[1]
    prompt = convert.request_text(source, part, with_text=True)
    assert len(convert.read_pdf(convert.part_pdf(source, part)).pages) == 15
    assert "担当は p.14 から p.26" in prompt
    assert "===== p.13 =====" in prompt and "===== p.27 =====" in prompt and "===== p.28 =====" not in prompt


def test_parts_join_without_breaking_a_chapter_or_repeating_a_paragraph() -> None:
    source = _source(_page(1), _page(2), _page(3))
    spanning = paragraph(1, 9)[0] + " " + paragraph(2, 9)[0]
    md = convert.assemble(source, [
        Answer(Part(2, 2), f"{spanning}\n\n## 2 Data\n\nSecond.\n\n# 3 Results\n\nThird.", "end_turn"),
        Answer(Part(1, 1), f"# The Title\n\n## 1 Introduction\n\nFirst.\n\n## 2 Data\n\n{spanning}", "end_turn"),
        Answer(Part(3, 3), "## 3 Results\n\nFourth.\n\n## References\n\nSato (1999)", "end_turn"),
    ])
    assert md == (f"## 1 Introduction\n\nFirst.\n\n## 2 Data\n\n{spanning}\n\n## 2 Data\n\nSecond.\n\n## 3 Results\n\nThird.\n\n"
                  "Fourth.\n\n## References\n\nSato (1999)")


def test_a_code_block_cut_at_the_end_of_a_part_does_not_swallow_the_next_chapter() -> None:
    source = _source(_page(1), _page(2))
    md = convert.assemble(source, [Answer(Part(1, 1), "# T\n\n## 1 Prompt\n\n```\nYou are", "end_turn"),
                                   Answer(Part(2, 2), "## 2 Data\n\nB.", "end_turn")])
    assert [s.title for s in markdown.sections(md)] == ["1 Prompt", "2 Data"]


def test_numbered_sections_with_the_same_words_stay_apart() -> None:
    source = _source(_page(1), _page(2))
    md = convert.assemble(source, [Answer(Part(1, 1), "# T\n\n## 1 Data\n\n### 1.1 Results\n\nA.", "end_turn"),
                                   Answer(Part(2, 2), "### 1.2 Results\n\nB.", "end_turn")])
    assert "### 1.1 Results" in md and "### 1.2 Results" in md


def test_a_wrong_figure_page_is_corrected_from_the_caption_in_the_pdf() -> None:
    source = _source(["See Figure 2 below."], ["Figure 2: Returns by year."], ["Figure 3: A."], ["Figure 3: B."])
    md = convert.assemble(source, [_whole(source, "> Figure 2 (p.1): Returns by year.\n\n> Figure 3 (p.9): A.")])
    assert md == "> Figure 2 (p.2): Returns by year.\n\n> Figure 3 (p.9): A."


@pytest.mark.parametrize("wrapped", [
    "```markdown\n{}\n```", "以下が書き起こしです。\n\n{}", "Here is the transcription:\n\n```\n{}\n```", "{}\n\n---\n以上です。",
])
def test_chatter_and_fences_around_the_text_are_dropped(wrapped: str) -> None:
    source = _source(_page(1))
    text = "# T\n\n## 1 A\n\n" + _text(_page(1))
    assert convert.clean(wrapped.format(text), source) == text


def test_an_opening_sentence_of_the_paper_is_not_taken_for_chatter() -> None:
    source = _source(["Here is the evidence that investors overreact."])
    assert convert.clean("Here is the evidence that investors overreact.\n\nMore.", source).startswith("Here is")


@pytest.mark.parametrize(("stop", "keep", "reason"), [
    ("refusal", 1.0, "拒否"), ("max_tokens", 1.0, "max_tokens"), ("end_turn", 0.0, "空"), ("end_turn", 0.3, "短すぎる"), ("end_turn", 0.8, "p.5 の文が無い"),
])
def test_an_unusable_answer_is_not_saved_and_leaves_the_reason(engine, waiting, stop, keep, reason) -> None:
    pages = [_page(n) for n in range(1, 6)]
    data = make_pdf(pages)
    work_id, sha = waiting(data)
    lines = [line for page in pages for line in page]
    outcome = convert.settle(engine, work_id, sha, [_whole(convert.read_pdf(data), _text(lines[:int(len(lines) * keep)]), stop)])
    work = store.work(engine, work_id)
    assert outcome.result is Result.FAILED and reason in outcome.reason
    assert work.work.state is State.HAS_PDF and work.work.fail_reason == outcome.reason and len(work.toc) == 1


def test_a_summary_of_every_page_is_told_from_a_transcript(engine, waiting) -> None:
    pages = [_page(n) for n in range(1, 6)]
    data = make_pdf(pages)
    work_id, sha = waiting(data)
    summary = _text([f"Page {n} says that prices moved for several reasons and lists them." for n in range(1, 6)])
    assert "短すぎる" in convert.settle(engine, work_id, sha, [_whole(convert.read_pdf(data), summary)]).reason


def test_a_good_transcript_becomes_chapters(engine, waiting) -> None:
    data = make_pdf([["The Title", *_page(1)], [*_page(2), "References", "Quagga (1999)"]])
    work_id, sha = waiting(data)
    text = f"# The Title\n\n## 1 Introduction\n\n{_text(_page(1))}\n\n## 2 Data\n\n{_text(_page(2))}\n\n## References\n\nQuagga (1999)"
    assert convert.settle(engine, work_id, sha, [_whole(convert.read_pdf(data), text)]).result is Result.SAVED
    work = store.work(engine, work_id)
    assert [h.title for h in work.toc][1:] == ["1 Introduction", "2 Data", "References"]
    assert (work.work.state, work.work.text_source, work.work.needs_review) == (State.READY, TextSource.PDF_AI, False)
    assert store.search(engine, "Quagga").total == 0


def _review(engine, waiting, pages: list[list[str]], md: str) -> convert.Outcome:
    data = make_pdf(pages)
    work_id, sha = waiting(data)
    outcome = convert.settle(engine, work_id, sha, [_whole(convert.read_pdf(data), "# T\n\n## 1 A\n\n" + md)])
    assert store.work(engine, work_id).work.needs_review is (outcome.result is Result.REVIEW)
    return outcome


def test_numbers_that_the_pdf_does_not_have_ask_for_review(engine, waiting) -> None:
    md = _text(_page(1)) + "\n\n| a | b |\n|---|---|\n| 91.234 | 92.345 |\n| 93.456 | 94.567 |"
    outcome = _review(engine, waiting, [_page(1)], md)
    assert outcome.result is Result.REVIEW and "91.234" in outcome.reason


def test_the_way_numbers_are_written_does_not_ask_for_review(engine, waiting) -> None:
    pages = [[*_page(1), "Sales were 1,234,567 and 2,345 and 0.1230.456 and 3. 14 and 3,000."]]
    md = _text(_page(1)) + "\n\nSales were $1{,}234{,}567$ and 2345 and 0.123 and 0.456 and 3.14 and 3000.\n\n> Figure 777 (p.888): x"
    outcome = _review(engine, waiting, pages, md.replace("Figure 777", "Figure 7"))
    assert outcome.result is Result.SAVED


def test_numbers_inside_a_figure_may_be_left_out_but_a_table_may_not(engine, waiting) -> None:
    ticks = [f"{n}.{n}5" for n in range(100, 140)]
    text = _text(_page(1))
    figure = _review(engine, waiting, [[*_page(1), *ticks, "Figure 1: Returns."]], text + "\n\n> Figure 1 (p.1): Returns.")
    table = _review(engine, waiting, [[*_page(1), *ticks, "Table 1: Returns."]], text + "\n\nTable 1: Returns.")
    assert figure.result is Result.SAVED
    assert table.result is Result.REVIEW and "抜けている p.1" in table.reason


def test_a_page_left_out_of_the_middle_asks_for_review(engine, waiting) -> None:
    pages = [_page(n) for n in range(1, 8)]
    outcome = _review(engine, waiting, pages, _text([line for n in (1, 2, 4, 5, 6, 7) for line in _page(n)]))
    assert outcome.result is Result.REVIEW and "p.3" in outcome.reason


def test_a_scan_without_letters_is_saved_but_asks_for_review(engine, waiting) -> None:
    outcome = _review(engine, waiting, [[], []], _text(_page(1)))
    assert outcome.result is Result.REVIEW and "照合できない" in outcome.reason


def test_an_answer_for_a_replaced_pdf_is_thrown_away(engine, waiting) -> None:
    old = make_pdf([_page(1)])
    work_id, sha = waiting(old)
    waiting(make_pdf([_page(2)]))
    outcome = convert.settle(engine, work_id, sha, [_whole(convert.read_pdf(old), "## A\n\n" + _text(_page(1)))])
    assert outcome.result is Result.STALE and store.work(engine, work_id).work.state is State.HAS_PDF


def test_a_pdf_attached_while_saving_wins(engine, waiting, monkeypatch) -> None:
    data = make_pdf([_page(1)])
    work_id, sha = waiting(data)
    keep = store.save_text

    def late(*args, **kwargs):
        waiting(make_pdf([_page(2)]))
        monkeypatch.setattr(store, "save_text", keep)
        return keep(*args, **kwargs)

    monkeypatch.setattr(store, "save_text", late)
    outcome = convert.settle(engine, work_id, sha, [_whole(convert.read_pdf(data), "## A\n\n" + _text(_page(1)))])
    assert outcome.result is Result.STALE and store.work(engine, work_id).work.state is State.HAS_PDF


def test_a_paper_that_keeps_failing_leaves_the_queue_until_a_new_pdf_comes(engine, waiting) -> None:
    data = make_pdf([_page(1)])
    work_id, sha = waiting(data)
    for _ in range(store.MAX_FAILURES):
        assert [w.work_id for w in store.awaiting_conversion(engine)] == [work_id]
        convert.settle(engine, work_id, sha, [Answer(Part(1, 1), "", "refusal")])
    assert store.awaiting_conversion(engine) == [] and store.work(engine, work_id).work.state is State.HAS_PDF
    waiting(make_pdf([_page(2)]))
    assert [w.work_id for w in store.awaiting_conversion(engine)] == [work_id]


@pytest.mark.parametrize("data", [b"%PDF-1.7 broken", make_pdf([["x"]] * 301)])
def test_a_pdf_that_cannot_be_read_or_is_a_book_fails_with_the_reason(engine, waiting, data) -> None:
    work_id, sha = waiting(data)
    outcome = convert.settle(engine, work_id, sha, [])
    assert outcome.result is Result.FAILED and ("開けない" in outcome.reason or "301 ページ" in outcome.reason)


def test_parts_can_be_cut_out_of_a_pdf_by_several_threads_at_once() -> None:
    source = _source(*(_page(n) for n in range(1, 41)))

    def pages(part: Part) -> tuple[str, ...]:
        return convert.read_pdf(convert.part_pdf(source, part)).pages

    parts = convert.plan(source) * 20
    with ThreadPoolExecutor(6) as pool:
        assert list(pool.map(pages, parts)) == [source.pages[p.first - 1 - (p.first > 1):p.last + 1] for p in parts]


def test_a_broken_bookmark_is_skipped_and_the_paper_is_still_read() -> None:
    names = ["Introduction".encode("utf-16"), b"\xfe\xff\xd8\x00\x00A", b"\xfe\xff" + "結論".encode("utf-16-be")]
    source = convert.read_pdf(make_pdf([paragraph(1, 1)], names))
    assert source.outline == ("Introduction", "結論") and len(source.pages) == 1
