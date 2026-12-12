from __future__ import annotations

import html
import re
from html.parser import HTMLParser

FOOTNOTE = re.compile(r"^[(（]注[)）]")
PROSE_CELL_CHARS = 30
PROSE_CELL_MAX_DIGITS = 0.2


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text).replace("　", " ").replace("\xa0", " ")).strip()


def _prose_cell(cell: str) -> bool:
    return len(cell) >= PROSE_CELL_CHARS and sum(ch.isdigit() for ch in cell) < PROSE_CELL_MAX_DIGITS * len(cell)


class _Prose(HTMLParser):
    SKIP = frozenset({"script", "style", "head", "ix:header"})
    BLOCK = frozenset({"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section"})

    def __init__(self, table_rows: bool, whole_tables: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.table_rows = table_rows
        self.whole_tables = whole_tables
        self._skip = 0
        self._table = 0
        self._row: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "table":
            self._table += 1
        elif self._table and tag == "tr":
            self._row = []
        elif self._table and tag in ("td", "th"):
            self._row.append([])
        elif self._table and self._row and tag in self.BLOCK:
            self._row[-1].append(" ")
        elif not self._table and tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "table":
            self._table = max(0, self._table - 1)
        elif self._table and tag == "tr":
            cells = [c for c in (squash("".join(cell)) for cell in self._row) if c]
            if self.whole_tables and cells:
                self.parts.append("\n" + "\t".join(cells) + "\n")
            elif self.table_rows and any(_prose_cell(c) for c in cells):
                self.parts.append("\n" + " ".join(cells) + "\n")
            self._row = []
        elif not self._table and tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if not self._table:
            self.parts.append(data)
        elif self._row:
            self._row[-1].append(data)


def prose(raw_html: str, *, table_rows: bool = False, whole_tables: bool = False) -> str:
    p = _Prose(table_rows, whole_tables)
    p.feed(raw_html)
    p.close()
    lines = ("\t".join(map(squash, ln.split("\t"))) if whole_tables else squash(ln) for ln in "".join(p.parts).split("\n"))
    return "\n".join(ln for ln in lines if ln and not FOOTNOTE.match(ln))
