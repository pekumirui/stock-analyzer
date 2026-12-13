from __future__ import annotations

import re
from html.parser import HTMLParser

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.edinet.archive import archive_dir, rel_path
from app.edinet.textblocks import read_instance
from app.models import EdinetDocument

ANNUAL = "120"
MAIN = 1
SECTIONS = (
    ("major", "MajorFacilitiesTextBlock", "主要な設備の状況"),
    ("plan", "PlannedAdditionsRetirementsEtcOfFacilitiesTextBlock", "設備の新設、除却等の計画"),
)
_LINE_TAGS = frozenset(("p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6"))
_TITLE_TAGS = frozenset(("h1", "h2", "h3"))
_SPACE = re.compile(r"[ \t\r\n\f]+")


def _span(raw: str | None) -> int:
    return int(raw) if raw and raw.strip().isdigit() and int(raw) > 0 else 1


def _join(lines: list[str]) -> str:
    return "\n".join(s for s in (_SPACE.sub(" ", x).strip() for x in lines) if s)


class _Layout(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.lines: list[str] = [""]
        self.depth = 0
        self.title = False
        self.rows: list[list[dict]] = []
        self.row: list[dict] | None = None
        self.cell: dict | None = None

    def _flush_text(self) -> None:
        text = _join(self.lines)
        if text and not (self.title and "【" in text):
            self.blocks.append({"kind": "text", "text": text})
        self.lines = [""]
        self.title = False

    def _close_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.cell["text"] = _join(self.lines)
            self.row.append(self.cell)
        self.cell = None
        self.lines = [""]

    def _close_row(self) -> None:
        self._close_cell()
        if self.row is not None:
            self.rows.append(self.row)
        self.row = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self._flush_text()
                self.rows = []
        elif self.depth == 1 and tag == "tr":
            self._close_row()
            self.row = []
        elif self.depth == 1 and tag in ("td", "th"):
            self._close_cell()
            a = dict(attrs)
            self.cell = {"text": "", "colspan": _span(a.get("colspan")), "rowspan": _span(a.get("rowspan"))}
        elif tag in _LINE_TAGS:
            if self.depth or tag == "br":
                self.lines.append("")
            else:
                self._flush_text()
                self.title = tag in _TITLE_TAGS

    def handle_endtag(self, tag):
        if tag == "table" and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self._close_row()
                if self.rows:
                    self.blocks.append({"kind": "table", "rows": self.rows})
                self.rows = []
                self.lines = [""]
        elif self.depth == 1 and tag in ("td", "th"):
            self._close_cell()
        elif self.depth == 1 and tag == "tr":
            self._close_row()
        elif tag in _LINE_TAGS and tag != "br":
            if self.depth:
                self.lines.append("")
            else:
                self._flush_text()

    def close(self) -> None:
        super().close()
        self._flush_text()

    def handle_data(self, data):
        if self.depth and self.cell is None:
            return
        self.lines[-1] += data


def layout(html: str) -> list[dict]:
    p = _Layout()
    p.feed(html)
    p.close()
    return p.blocks


def latest_annual(db: Session, code5: str) -> EdinetDocument | None:
    T = EdinetDocument
    return db.scalars(
        select(T)
        .where(T.code == code5, T.doc_type_code == ANNUAL, T.xbrl_flag.is_(True),
               T.withdrawal_status != "2", T.disclosure_status == "0", T.doc_info_edit_status != "1")
        .order_by(T.submit_datetime.desc(), T.file_date.desc(), T.seq_number.desc())
        .limit(1)
    ).first()


def sections(content: bytes, doc_id: str) -> list[dict]:
    facts = read_instance(content, doc_id).facts
    return [
        {"key": key, "title": title, "blocks": layout(facts[name]) if name in facts else None}
        for key, name, title in SECTIONS
    ]


def facilities(db: Session, code5: str) -> dict:
    doc = latest_annual(db, code5)
    if doc is None:
        return {"code": code5, "status": "no_annual_report", "doc_id": None, "period_end": None,
                "submitted_at": None, "sections": []}
    head = {
        "code": code5,
        "doc_id": doc.doc_id,
        "period_end": doc.period_end.isoformat() if doc.period_end else None,
        "submitted_at": doc.submit_datetime.isoformat(sep=" ", timespec="minutes") if doc.submit_datetime else None,
    }
    path = archive_dir() / rel_path(doc.doc_type_code, doc.doc_id, MAIN)
    if not path.is_file():
        return {**head, "status": "zip_missing", "sections": []}
    return {**head, "status": "ok", "sections": sections(path.read_bytes(), doc.doc_id)}
