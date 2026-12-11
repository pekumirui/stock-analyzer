from __future__ import annotations

import gzip
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import corpus
from app.corpus import JST, Document, Source
from app.corpus.tanshin_pdf import SPACE_GAP
from app.models import Statement, TdnetPdfDocument
from app.xbrl.pdf import garbled_page_indexes, read_pages

EXTRACTOR = "timely-pdf-1"
HTML_EXTRACTOR = "timely-html-1"
SECTION = "body"
DISCLOSURE_NO = 14

KINDS: dict[str, tuple[str, ...]] = {
    "m_and_a": (
        "子会社化", "子会社の異動", "株式取得", "株式の取得", "事業の譲受", "事業譲受",
        "株式譲渡", "株式の譲渡", "事業譲渡", "事業の譲渡", "買収",
    ),
    "borrowing": ("借入",),
    "extraordinary": ("特別損失", "特別利益", "減損損失"),
    "asset_sale": ("固定資産の譲渡",),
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
}
OWN_SHARES = "自己株式"
NOT_M_AND_A = ("株式報酬", "買収への対応", "買収防衛")


class Stop(Exception):
    pass


@dataclass(frozen=True)
class Notice:
    pdf_id: str
    code: str
    title: str
    published_at: datetime
    url: str


def kinds(title: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", title).replace(OWN_SHARES, "")
    found = tuple(
        kind for kind, words in KINDS.items()
        if any(w in text for w in words) and not (kind == "m_and_a" and any(w in text for w in NOT_M_AND_A))
    )
    revised = any(w in text for w in REVISED)
    return found + tuple(kind for kind, words in REVISIONS.items() if revised and any(w in text for w in words))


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


def _document(notice: Notice, body: str, extractor: str, found: tuple[str, ...]) -> Document:
    return Document(
        Source.TIMELY, notice.pdf_id, notice.code, "+".join(found),
        notice.published_at.astimezone(JST), extractor,
        {SECTION: f"{notice.title}\n\n{body}".strip()},
    )


def document(notice: Notice, data: bytes) -> Document:
    return _document(notice, pdf_text(data), EXTRACTOR, kinds(notice.title))


def html_notices(db: Session, done: set[str]) -> Iterator[tuple[Notice, tuple[str, ...]]]:
    q = (select(TdnetPdfDocument.disclosure_no, TdnetPdfDocument.code, TdnetPdfDocument.title,
                TdnetPdfDocument.disclosed_date, TdnetPdfDocument.disclosed_time, Statement.type_of_document)
         .outerjoin(Statement, Statement.disclosure_no == TdnetPdfDocument.disclosure_no)
         .where(TdnetPdfDocument.status == "ok", TdnetPdfDocument.html_gz.is_not(None),
                TdnetPdfDocument.disclosed_date.is_not(None))
         .order_by(TdnetPdfDocument.disclosed_date, TdnetPdfDocument.disclosure_no))
    for no, code, title, day, clock, doc_type in db.execute(q).all():
        found = kinds(title or "")
        extra = STATEMENT_KINDS.get(doc_type or "")
        found += (extra,) if extra and extra not in found else ()
        if no in done or not found:
            continue
        at = datetime.fromisoformat(f"{day.isoformat()}T{clock or '00:00:00'}").replace(tzinfo=JST)
        yield Notice(no, code, title or "", at, f"tdnet_pdf:{no}"), found


def html_document(db: Session, notice: Notice, found: tuple[str, ...]) -> Document:
    blob = db.scalar(select(TdnetPdfDocument.html_gz).where(TdnetPdfDocument.disclosure_no == notice.pdf_id))
    return _document(notice, html_text(gzip.decompress(blob).decode("utf-8", "replace")), HTML_EXTRACTOR, found)


def ingested(engine: Engine) -> set[str]:
    return {disclosure_no(d) for extractor in (EXTRACTOR, HTML_EXTRACTOR)
            for d in corpus.extracted(engine, Source.TIMELY, extractor)}


@dataclass
class Counts:
    listed: int = 0
    added: int = 0
    done: int = 0
    failed: int = 0

    def line(self) -> str:
        return f"listed={self.listed} added={self.added} done={self.done} failed={self.failed}"


def disclosure_no(pdf_id: str) -> str:
    return pdf_id[-DISCLOSURE_NO:]


def pdf_path(dest: Path, notice: Notice) -> Path:
    return dest / notice.code[:4] / f"{disclosure_no(notice.pdf_id)}.pdf"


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


def ingest(
    engine: Engine,
    notices: Iterable[Notice],
    fetch: Callable[[str], bytes],
    dest: Path,
    *,
    sleep: float = 0.0,
    log: Callable[[str], None] = print,
) -> Counts:
    counts = Counts()
    done = ingested(engine)
    for notice in notices:
        counts.listed += 1
        if disclosure_no(notice.pdf_id) in done:
            counts.done += 1
            continue
        path = pdf_path(dest, notice)
        try:
            data = _saved(path)
            fetched = data is None
            if fetched:
                data = fetch(notice.url)
                _save(path, data)
            doc = document(notice, data)
        except Stop:
            raise
        except Exception as exc:
            counts.failed += 1
            log(f"fail {notice.code} {notice.pdf_id} {notice.title}: {exc}")
            continue
        corpus.add(engine, doc)
        done.add(disclosure_no(notice.pdf_id))
        counts.added += 1
        log(f"added {notice.code} {notice.published_at:%Y-%m-%d %H:%M} {notice.pdf_id} {notice.title}")
        if sleep and fetched:
            time.sleep(sleep)
    return counts
