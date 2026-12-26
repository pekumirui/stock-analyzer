from __future__ import annotations

import pytest

from app.literature import markdown
from tests.literature.world import FILLER

BASE = "https://arxiv.org/html/2612.00001v1"


def _document(body: str) -> markdown.Document:
    source = f"<html><body><article><section><h2>1 Main</h2>{body}{FILLER}</section></article></body></html>"
    return markdown.from_arxiv_html(source.encode(), BASE)


def _text(body: str) -> str:
    return _document(body).sections[0].text.split("Returns move when")[0].strip()


def test_inline_math_and_dollar_amounts_stay_apart() -> None:
    math = '<math alttext="r_{t}=\\alpha%\n+\\beta" display="inline"><semantics><mi>junk</mi></semantics></math>'
    assert _text(f"<p>Pay $5 for {math} today.</p>") == r"Pay \$5 for $r_{t}=\alpha +\beta$ today."


def test_tex_that_the_page_could_not_draw_is_tidied() -> None:
    assert _text(r'<p><math alttext="\\ a=b,\quad\\" display="inline"></math></p>') == r"$a=b,\quad$"
    array = r"\begin{array}[]{@{}ll@{}}a&b\end{array}"
    assert _text(f'<p><math alttext="{array}" display="inline"></math></p>') == r"$\begin{array}{ll}a&b\end{array}$"


def test_an_equation_table_becomes_display_math_with_its_number() -> None:
    table = """<table class="ltx_equation ltx_eqn_table"><tr><td></td>
      <td><math alttext="\\displaystyle a" display="inline"></math></td><td><math alttext="\\displaystyle=b" display="inline"></math></td>
      <td class="ltx_eqn_cell ltx_eqn_eqno"><span class="ltx_tag ltx_tag_equation">(2a)</span></td></tr></table>"""
    assert _text(table) == r"$$a =b \tag{2a}$$"


def test_equations_under_one_number_stay_together() -> None:
    row = '<tr>{}<td></td><td><math alttext="\\displaystyle {}" display="inline"></math></td><td><math alttext="\\displaystyle={}" display="inline"></math></td></tr>'
    number = '<td rowspan="2" class="ltx_eqn_cell ltx_eqn_eqno"><span class="ltx_tag ltx_tag_equationgroup">(1)</span></td>'
    table = f'<table class="ltx_equationgroup ltx_eqn_table"><tbody>{row.format(number, "a", "b")}{row.format("", "c", "d")}</tbody></table>'
    assert _text(table) == r"$$\begin{aligned} a & =b \\ c & =d \end{aligned} \tag{1}$$"


def test_a_table_keeps_every_cell_in_its_column() -> None:
    table = """<table class="ltx_tabular"><thead><tr><th rowspan="2">Model</th><th colspan="2">US | JP</th></tr>
      <tr><th>IC</th><th>IR</th></tr></thead>
      <tbody><tr><td><p>A<br>B</p></td><td><span class="ltx_text ltx_font_bold">0.05</span></td>
      <td><span class="ltx_text ltx_ulem_uline">-1.7</span></td></tr>
      <tr><td><math alttext="|x|" display="inline"></math></td><td><span class="ltx_text ltx_framed ltx_framed_underline">2</span></td></tr></tbody></table>"""
    rows = [[c.strip() for c in line.replace(r"\|", "/").strip("|").split("|")] for line in _text(table).split("\n")]
    assert rows[0] == ["Model", "US / JP", ""]
    assert rows[2:] == [["", "IC", "IR"], ["A B", "**0.05**", "++-1.7++"], [r"$\vert x\vert$", "++2++", ""]]


def test_links_inside_the_paper_become_plain_text() -> None:
    body = """<p>See <cite>[<a href="#bib.bib1" title="long title">1</a>, <a href="#bib.bib2">2</a>]</cite>, Fig.
      <a href="#S1.F1" title="Figure 1">1</a> and <a href="https://example.com/data" class="x">the data</a>.</p>"""
    assert " ".join(_text(body).split()) == "See [1, 2], Fig. 1 and [the data](https://example.com/data)."


def test_footnotes_move_into_the_sentence() -> None:
    note = """<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">3</sup><span class="ltx_note_outer">
      <span class="ltx_note_content"><sup class="ltx_note_mark">3</sup><span class="ltx_tag ltx_tag_note">3</span>
      Daily data. </span></span></span>"""
    assert _text(f"<p>We use prices{note}.</p>") == "We use prices (footnote 3: Daily data.)."


def test_list_labels_survive_and_bullets_are_not_doubled() -> None:
    item = '<li class="ltx_item"><span class="ltx_tag ltx_tag_item">{}</span><div><p>{}</p></div></li>'
    text = _text(f"<ul>{item.format('•', 'plain')}</ul><p>x</p><ol>{item.format('4.', 'four')}</ol><p>y</p><ul>{item.format('(H1)', 'first')}</ul>")
    assert "- plain" in text and "4. four" in " ".join(text.split()) and "(H1) first" in text and "•" not in text


def test_embedded_images_vanish_and_drawn_boxes_keep_their_words() -> None:
    body = """<p><img src="data:image/png;base64,AAAA"></p>
      <svg><path d="M0 0"></path><foreignobject><p>Prompt: rank the stocks</p></foreignobject></svg>"""
    assert _text(body) == "Prompt: rank the stocks" and _document(body).figures == ()


def test_vector_figures_are_found_and_each_panel_keeps_its_caption() -> None:
    body = """<figure class="ltx_figure"><figure><object data="v/a.svg"></object><figcaption>(a) Left</figcaption></figure>
      <figure><img src="v/b.png"><figcaption>(b) Right</figcaption></figure><figcaption>Figure 1: Both</figcaption></figure>"""
    made = _document(body)
    assert made.figures == ("https://arxiv.org/html/v/a.svg", "https://arxiv.org/html/v/b.png")
    (waiting, *_) = markdown.await_figures(made.sections, made.figures)
    assert waiting.text.startswith("![(a) Left](pending:https://arxiv.org/html/v/a.svg)\n\n![(b) Right](pending:https://arxiv.org/html/v/b.png)")
    assert markdown.awaited_figures([waiting]) == made.figures
    text = markdown.settle_figures(waiting, {made.figures[0]: "figures/f01.svg"}).text
    assert text.startswith("![(a) Left](figures/f01.svg)\n\n(b) Right\n\nFigure 1: Both")


def test_a_figure_with_an_odd_address_or_caption_is_still_found_later() -> None:
    body = """<p>Before ![x] and [y](https://e.example/z).</p>
      <figure class="ltx_figure"><img src="v/a (1).png?s=%20"><figcaption>Figure 1: Both [a] of <em>f</em>(x)</figcaption></figure>"""
    made = _document(body)
    (waiting, *_) = markdown.await_figures(made.sections, made.figures)
    (url,) = markdown.awaited_figures([waiting])
    assert url == "https://arxiv.org/html/v/a%20%281%29.png?s=%20"
    assert "![Figure 1: Both [a] of *f*(x)](figures/f01.png)" in markdown.settle_figures(waiting, {url: "figures/f01.png"}).text
    assert "\n\nFigure 1: Both [a] of *f*(x)" in markdown.settle_figures(waiting, {}).text


def test_long_chapters_are_split_and_references_are_set_apart() -> None:
    md = "\n".join(["lead", "## 4 Results", "### 4.1 First", "a" * 15_000, "### 4.2 Second", "b" * 9_000,
                    "    ## not a heading", "```", "## code", "```", "## References", "[1] X", "## Appendix A", "c"])
    assert [(s.title, s.kind) for s in markdown.sections(md)] == [
        ("冒頭", "body"), ("4 Results / 4.1 First", "body"), ("4.2 Second", "body"), ("References", "references"), ("Appendix A", "body")]


@pytest.mark.parametrize("source", [b"", b"<html><body>No article</body></html>", b"<article><h2>A</h2><p>short</p></article>"])
def test_a_page_without_a_paper_is_an_error(source) -> None:
    with pytest.raises(markdown.ConversionError):
        markdown.from_arxiv_html(source, BASE)


def test_a_conversion_that_hangs_is_cut_off(monkeypatch) -> None:
    monkeypatch.setattr(markdown, "PANDOC_TIMEOUT_SEC", 0.001)
    with pytest.raises(markdown.ConversionError, match="終わらない"):
        markdown.pandoc("<p>x</p>")
