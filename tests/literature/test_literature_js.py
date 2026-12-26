from __future__ import annotations

import json
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "static" / "js"
PAPER = {"base": "/api/literature/7", "pdf": "/api/literature/7/pdf"}
ALLOWED = {
    "a": {"href", "target", "rel"}, "img": {"src", "alt", "loading", "decoding"}, "span": {"class", "data-display"},
    "button": {"type", "class", "aria-pressed", "aria-label"}, "div": {"class", "tabindex"}, "pre": {"tabindex"},
    "p": {"class"}, "figure": {"class"}, "table": {"class"}, "th": {"class"}, "td": {"class"}, "li": {"value", "style"},
}
BARE = {"br", "strong", "em", "u", "sub", "sup", "code", "ul", "ol", "h2", "h3", "h4", "h5", "h6", "hr", "blockquote",
        "figcaption", "thead", "tbody", "tr"}

_NODE = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
for(const f of ["markdown.js", "literature-md.js"]) vm.runInThisContext(fs.readFileSync(path.join(process.argv[1], f), "utf8"), {filename: f});
const {fn, texts, paper} = JSON.parse(fs.readFileSync(0, "utf8"));
const run = {model: t => mdHtml(t), body: t => litMd(t, paper), plain: litPlain, inline: litInline}[fn];
process.stdout.write(JSON.stringify(texts.map(run)));
"""

REPORT = """## 1Q の *実績* と `op_margin`
売上 **180** 百万円
費用は $5 から $10、式は $$y=x$$

1. 一つ目
2) 二つ目
- 印を変える
  - 字下げ
> 引用は ++段落++ になる
| 項目 | 1Q | 注 |
|:---|---:|---|
| 売上高 | ▲1,800 | a\\|b |
| 利益率 | 19.4% |
| <b>x</b> | **1** 倍 | ![図](figures/f01.png) |
###### 小さい見出し
[出典](https://example.com/?a=1&b="2") と [悪い](javascript:alert(1))
```
<script>alert('x')</script>
"""
REPORT_HTML = (
    '<h5>1Q の *実績* と <code>op_margin</code></h5><p>売上 <strong>180</strong> 百万円<br>費用は $5 から $10、式は $$y=x$$</p><ol><'
    'li>一つ目</li><li>二つ目</li></ol><ul><li>印を変える</li><li>字下げ</li></ul><p>引用は ++段落++ になる</p><div class="tbl-wrap"><tab'
    'le class="sheet fm-md-tbl"><thead><tr><th class="l">項目</th><th class="l">1Q</th><th class="l">注</th></tr></the'
    'ad><tbody><tr><td class="l">売上高</td><td class="num">▲1,800</td><td class="l">a\\</td><td class="l">b</td></tr><'
    'tr><td class="l">利益率</td><td class="num">19.4%</td></tr><tr><td class="l">&lt;b&gt;x&lt;/b&gt;</td><td class="'
    'l"><strong>1</strong> 倍</td><td class="l">![図](figures/f01.png)</td></tr></tbody></table></div><h6>小さい見出し</h6>'
    '<p><a href="https://example.com/?a=1&amp;b=&quot;2&quot;" target="_blank" rel="noopener noreferrer">出典</a> と ['
    '悪い](javascript:alert(1))<br>```<br>&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt;</p>'
)
HOSTILE = [
    "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "[x](javascript:alert(1))", "[x](JaVaScRiPt:alert(1))",
    "[x](data:text/html,<script>alert(1)</script>)", "<javascript:alert(1)>", "![x](javascript:alert(1))",
    "![x](https://evil.example/x.png)", "![x](figures/../../../etc/passwd)", "![x](figures/f01.svg?x)",
    '![" onerror="alert(1)](figures/f01.png)', '[a](https://e.example/"onmouseover="alert(1))', "<https://e.example/'onclick='alert(1)>",
    r'[$x$](https://e.example/$\text{" onclick=alert(1)}$)', r'$\href{javascript:alert(1)}{x}$ $"><script>alert(1)</script>$',
    "`<b>`", "```\n<b>x</b>", "| <b>a</b> |\n|---|\n| <img src=x> |", "1.  <b>x</b>\n    <i>y</i>", "> <b>x</b>\n> > <i>y</i>",
    "\ue0000\ue001 \ue0009\ue001 `a`", "**<b>** ++<i>++ *<u>* _(<s>) ^(<s>)", "$$<b>$$", "$$\n<b>", "&lt;script&gt; &#60;b&#62;",
    "![x](pending:javascript:alert(1))", '![x](pending:https://e.example/"onclick="alert(1))', "![<b>](pending:https://e.example/<b>x)",
    "Figure 5 (p.7): <b>x</b>", "> Figure 5 (p.7): <b>x</b>", "1.  1.1: x'></li><script>",
]


def _run(fn: str, *texts: str) -> list[str]:
    out = subprocess.run(["node", "-e", _NODE, str(JS)], input=json.dumps({"fn": fn, "texts": texts, "paper": PAPER}),
                         check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def _one(fn: str, text: str) -> str:
    return _run(fn, text)[0]


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.bad: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        names = {k for k, _ in attrs}
        if tag not in BARE | ALLOWED.keys() or not names <= ALLOWED.get(tag, set()):
            self.bad.append(f"{tag} {attrs}")
        for name, value in attrs:
            if name == "href" and not value.startswith(("https://", "http://", "/api/literature/7/pdf")):
                self.bad.append(f"{tag} {name}={value}")
            if name == "src" and value != "/api/literature/7/figures/f01.png":
                self.bad.append(f"{tag} {name}={value}")


def test_model_reports_render_exactly_as_before() -> None:
    assert _one("model", REPORT) == REPORT_HTML


@pytest.mark.parametrize("fn", ["body", "inline", "plain"])
def test_hostile_text_never_becomes_markup(fn) -> None:
    for text, html in zip(HOSTILE, _run(fn, *HOSTILE), strict=True):
        tags = _Tags()
        tags.feed(html)
        assert not tags.bad, (text, html)


def test_math_is_kept_apart_from_money_and_from_other_marks() -> None:
    math, money, digits, inside = _run(
        "body", "Let $x_i*y_i$ and $\\alpha$.", "Income \\$130,000, net worth $5 million to $10 million, US$3-$4.",
        "| a |\n|---|\n| $-$0.0037 |", "$a \\$ b$")
    assert math == '<p>Let <span class="md-tex">x_i*y_i</span> and <span class="md-tex">\\alpha</span>.</p>'
    assert money == "<p>Income $130,000, net worth $5 million to $10 million, US$3-$4.</p>"
    assert '<span class="md-tex">-</span>0.0037' in digits
    assert inside == '<p><span class="md-tex">a \\$ b</span></p>'


def test_display_math_figures_and_quotes_become_blocks() -> None:
    math, figure, quote, broken = _run(
        "body", "Then\n\n$$a=b \\tag{1}$$\n\nholds.", "![Figure 1: [a] of $x$](figures/f01.png)",
        "> Figure 5 (p.7): sales", "$$ never closed\n\nnext")
    assert math == ('<p>Then</p><div class="lit-math" tabindex="0"><span class="md-tex" data-display>a=b \\tag{1}</span></div>'
                    "<p>holds.</p>")
    assert 'src="/api/literature/7/figures/f01.png"' in figure
    assert '<figcaption>Figure 1: [a] of <span class="md-tex">x</span></figcaption>' in figure
    assert quote.startswith("<blockquote><p>Figure 5 (p.7): sales</p>") and 'href="/api/literature/7/pdf#page=7"' in quote
    assert broken == "<p>$$ never closed</p><p>next</p>"


def test_a_figure_that_is_still_to_come_shows_its_caption_and_where_it_is() -> None:
    later, both = _run("body", "![Figure 2: $x$](pending:https://arxiv.org/html/1v1/x2.png)",
                       "![Left](pending:https://arxiv.org/html/1v1/a.png) ![Right](figures/f01.png)")
    assert "図はこれから取る" in later and 'href="https://arxiv.org/html/1v1/x2.png"' in later and "<img" not in later
    assert '<figcaption>Figure 2: <span class="md-tex">x</span></figcaption>' in later
    assert both.count("<figure") == 2 and both.index("Left") < both.index("f01.png") < both.index("Right")


def test_marks_used_in_papers() -> None:
    assert _one("inline", "**b** *i* ++u++ x_(s) y^(t) 5\\*\\* C++ and C++") == (
        "<strong>b</strong> <em>i</em> <u>u</u> x<sub>s</sub> y<sup>t</sup> 5** C++ and C++")
    assert _one("body", "**a\\\nb** c\nd") == "<p><strong>a<br>b</strong> c\nd</p>"
    assert _one("body", "[t](https://e.example/a_(b)) <https://e.example/?a=1&b=2>") == (
        '<p><a href="https://e.example/a_(b)" target="_blank" rel="noopener noreferrer">t</a> '
        '<a href="https://e.example/?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">https://e.example/?a=1&amp;b=2</a></p>')
    assert _one("plain", "S\\&P~500 rose 5\\%, *not* marked, $\\beta$") == (
        'S&amp;P\u00a0500 rose 5%, *not* marked, <span class="md-tex">\\beta</span>')


def test_lists_keep_their_numbers_and_nested_blocks() -> None:
    html = _one("body", "3.  3: **for** each\n    1.  3.1: fit\n\n    $$x$$\n4.  4: stop\n\nafter")
    assert html == (
        '<ol><li value="3"><p><strong>for</strong> each</p><ol><li value="1"'
        " style=\"list-style-type:'3.1 '\"><p>fit</p></li></ol>"
        '<div class="lit-math" tabindex="0"><span class="md-tex" data-display>x</span></div></li>'
        '<li value="4"><p>stop</p></li></ol><p>after</p>')


def test_tables_line_up_numbers_and_keep_escaped_pipes() -> None:
    html = _one("body", "| Model | IC |\n|----|----|\n| a\\|b | **0.0420** |\n| c | ++-0.07++ |\n| d |  |")
    assert '<th class="l">Model</th><th class="num">IC</th>' in html and '<td class="l">a|b</td>' in html
    assert '<td class="num"><strong>0.0420</strong></td>' in html and '<td class="num"><u>-0.07</u></td>' in html


def test_long_broken_text_does_not_stall_the_screen() -> None:
    _run("body", "$a" * 20000, "[a](" * 20000, "![" * 5000, "*a " * 20000, "++a" * 20000, ">" * 20000, "$" + "\\a" * 20000,
         "\n".join(" " * (2 * i) + "- x" for i in range(300)))


def test_katex_is_loaded_only_by_the_literature_tab_and_keeps_its_license() -> None:
    folder = ROOT / "static/vendor/katex-0.19.2"
    assert "MIT" in (folder / "LICENSE").read_text(encoding="utf-8")
    css = (folder / "katex.min.css").read_text(encoding="utf-8")
    fonts = {p.name for p in (folder / "fonts").iterdir()}
    assert fonts and all(name.endswith(".woff2") and f"fonts/{name}" in css for name in fonts)
    assert css.count(".woff2") == len(fonts)
    assert "katex" not in (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert "katex-0.19.2/katex.min" in (JS / "literature.js").read_text(encoding="utf-8")
