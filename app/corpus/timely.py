from __future__ import annotations

import gzip
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from itertools import batched
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import corpus, disclosure_kinds
from app.corpus import JST, Document, Source
from app.corpus.plain import prose
from app.corpus.tanshin_pdf import SPACE_GAP
from app.models import BriefingDocument, Statement, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling
from app.xbrl.documents import load_html
from app.xbrl.pdf import garbled_page_indexes, read_pages

EXTRACTOR = "timely-pdf-1"
HTML_EXTRACTOR = "timely-html-1"
ZIP_EXTRACTOR = "timely-zip-1"
SUMMARY = "summary"
SECTION = "body"
DISCLOSURE_NO = 14

IN_CHUNK = 500

STATEMENT_KINDS = {
    "EarnForecastRevision": "forecast_revision",
    "REITEarnForecastRevision": "forecast_revision",
    "DividendForecastRevision": "dividend_revision",
    "REITDividendForecastRevision": "dividend_revision",
    "forecast_revision": "forecast_revision",
    "dividend_revision": "dividend_revision",
}


class Stop(Exception):
    pass


@dataclass(frozen=True)
class Notice:
    no: str
    code: str
    title: str
    published_at: datetime
    found: tuple[str, ...]
    pdf_name: str | None = None


def kinds(title: str) -> tuple[str, ...]:
    return tuple(k for k in disclosure_kinds.matched(title) if k in disclosure_kinds.CORPUS_KINDS)


def _found(title: str | None, *doc_types: str | None) -> tuple[str, ...]:
    found = kinds(title or "")
    for kind in (STATEMENT_KINDS.get(t or "") for t in doc_types):
        found += (kind,) if kind and kind not in found else ()
    return found


def in_briefing_index(db: Session, code: str | None = None) -> set[str]:
    B = BriefingDocument
    q = select(B.document_id).where(B.source.in_(("tdnet", "irbank")))
    return {doc_id[-DISCLOSURE_NO:] for doc_id in db.scalars(q if code is None else q.where(B.code == code))}


def notices(db: Session, *, code: str | None = None, since: date | None = None) -> list[Notice]:
    T = TdnetDisclosure
    q = (select(T.disclosure_no, T.code, T.title, T.disclosed_at, T.pdf_name, Statement.type_of_document,
                XbrlFiling.doc_type)
         .outerjoin(Statement, Statement.disclosure_no == T.disclosure_no)
         .outerjoin(XbrlFiling, XbrlFiling.disclosure_no == T.disclosure_no)
         .order_by(T.disclosed_at, T.disclosure_no))
    if code is not None:
        q = q.where(T.code == code)
    if since is not None:
        q = q.where(T.disclosed_at >= datetime.combine(since, datetime.min.time()))
    rows: dict[str, tuple] = {}
    types: dict[str, set[str | None]] = {}
    for no, code_, title, at, pdf_name, jq_type, doc_type in db.execute(q):
        rows[no] = (code_, title or "", at.replace(tzinfo=JST), pdf_name)
        types.setdefault(no, set()).update((jq_type, doc_type))
    briefings = in_briefing_index(db, code)
    return [Notice(no, code_, title, at, found, pdf_name) for no, (code_, title, at, pdf_name) in rows.items()
            if (found := _found(title, *sorted(t for t in types[no] if t)))
            and not (found == ("briefing",) and no in briefings)]


def pdf_text(data: bytes) -> str:
    from app.market.briefing_index import extract_pages

    pages, _ = extract_pages(data)
    return "\n\n".join(p.text for p in pages if p.text)


def _line_text(line) -> str:
    words = [w for w in line.words if w.text.strip()]
    return "".join((" " if i and w.x0 - words[i - 1].x1 > SPACE_GAP * w.size else "") + w.text
                   for i, w in enumerate(words)).strip()


def html_text(raw_html: str) -> str:
    pages = read_pages(raw_html)
    garbled = set(garbled_page_indexes(pages))
    return "\n\n".join("\n".join(t for t in map(_line_text, p.lines) if t)
                       for p in pages if p.index not in garbled).strip()


def _summary_zips(column):
    F, D = XbrlFiling, XbrlDocument
    return select(column).where(F.source == "tdnet", exists().where(D.filing_id == F.id, D.part == SUMMARY),
                                ~exists().where(D.filing_id == F.id, D.part != SUMMARY))


def _htmls(column):
    P = TdnetPdfDocument
    return select(column).where(P.status == "ok", P.html_gz.is_not(None))


def pdf_path(dest: Path, notice: Notice) -> Path:
    return dest / notice.code[:4] / f"{notice.no}.pdf"


def _saved(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    return data if data.startswith(b"%PDF") else None


def save(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.part")
    tmp.write_bytes(data)
    tmp.replace(path)


def _document(notice: Notice, body: str, extractor: str) -> Document:
    return Document(
        Source.TIMELY, notice.no, notice.code, "+".join(notice.found), notice.published_at.astimezone(JST), extractor,
        {SECTION: f"{notice.title}\n\n{body}".strip()},
    )


def _zip_document(db: Session, notice: Notice, dest: Path) -> Document | None:
    F = XbrlFiling
    filing = db.scalar(_summary_zips(F.id).where(F.disclosure_no == notice.no).order_by(F.id.desc()).limit(1))
    if filing is None:
        return None
    docs = db.scalars(select(XbrlDocument).where(XbrlDocument.filing_id == filing, XbrlDocument.part == SUMMARY)
                      .order_by(XbrlDocument.seq))
    return _document(notice, "\n".join(prose(load_html(d), whole_tables=True) for d in docs), ZIP_EXTRACTOR)


def _html_document(db: Session, notice: Notice, dest: Path) -> Document | None:
    P = TdnetPdfDocument
    blob = db.scalar(_htmls(P.html_gz).where(P.disclosure_no == notice.no))
    return None if blob is None else _document(notice, html_text(gzip.decompress(blob).decode("utf-8", "replace")),
                                               HTML_EXTRACTOR)


def _pdf_document(db: Session, notice: Notice, dest: Path) -> Document | None:
    data = _saved(pdf_path(dest, notice))
    return None if data is None else _document(notice, pdf_text(data), EXTRACTOR)


HELD = (_zip_document, _html_document, _pdf_document)


def held(db: Session, notices: Iterable[Notice], dest: Path) -> dict[str, str]:
    F, P = XbrlFiling.disclosure_no, TdnetPdfDocument.disclosure_no
    nos = [n.no for n in notices]
    found = {path.stem: "pdf" for path in dest.glob("*/*.pdf")}
    for chunk in batched(nos, IN_CHUNK):
        found |= dict.fromkeys(db.scalars(_htmls(P).where(P.in_(chunk))), "html")
        found |= dict.fromkeys(db.scalars(_summary_zips(F).where(F.in_(chunk))), "zip")
    return {no: found[no] for no in nos if no in found}


def ingested(engine: Engine) -> set[str]:
    done = {d for extractor in (EXTRACTOR, HTML_EXTRACTOR, ZIP_EXTRACTOR)
            for d in corpus.extracted(engine, Source.TIMELY, extractor)}
    if odd := sorted(d for d in done if len(d) != DISCLOSURE_NO or not d.isdigit()):
        raise RuntimeError(f"corpus.db の timely に 14 桁の開示番号でない doc_id が {len(odd)} 件ある（{odd[0]} など）。"
                           "KAB-842 の 14 桁の開示番号への移行が済んでいない")
    return done


@dataclass
class Counts:
    listed: int = 0
    added: int = 0
    done: int = 0
    failed: int = 0
    missing: int = 0

    def line(self) -> str:
        return f"listed={self.listed} added={self.added} done={self.done} failed={self.failed}"


def ingest(
    engine: Engine,
    db: Session,
    notices: Iterable[Notice],
    fetch: Callable[[Notice], bytes | None],
    dest: Path,
    *,
    sleep: float = 0.0,
    log: Callable[[str], None] = print,
) -> Counts:
    counts = Counts()
    done = ingested(engine)
    for notice in notices:
        counts.listed += 1
        if notice.no in done:
            counts.done += 1
            continue
        fetched = False
        try:
            doc = next((d for read in HELD if (d := read(db, notice, dest)) is not None), None)
            if doc is None:
                data = fetch(notice)
                if data is None:
                    counts.missing += 1
                    continue
                save(pdf_path(dest, notice), data)
                fetched = True
                doc = _document(notice, pdf_text(data), EXTRACTOR)
        except Stop:
            raise
        except Exception as exc:
            counts.failed += 1
            log(f"fail {notice.code} {notice.no} {notice.title}: {exc}")
            continue
        corpus.add(engine, doc)
        done.add(notice.no)
        counts.added += 1
        log(f"added {notice.code} {notice.published_at:%Y-%m-%d %H:%M} {notice.no} {doc.extractor} {notice.title}")
        if sleep and fetched:
            time.sleep(sleep)
    return counts
