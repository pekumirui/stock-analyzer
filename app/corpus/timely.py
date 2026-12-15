from __future__ import annotations

import gzip
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import corpus
from app.corpus import JST, Document, Source
from app.corpus.plain import prose
from app.corpus.tanshin_pdf import SPACE_GAP
from app.models import Statement, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling
from app.xbrl.documents import load_html
from app.xbrl.pdf import garbled_page_indexes, read_pages

EXTRACTOR = "timely-pdf-1"
HTML_EXTRACTOR = "timely-html-1"
ZIP_EXTRACTOR = "timely-zip-1"
SUMMARY = "summary"
SECTION = "body"
DISCLOSURE_NO = 14
MIGRATE = "tools/corpus/timely_doc_ids.py --apply"

KINDS: dict[str, tuple[str, ...]] = {
    "m_and_a": (
        "子会社化", "子会社の異動", "株式取得", "株式の取得", "事業の譲受", "事業譲受",
        "株式譲渡", "株式の譲渡", "事業譲渡", "事業の譲渡", "買収",
    ),
    "borrowing": ("借入",),
    "extraordinary": ("特別損失", "特別利益", "減損損失"),
    "asset_sale": ("固定資産の譲渡",),
    "order": ("受注",),
}
REVISIONS: dict[str, tuple[str, ...]] = {
    "forecast_revision": ("業績予想", "EarnForecastRevision"),
    "dividend_revision": ("配当予想", "分配金", "DividendForecastRevision"),
}
REVISED = ("修正", "Revision")
STATEMENT_KINDS = {
    "EarnForecastRevision": "forecast_revision",
    "REITEarnForecastRevision": "forecast_revision",
    "DividendForecastRevision": "dividend_revision",
    "REITDividendForecastRevision": "dividend_revision",
    "forecast_revision": "forecast_revision",
    "dividend_revision": "dividend_revision",
}
OWN_SHARES = "自己株式"
NOT_KINDS: dict[str, tuple[str, ...]] = {
    "m_and_a": ("株式報酬", "買収への対応", "買収防衛"),
    "order": ("受注速報", "受注状況", "受注損失"),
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
    text = unicodedata.normalize("NFKC", title).replace(OWN_SHARES, "")
    found = tuple(
        kind for kind, words in KINDS.items()
        if any(w in text for w in words) and not any(w in text for w in NOT_KINDS.get(kind, ()))
    )
    revised = any(w in text for w in REVISED)
    return found + tuple(kind for kind, words in REVISIONS.items() if revised and any(w in text for w in words))


def _found(title: str | None, *doc_types: str | None) -> tuple[str, ...]:
    found = kinds(title or "")
    for kind in (STATEMENT_KINDS.get(t or "") for t in doc_types):
        found += (kind,) if kind and kind not in found else ()
    return found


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
    return [Notice(no, code_, title, at, found, pdf_name) for no, (code_, title, at, pdf_name) in rows.items()
            if (found := _found(title, *sorted(t for t in types[no] if t)))]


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


def _zip_filing(no: str):
    F, D = XbrlFiling, XbrlDocument
    return (select(F.id).where(F.source == "tdnet", F.disclosure_no == no,
                               exists().where(D.filing_id == F.id, D.part == SUMMARY),
                               ~exists().where(D.filing_id == F.id, D.part != SUMMARY))
            .order_by(F.id.desc()).limit(1))


def _html(no: str, column=TdnetPdfDocument.html_gz):
    P = TdnetPdfDocument
    return select(column).where(P.disclosure_no == no, P.status == "ok", P.html_gz.is_not(None))


def pdf_path(dest: Path, notice: Notice) -> Path:
    return dest / notice.code[:4] / f"{notice.no}.pdf"


def _saved(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    return data if data.startswith(b"%PDF") else None


def _save(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def _document(notice: Notice, body: str, extractor: str) -> Document:
    return Document(
        Source.TIMELY, notice.no, notice.code, "+".join(notice.found), notice.published_at.astimezone(JST), extractor,
        {SECTION: f"{notice.title}\n\n{body}".strip()},
    )


def _zip_document(db: Session, notice: Notice, dest: Path) -> Document | None:
    filing = db.scalar(_zip_filing(notice.no))
    if filing is None:
        return None
    docs = db.scalars(select(XbrlDocument).where(XbrlDocument.filing_id == filing, XbrlDocument.part == SUMMARY)
                      .order_by(XbrlDocument.seq))
    return _document(notice, "\n".join(prose(load_html(d), whole_tables=True) for d in docs), ZIP_EXTRACTOR)


def _html_document(db: Session, notice: Notice, dest: Path) -> Document | None:
    blob = db.scalar(_html(notice.no))
    return None if blob is None else _document(notice, html_text(gzip.decompress(blob).decode("utf-8", "replace")),
                                               HTML_EXTRACTOR)


def _pdf_document(db: Session, notice: Notice, dest: Path) -> Document | None:
    data = _saved(pdf_path(dest, notice))
    return None if data is None else _document(notice, pdf_text(data), EXTRACTOR)


HELD = {"zip": _zip_document, "html": _html_document, "pdf": _pdf_document}


def held(db: Session, notice: Notice, dest: Path) -> str | None:
    if db.scalar(_zip_filing(notice.no)) is not None:
        return "zip"
    if db.scalar(_html(notice.no, TdnetPdfDocument.disclosure_no)) is not None:
        return "html"
    return "pdf" if pdf_path(dest, notice).is_file() else None


def ingested(engine: Engine) -> set[str]:
    done = {d for extractor in (EXTRACTOR, HTML_EXTRACTOR, ZIP_EXTRACTOR)
            for d in corpus.extracted(engine, Source.TIMELY, extractor)}
    if odd := sorted(d for d in done if len(d) != DISCLOSURE_NO or not d.isdigit()):
        raise RuntimeError(f"corpus.db の timely に 14 桁の開示番号でない doc_id が {len(odd)} 件ある（{odd[0]} など）。"
                           f"{MIGRATE} を先に流す")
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
            doc = next((d for read in HELD.values() if (d := read(db, notice, dest)) is not None), None)
            if doc is None:
                data = fetch(notice)
                if data is None:
                    counts.missing += 1
                    continue
                _save(pdf_path(dest, notice), data)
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
