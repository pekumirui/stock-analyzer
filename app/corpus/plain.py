from __future__ import annotations

import html
import re
from html.parser import HTMLParser

FOOTNOTE = re.compile(r"^[(（]注[)）]")


class _Prose(HTMLParser):
    SKIP = frozenset({"script", "style", "head", "table", "ix:header"})
    BLOCK = frozenset({"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def prose(raw_html: str) -> str:
    p = _Prose()
    p.feed(raw_html)
    p.close()
    text = html.unescape("".join(p.parts)).replace("　", " ").replace("\xa0", " ")
    lines = (re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n"))
    return "\n".join(ln for ln in lines if ln and not FOOTNOTE.match(ln))
