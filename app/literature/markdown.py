from __future__ import annotations

import copy
import re
import subprocess
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from urllib.parse import quote, urljoin

import pypandoc
from lxml import etree, html

PANDOC_TIMEOUT_SEC = 120
PANDOC_HEAP = "1024M"
MIN_BODY_CHARS = 2000
SPLIT_CHARS = 20_000
HEAD_TITLE = "冒頭"
BULLETS = frozenset("•-–—*∙◦·⋄▪∗⋆")
REFERENCES = re.compile(
    r"^(?:[\dA-Z]+\.?\s+)?(?:references?|bibliography|works cited|literature cited|参考文献|引用文献|文献)$", re.I,
)
DROPPED = (
    "ltx_authors", "ltx_title_document", "ltx_abstract", "ltx_pagination", "ltx_TOC", "ltx_listing_data", "ltx_ERROR",
    "ltx_rule", "ltx_filled_leader", "ltx_bib_cited", "ltx_dates", "ltx_nodisplay", "ltx_tag_listingline",
)
FENCE = re.compile(r"^\s*(```+|~~~+)")
FIGURE_OPEN, FIGURE_CAPTION, FIGURE_CLOSE, LINE_OPEN, LINE_CLOSE = "\ue000", "\ue001", "\ue002", "\ue003", "\ue004"
FIGURE = re.compile(f"{FIGURE_OPEN}(\\d+){FIGURE_CAPTION}([^{FIGURE_CLOSE}]*){FIGURE_CLOSE}")
FIGURE_AWAITED = "](pending:"
AWAITED = re.compile(r"!\[((?:(?!!\[).)*?)" + re.escape(FIGURE_AWAITED) + r"(https://[^\s()]+)\)", re.S)
URL_SAFE = "!#$%&'*+,/:;=?@~[]"
UNDERLINED = ("ltx_ulem_uline", "ltx_framed_underline")
ARRAY = re.compile(r"\\begin\{array\}(?:\[\w?\])?\{((?:@\{\}|[^{}])*)\}")
SAFE_TAG = re.compile(r"^[\w.\-*′' ]+$")


class ConversionError(Exception):
    pass


@dataclass(frozen=True)
class Section:
    title: str
    kind: str
    text: str


@dataclass(frozen=True)
class Document:
    sections: list[Section]
    figures: tuple[str, ...]


def _with_class(root: etree._Element, name: str) -> list[etree._Element]:
    return root.xpath(f".//*[contains(concat(' ', normalize-space(@class), ' '), ' {name} ')]")


def _has_class(el: etree._Element, name: str) -> bool:
    return name in (el.get("class") or "").split()


def _attached(root: etree._Element, el: etree._Element) -> bool:
    return el is root or any(a is root for a in el.iterancestors())


def _replace(el: etree._Element, new: etree._Element | None) -> None:
    parent = el.getparent()
    if new is None:
        el.drop_tree()
        return
    new.tail = el.tail
    el.tail = None
    parent.replace(el, new)


def _element(tag: str, text: str | None = None, **attrs: str) -> etree._Element:
    el = html.Element(tag, **attrs)
    el.text = text
    return el


def _tex(math: etree._Element) -> str:
    raw = math.get("alttext") or ""
    raw = " ".join(re.sub(r"(?<!\\)%\s*\n", " ", raw).split()).replace("</", "< /")
    raw = ARRAY.sub(lambda hit: r"\begin{array}{" + hit[1].replace("@{}", "") + "}", raw.replace(r"\begin{array}[]", r"\begin{array}"))
    return re.sub(r"^(?:\\\\\s*)+|(?:\s*\\\\)+$", "", raw)


def _math(tex: str, display: bool) -> etree._Element:
    kind = "math/tex; mode=display" if display else "math/tex"
    return _element("script", tex, type=kind)


def _is_math(node: etree._Element) -> bool:
    return isinstance(node.tag, str) and etree.QName(node.tag).localname == "math"


def _plain(el: etree._Element, *, math: str = "${}$") -> str:
    if not isinstance(el.tag, str):
        return ""
    if _is_math(el):
        return math.format(_tex(el))
    if el.tag == "br":
        return " "
    return (el.text or "") + "".join(_plain(child, math=math) + (child.tail or "") for child in el)


def _tex_of_cell(cell: etree._Element) -> str:
    parts: list[str] = []

    def text(value: str | None) -> None:
        if value and value.strip():
            words = re.sub(r"([\\{}$&#%_^])", r"\\\1", " ".join(value.split()))
            parts.append(rf"\text{{ {words} }}")

    def walk(node: etree._Element) -> None:
        if _is_math(node):
            parts.append(re.sub(r"^\\displaystyle\s*", "", _tex(node)))
        elif isinstance(node.tag, str):
            text(node.text)
            for child in node:
                walk(child)
                text(child.tail)

    walk(cell)
    return " ".join(p for p in parts if p)


def _equations(table: etree._Element) -> etree._Element:
    out = _element("div")
    rows: list[list[str]] = []
    number, together = "", 0
    for row in table.iter("tr"):
        for cell in _with_class(row, "ltx_eqn_eqno"):
            number = " ".join(_plain(cell).split()).removeprefix("(").removesuffix(")")
            together = _span(cell, "rowspan")
        cells = [c for c in row if isinstance(c.tag, str) and not _has_class(c, "ltx_eqn_eqno")]
        if parts := [tex for tex in map(_tex_of_cell, cells) if tex]:
            rows.append(parts)
        together -= 1
        if together > 0 or not rows:
            continue
        tex = " ".join(rows[0])
        if len(rows) > 1:
            tex = r"\begin{aligned} " + r" \\ ".join(" & ".join(parts) for parts in rows) + r" \end{aligned}"
        if number and SAFE_TAG.match(number):
            tex = rf"{tex} \tag{{{number}}}"
        block = _element("p")
        block.append(_math(tex, display=True))
        out.append(block)
        rows, number = [], ""
    return out


def _cells(row: etree._Element) -> list[etree._Element]:
    return [c for c in row if isinstance(c.tag, str) and (c.tag in ("td", "th") or _has_class(c, "ltx_td"))]


def _rows(table: etree._Element) -> Iterator[etree._Element]:
    for child in table:
        if not isinstance(child.tag, str):
            continue
        if child.tag == "tr" or _has_class(child, "ltx_tr"):
            yield child
        elif child.tag in ("thead", "tbody", "tfoot") or {"ltx_thead", "ltx_tbody", "ltx_tfoot"} & set(
                (child.get("class") or "").split()):
            yield from _rows(child)


def _span(cell: etree._Element, name: str) -> int:
    value = cell.get(name) or "1"
    return max(1, min(int(value), 200)) if value.isdigit() else 1


def _inline(cell: etree._Element) -> list[str | etree._Element]:
    out: list[str | etree._Element] = [cell.text or ""]
    for child in cell:
        if isinstance(child.tag, str):
            if child.tag == "script":
                out.append(_math(child.text or "", display=False))
            elif child.tag in ("strong", "em", "a", "sub", "sup") and not child.xpath(".//table|.//p|.//div"):
                same = copy.deepcopy(child)
                same.tail = None
                out.append(same)
            else:
                block = child.tag in ("p", "div", "tr", "td", "br", "li", "table")
                out += [" " if block else "", *_inline(child), " " if block else ""]
        out.append(child.tail or "")
    return out


def _put(cell: etree._Element, parts: list[str | etree._Element]) -> None:
    last = None
    for part in parts:
        if not isinstance(part, str):
            cell.append(part)
            last = part
        elif last is None:
            cell.text = (cell.text or "") + part
        else:
            last.tail = (last.tail or "") + part


def _trimmed(parts: list[str | etree._Element]) -> list[str | etree._Element]:
    out = list(parts)
    for end, strip in ((0, str.lstrip), (-1, str.rstrip)):
        while out and isinstance(out[end], str):
            out[end] = strip(out[end])
            if out[end]:
                break
            out.pop(end)
    return out


def _fill_spanned(line: list[list[str | etree._Element]], below: dict[int, int]) -> None:
    while below.get(len(line), 0) > 0:
        below[len(line)] -= 1
        line.append([])


def _table(table: etree._Element) -> etree._Element | None:
    for math in table.iter("script"):
        math.text = (math.text or "").replace(r"\|", r"\Vert ").replace("|", r"\vert ")
    for br in table.xpath(".//br"):
        _replace(br, _element("span", " "))
    grid: list[list[list[str | etree._Element]]] = []
    below: dict[int, int] = {}
    for row in _rows(table):
        line: list[list[str | etree._Element]] = []
        for cell in _cells(row):
            _fill_spanned(line, below)
            wide, tall = _span(cell, "colspan"), _span(cell, "rowspan")
            for n in range(wide):
                below[len(line)] = tall - 1
                line.append(_inline(cell) if n == 0 else [])
        _fill_spanned(line, below)
        if any(not isinstance(p, str) or p.strip() for parts in line for p in parts):
            grid.append(line)
    if not grid:
        return None
    width = max(map(len, grid))
    out = _element("table")
    for i, line in enumerate(grid):
        if i < 2:
            group = etree.SubElement(out, "tbody" if i else "thead")
        tr = etree.SubElement(group, "tr")
        for parts in line + [[]] * (width - len(line)):
            _put(etree.SubElement(tr, "td" if i else "th"), parts)
    return out


def _listing(el: etree._Element) -> etree._Element:
    lines = _with_class(el, "ltx_listingline")
    text = "\n".join(re.sub(r"[ \t\n]+", " ", _plain(line)).strip(" ") for line in lines) if lines else _plain(el)
    pre = _element("pre")
    pre.append(_element("code", re.sub(r"\n{3,}", "\n\n", text.replace("\xa0", " "))))
    return pre


def _note(el: etree._Element) -> etree._Element | None:
    mark = "".join("".join(m.itertext()) for m in _with_class(el, "ltx_note_mark")[:1]).strip()
    contents = _with_class(el, "ltx_note_content")
    if not contents or _has_class(el, "ltx_role_footnotemark"):
        return _element("span", f" (footnote {mark})") if mark else None
    body = contents[0]
    for name in ("ltx_note_mark", "ltx_note_type", "ltx_tag_note"):
        for extra in _with_class(body, name):
            extra.drop_tree()
    span = _element("span", f" (footnote {mark}: " if mark else " (footnote: ")
    _put(span, [*_trimmed(_inline(body)), ")"])
    return span


def _item_tag(tag: etree._Element) -> None:
    item = tag.getparent()
    label = " ".join(_plain(tag).split())
    numbered = re.fullmatch(r"\(?(\d+)[.)]?", label)
    first = item.getparent() is not None and item.getprevious() is None
    if numbered and item.getparent() is not None and item.getparent().tag == "ol":
        if first:
            item.getparent().set("start", numbered[1])
        tag.drop_tree()
        return
    tag.drop_tree()
    if not label or label in BULLETS:
        return
    target = next(iter(item.iter("p")), item)
    target.text = f"{label} {(target.text or '').lstrip()}"


def _links(root: etree._Element) -> None:
    for a in root.xpath(".//a"):
        href = a.get("href") or ""
        text = " ".join(a.text_content().split())
        if not href.startswith(("http://", "https://")) or not text:
            a.drop_tag()
            continue
        for name in list(a.attrib):
            if name != "href":
                del a.attrib[name]


def _figures(root: etree._Element, base: str) -> tuple[str, ...]:
    urls: dict[str, int] = {}
    spans: dict[etree._Element, etree._Element] = {}
    for img in root.xpath(".//img|.//object"):
        src = (img.get("src" if img.tag == "img" else "data") or "").strip()
        url = urljoin(base, src)
        if not src or src.startswith("data:") or not url.startswith("https://"):
            _replace(img, None)
            continue
        number = urls.setdefault(url, len(urls) + 1)
        span = _element("span", f"{FIGURE_OPEN}{number}{FIGURE_CAPTION}")
        span.append(_element("span", FIGURE_CLOSE))
        _replace(img, span)
        spans[span] = span
    for figure in reversed(root.xpath(".//figure")):
        captions = figure.xpath("./figcaption")
        inside = [span for span in spans if any(a is figure for a in span.iterancestors())]
        if len(captions) == 1 and len(inside) == 1:
            caption, span = captions[0], inside[0]
            end = span[0]
            span.remove(end)
            _put(span, _trimmed(_inline(caption)))
            span.append(end)
            if span.getparent() is not None:
                caption.drop_tree()
            del spans[span]
        figure.tag = "div"
    return tuple(urls)


def _underline(root: etree._Element) -> None:
    for name in UNDERLINED:
        for el in _with_class(root, name):
            marked = any(_has_class(a, "ltx_tabular") or _has_class(a, "ltx_caption") for a in el.iterancestors())
            if not marked or not el.text_content().strip():
                continue
            el.text = LINE_OPEN + (el.text or "")
            el.append(_element("span", LINE_CLOSE))


def _clean(root: etree._Element, base: str) -> tuple[str, ...]:
    for name in DROPPED:
        for el in _with_class(root, name):
            if _attached(root, el):
                el.drop_tree()
    for el in root.xpath(".//script|.//style|.//button|.//nav|.//comment()"):
        if isinstance(el.tag, str):
            el.drop_tree()
        elif el.getparent() is not None:
            el.drop_tree()
    for svg in root.xpath(".//svg"):
        if not _attached(root, svg):
            continue
        box = _element("div")
        for inner in svg.xpath(".//foreignobject"):
            if not any(a.tag == "foreignobject" for a in inner.iterancestors()):
                inner.tag = "div"
                inner.tail = None
                box.append(inner)
        _replace(svg, box if len(box) else None)
    for el in _with_class(root, "ltx_listing"):
        if _attached(root, el) and el.tag != "pre":
            _replace(el, _listing(el))
    for table in _with_class(root, "ltx_eqn_table"):
        if _attached(root, table):
            _replace(table, _equations(table))
    for math in [el for el in root.iter() if _is_math(el)]:
        tex = _tex(math)
        _replace(math, _math(tex, math.get("display") == "block") if tex else None)
    for tag in _with_class(root, "ltx_tag_item"):
        _item_tag(tag)
    for note in reversed(_with_class(root, "ltx_note")):
        if _attached(root, note):
            _replace(note, _note(note))
    _links(root)
    _underline(root)
    for sup in root.xpath(".//sup"):
        if re.fullmatch(r"[*†‡§¶\s]*", sup.text_content()):
            sup.drop_tag()
    for el in _with_class(root, "ltx_font_bold"):
        if el.tag == "span" and el.text_content().strip() and not el.xpath(".//p|.//div|.//table|ancestor::h1|ancestor::h2|ancestor::h3|ancestor::h4|ancestor::h5|ancestor::h6"):
            el.tag = "strong"
    for name in ("ltx_title_theorem", "ltx_title_proof"):
        for el in _with_class(root, name):
            el.tag = "p"
    figures = _figures(root, base)
    for table in reversed(_with_class(root, "ltx_tabular")):
        if _attached(root, table):
            _replace(table, _table(table))
    for el in _with_class(root, "ltx_bibliography"):
        if not el.xpath("./h2"):
            el.insert(0, _element("h2", "References"))
    return figures


def pandoc(source: str) -> str:
    command = [
        pypandoc.get_pandoc_path(), "+RTS", f"-M{PANDOC_HEAP}", "-RTS", "--sandbox", "--wrap=none",
        "--from=html", "--to=gfm-tex_math_gfm+tex_math_dollars-raw_html",
    ]
    try:
        done = subprocess.run(command, input=source.encode("utf-8"), capture_output=True, timeout=PANDOC_TIMEOUT_SEC, check=False)
    except subprocess.TimeoutExpired as e:
        raise ConversionError(f"pandoc が {PANDOC_TIMEOUT_SEC} 秒で終わらない") from e
    if done.returncode != 0:
        raise ConversionError(f"pandoc exit={done.returncode} {done.stderr.decode('utf-8', 'replace')[:200]}")
    return done.stdout.decode("utf-8")


def _polish(md: str) -> str:
    md = md.replace("\xa0", " ").replace("\r", "")
    md = re.sub(r"(?<!\\)\\\[([^\[\]\n]*?)\\\](?!\()", r"[\1]", md)
    md = re.sub(r"[ \t]+$", "", md, flags=re.M)
    md = re.sub(r"(?<!\\)\\(?=\n\n|\Z)", "", md)
    md = re.sub(r"^&nbsp;$", "", md, flags=re.M)
    md = re.sub(r"(?<=\w)\*{4}(?=\w)", "", md)
    md = re.sub(rf"{LINE_OPEN}(\s*)(.*?)(\s*){LINE_CLOSE}", r"\1++\2++\3", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def _chunks(md: str, level: int) -> list[tuple[str, str]]:
    mark = "#" * level + " "
    out: list[tuple[str, list[str]]] = [("", [])]
    fence = ""
    for line in md.split("\n"):
        hit = FENCE.match(line)
        if hit and (not fence or hit[1].startswith(fence)):
            fence = "" if fence else hit[1]
        if not fence and line.startswith(mark):
            out.append((" ".join(line[level + 1:].split()), []))
        else:
            out[-1][1].append(line)
    return [(title, "\n".join(lines).strip()) for title, lines in out]


def sections(md: str) -> list[Section]:
    out: list[Section] = []
    for title, body in _chunks(md, 2):
        if REFERENCES.match(title):
            out.append(Section(title, "references", body))
            continue
        parts = [(title or HEAD_TITLE, body)]
        if len(body) > SPLIT_CHARS:
            (_, head), *rest = _chunks(body, 3)
            if not head and rest:
                rest[0] = (f"{title} / {rest[0][0]}", rest[0][1])
            parts = [(title or HEAD_TITLE, head), *rest]
        out += [Section(name, "body", text) for name, text in parts if text]
    return out


def await_figures(sections: Sequence[Section], urls: Sequence[str]) -> list[Section]:
    def link(hit: re.Match[str]) -> str:
        number, caption = int(hit[1]), hit[2].strip()
        return f"![{caption}{FIGURE_AWAITED}{quote(urls[number - 1], safe=URL_SAFE)})" if number <= len(urls) else caption

    return [replace(s, text=FIGURE.sub(link, s.text)) for s in sections]


def awaited_figures(sections: Iterable[Section]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(hit[2] for s in sections for hit in AWAITED.finditer(s.text)))


def settle_figures(section: Section, links: Mapping[str, str]) -> Section:
    def link(hit: re.Match[str]) -> str:
        return f"![{hit[1]}]({links[hit[2]]})" if hit[2] in links else hit[1]

    return replace(section, text=AWAITED.sub(link, section.text))


def from_arxiv_html(source: bytes, base: str) -> Document:
    parser = html.HTMLParser(encoding="utf-8", remove_comments=True, huge_tree=False)
    try:
        root = html.document_fromstring(source, parser=parser)
    except (etree.LxmlError, ValueError) as e:
        raise ConversionError(f"HTML を読めない: {e}") from e
    articles = root.xpath("//article")
    if not articles:
        raise ConversionError("article が無い")
    article = articles[0]
    article.tail = None
    figures = _clean(article, base)
    out = sections(_polish(pandoc(html.tostring(article, encoding="unicode"))))
    chars = sum(len(FIGURE.sub("", s.text)) for s in out if s.kind == "body")
    if chars < MIN_BODY_CHARS:
        raise ConversionError(f"本文が {chars} 字しか無い")
    return Document(out, figures)
