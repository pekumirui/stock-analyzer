from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import corpus, transcripts
from ..corpus.timely import kinds
from ..db import get_session
from ..filing_category import Category
from ..models import (
    TRANSCRIPT_SOURCES, EdinetDocument, MonthlyPublication, Stock, TdnetDisclosure, TdnetPdfDocument, Transcript,
    TranscriptTag, XbrlDocument, XbrlFiling,
)
from ..point_in_time import JST, visible, visible_sql
from .monthly._common import ApiError, _parse_as_of, _parse_code
from .shape import Shape, one_of

router = APIRouter()

FILINGS_LIMIT = 300
FILINGS_MAX = 10000
PDF_SOURCE = "IR BANK（TDnet）"
TDNET_PDF_URL = "https://www.release.tdnet.info/inbs/{}.pdf"
TDNET_KEEPS = timedelta(days=30)
EDINET_URL = "https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?{},,"

FilingDocumentPart = one_of(XbrlDocument.part)

TANSHIN_TYPES = ("annual", "quarterly", "semiannual")
REVISION_TYPES = ("forecast_revision", "dividend_revision")
TANSHIN_WORDS = ("決算短信", "Financial")
BRIEFING_WORDS = ("説明資料", "説明会資料", "プレゼンテーション")
MONTHLY_WORDS = ("月次", "月度", "速報")
TIMELY_LABELS = {"order": "受注", "m_and_a": "M&A", "borrowing": "借入", "extraordinary": "特別損益", "asset_sale": "資産譲渡"}
EDINET_LABELS = {
    "120": "有報", "130": "有報", "140": "四半期報", "150": "四半期報",
    "160": "半期報", "170": "半期報", "180": "臨時報告", "190": "臨時報告",
}
EDINET_AMENDMENTS = ("130", "150", "170", "190")
TRANSCRIPT_LABELS = {"earnings_call": "決算説明会", "ir_seminar": "個人投資家向け説明会", transcripts.OTHER_KIND: "説明会"}
TRANSCRIPT_ATTRIBUTION = {"logmi": "ログミーファイナンス"}
MONTHLY_BASIS = {"tdnet": "TDnet", "ir_page": "IR ページ", "manual": "IR ページ", "first_seen": "IR ページ・日付は取り込んだ日"}
_TYPE_CODE_TITLE = re.compile(r"[0-9A-Za-z_]+")
TYPE_CODE_NAMES = {
    "FinancialStatements": "決算短信", "EarnForecastRevision": "業績予想の修正", "DividendForecastRevision": "配当予想の修正",
}


class StockFilingDocument(Shape):
    seq: int
    part: FilingDocumentPart | Literal["pdf"]
    url: str
    file_name: str | None
    pages: int | None


class StockFiling(Shape):
    key: str
    source: Literal["tdnet", "edinet", "monthly", "logmi"]
    disclosure_no: str | None
    doc_id: str | None
    submitted_at: str
    title: str | None
    category: Category
    label: str
    is_amendment: bool
    attribution: str | None
    documents: list[StockFilingDocument]
    link: str | None


class StockFilings(Shape):
    code: str
    name: str | None
    market: str | None
    sector33: str | None
    filings: list[StockFiling]


def tdnet_category(title: str, doc_type: str | None) -> tuple[Category, str]:
    if doc_type in TANSHIN_TYPES or any(w in title for w in TANSHIN_WORDS):
        return "earnings", "決算"
    found = kinds(title)
    if doc_type in REVISION_TYPES or any(k in REVISION_TYPES for k in found):
        return "revision", "修正"
    if any(w in title for w in BRIEFING_WORDS):
        return "briefing", "説明資料"
    if any(w in title for w in MONTHLY_WORDS):
        return "monthly", "月次"
    timely = next((k for k in found if k in TIMELY_LABELS), None)
    return ("timely", TIMELY_LABELS[timely]) if timely else ("other", "その他")


def _title(*titles: str | None) -> str | None:
    named = [t for t in titles if t]
    found = next((t for t in named if not _TYPE_CODE_TITLE.fullmatch(t)), None)
    if found or not named:
        return found
    code = named[0]
    name = next((n for word, n in TYPE_CODE_NAMES.items() if word in code), None)
    return f"{name}（{code}）" if name else code


def _minute(at: datetime) -> str:
    return at.strftime("%Y-%m-%d") if at.time() == datetime.min.time() else at.strftime("%Y-%m-%d %H:%M")


@dataclass
class _Tdnet:
    listed: TdnetDisclosure | None = None
    zip: XbrlFiling | None = None
    parts: list[dict] | None = None
    pdf: TdnetPdfDocument | None = None
    pdf_filing: XbrlFiling | None = None


def _tdnet_rows(db: Session, code5: str, cut: datetime | None, now: datetime) -> list[dict]:
    found: dict[str, _Tdnet] = {}
    q = select(TdnetDisclosure).where(TdnetDisclosure.code == code5)
    if cut is not None:
        q = q.where(visible_sql(TdnetDisclosure.disclosed_at, cut))
    for d in db.scalars(q):
        found.setdefault(d.disclosure_no, _Tdnet()).listed = d
    q = select(XbrlFiling).where(XbrlFiling.code == code5, XbrlFiling.source.in_(("tdnet", "tdnet_pdf")),
                                 XbrlFiling.disclosure_no.is_not(None))
    if cut is not None:
        q = q.where(visible_sql(XbrlFiling.submitted_at, cut))
    filings = db.scalars(q.order_by(XbrlFiling.submitted_at, XbrlFiling.id)).all()
    parts: dict[int, list[dict]] = {}
    zip_ids = [f.id for f in filings if f.source == "tdnet"]
    if zip_ids:
        rows = db.execute(
            select(XbrlDocument.filing_id, XbrlDocument.seq, XbrlDocument.part, XbrlDocument.file_name)
            .where(XbrlDocument.filing_id.in_(zip_ids)).order_by(XbrlDocument.filing_id, XbrlDocument.seq)
        )
        for fid, seq, part, name in rows:
            parts.setdefault(fid, []).append({
                "seq": seq, "part": part, "url": f"/api/stock/filings/{fid}/documents/{seq}", "file_name": name, "pages": None,
            })
    for f in filings:
        t = found.setdefault(f.disclosure_no, _Tdnet())
        if f.source == "tdnet_pdf":
            t.pdf_filing = f
        elif t.zip is None or not t.parts:
            t.zip, t.parts = f, parts.get(f.id)
    pdfs = db.execute(
        select(TdnetPdfDocument.disclosure_no, TdnetPdfDocument.disclosed_date, TdnetPdfDocument.disclosed_time,
               TdnetPdfDocument.title, TdnetPdfDocument.pages)
        .where(TdnetPdfDocument.code == code5, TdnetPdfDocument.status == "ok")
    ).all()
    for p in pdfs:
        if visible(cut, p.disclosed_date, p.disclosed_time):
            found.setdefault(p.disclosure_no, _Tdnet()).pdf = p
    out = []
    for no, t in found.items():
        if t.listed is None and t.zip is None and t.pdf is None:
            continue
        out.append(_tdnet_row(no, t, now))
    return out


def _tdnet_row(no: str, t: _Tdnet, now: datetime) -> dict:
    if t.listed is not None:
        at = _minute(t.listed.disclosed_at)
    elif t.zip is not None:
        at = _minute(t.zip.submitted_at)
    else:
        at = f"{t.pdf.disclosed_date.isoformat()} {(t.pdf.disclosed_time or '')[:5]}".strip()
    title = _title(t.listed and t.listed.title, t.zip and t.zip.title, t.pdf and t.pdf.title,
                   t.pdf_filing and t.pdf_filing.title)
    doc_type = (t.zip or t.pdf_filing).doc_type if (t.zip or t.pdf_filing) else None
    category, label = tdnet_category(title or "", doc_type)
    if t.parts:
        docs, attribution = t.parts, None
    elif t.pdf is not None:
        docs = [{"seq": 0, "part": "pdf", "url": f"/api/stock/pdf/{no}", "file_name": None, "pages": t.pdf.pages}]
        attribution = PDF_SOURCE
    else:
        docs, attribution = [], None
    pdf_name = t.listed.pdf_name if t.listed is not None else None
    fresh = t.listed is not None and t.listed.disclosed_at >= now - TDNET_KEEPS
    return {
        "key": f"t{no}",
        "source": "tdnet",
        "disclosure_no": no,
        "doc_id": t.zip.doc_id if t.zip is not None else None,
        "submitted_at": at,
        "title": title,
        "category": category,
        "label": label,
        "is_amendment": bool(t.zip is not None and t.zip.is_amendment) or "訂正" in (title or ""),
        "attribution": attribution,
        "documents": docs,
        "link": TDNET_PDF_URL.format(pdf_name) if not docs and pdf_name and fresh else None,
    }


def _edinet_rows(db: Session, code5: str, cut: datetime | None) -> list[dict]:
    T = EdinetDocument
    q = select(T.doc_id, T.doc_type_code, T.submit_datetime, T.doc_description, T.parent_doc_id,
               T.withdrawal_status, T.disclosure_status, T.doc_info_edit_status).where(
        T.code == code5, T.doc_type_code.in_(tuple(EDINET_LABELS)), T.submit_datetime.is_not(None))
    if cut is not None:
        q = q.where(visible_sql(T.submit_datetime, cut))
    gone: set[str] = set()
    first: dict[str, tuple] = {}
    for r in db.execute(q.order_by(T.submit_datetime, T.file_date, T.seq_number)):
        if r.withdrawal_status == "2" or r.disclosure_status == "2":
            gone.add(r.doc_id)
        elif r.disclosure_status == "0" and r.doc_info_edit_status != "1":
            first.setdefault(r.doc_id, r)
    return [
        {
            "key": f"e{doc_id}",
            "source": "edinet",
            "disclosure_no": None,
            "doc_id": doc_id,
            "submitted_at": _minute(r.submit_datetime),
            "title": r.doc_description,
            "category": "edinet",
            "label": EDINET_LABELS[r.doc_type_code],
            "is_amendment": r.doc_type_code in EDINET_AMENDMENTS or r.parent_doc_id is not None,
            "attribution": None,
            "documents": [],
            "link": EDINET_URL.format(doc_id),
        }
        for doc_id, r in first.items() if doc_id not in gone
    ]


def _monthly_rows(db: Session, code5: str, cut: datetime | None, tdnet_monthly_days: set[str]) -> list[dict]:
    M = MonthlyPublication
    q = select(M.year, M.month, M.published_on, M.published_time, M.basis).where(M.code == code5, M.published_on.is_not(None))
    out = []
    for y, m, day, clock, basis in db.execute(q):
        if not visible(cut, day, clock) or day.isoformat() in tdnet_monthly_days:
            continue
        out.append({
            "key": f"m{y}-{m:02d}",
            "source": "monthly",
            "disclosure_no": None,
            "doc_id": None,
            "submitted_at": f"{day.isoformat()} {(clock or '')[:5]}".strip() if clock != "00:00:00" else day.isoformat(),
            "title": f"{y}年{m}月の月次（{MONTHLY_BASIS[basis]}）",
            "category": "monthly",
            "label": "月次",
            "is_amendment": False,
            "attribution": None,
            "documents": [],
            "link": f"#monthly/{code5}",
        })
    return out


def _tags(db: Session, source: str, ids: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    q = select(TranscriptTag.source_id, TranscriptTag.tag).where(
        TranscriptTag.source == source, TranscriptTag.source_id.in_(ids)).order_by(TranscriptTag.tag)
    for sid, tag in db.execute(q):
        out.setdefault(sid, []).append(tag)
    return out


def _transcript_rows(db: Session, code5: str, cut: datetime | None) -> list[dict]:
    T = Transcript
    q = select(T).where(T.code == code5, T.status == transcripts.Status.OK.value)
    if cut is not None:
        q = q.where(visible_sql(T.published_at, cut))
    found = db.scalars(q).all()
    tags = {src: _tags(db, src, [t.source_id for t in found if t.source == src]) for src in {t.source for t in found}}
    return [
        {
            "key": transcripts.doc_id(t.source, t.source_id),
            "source": t.source,
            "disclosure_no": None,
            "doc_id": transcripts.doc_id(t.source, t.source_id),
            "submitted_at": _minute(t.published_at),
            "title": f"{t.title}（{t.subtitle}）" if t.subtitle else t.title,
            "category": "transcript",
            "label": TRANSCRIPT_LABELS[transcripts.kind(tags[t.source].get(t.source_id, []))],
            "is_amendment": False,
            "attribution": TRANSCRIPT_ATTRIBUTION[t.source],
            "documents": [],
            "link": t.url,
        }
        for t in found
    ]


def filing_rows(db: Session, code5: str, cut: datetime | None, now: datetime, limit: int | None = None) -> list[dict]:
    tdnet = _tdnet_rows(db, code5, cut, now)
    monthly_days = {r["submitted_at"][:10] for r in tdnet if r["category"] == "monthly"}
    rows = tdnet + _edinet_rows(db, code5, cut) + _monthly_rows(db, code5, cut, monthly_days)
    rows += _transcript_rows(db, code5, cut)
    rows.sort(key=lambda r: (r["submitted_at"], r["key"]), reverse=True)
    return rows[:limit or FILINGS_LIMIT]


@router.get("/stock/{code}/filings", response_model=StockFilings, response_model_exclude_unset=True)
def stock_filings(code: str, as_of: str | None = None, limit: int | None = Query(None, ge=1, le=FILINGS_MAX),
                  db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)
    stock = db.get(Stock, code5)
    if stock is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    now = datetime.now(JST).replace(tzinfo=None)
    return {
        "code": stock.code,
        "name": stock.name,
        "market": stock.market,
        "sector33": stock.sector33,
        "filings": filing_rows(db, code5, cut, now, limit),
    }


class TranscriptSection(Shape):
    name: str
    text: str


class StockTranscript(Shape):
    doc_id: str
    source: Literal["logmi"]
    code: str
    company_name: str | None
    title: str
    subtitle: str | None
    label: str
    published_at: str
    held_on: str | None
    url: str
    attribution: str
    tags: list[str]
    sections: list[TranscriptSection]


@router.get("/stock/transcripts/{doc_id}", response_model=StockTranscript, response_model_exclude_unset=True)
def stock_transcript(doc_id: str, as_of: str | None = None, db: Session = Depends(get_session)):
    cut = _parse_as_of(as_of)
    source, _, source_id = doc_id.partition("-")
    t = db.get(Transcript, (source, source_id)) if source in TRANSCRIPT_SOURCES else None
    if t is None or t.status != transcripts.Status.OK.value or (cut is not None and t.published_at > cut):
        raise ApiError(404, "NOT_FOUND", "書き起こしがありません。")
    try:
        engine = corpus.read_engine()
    except FileNotFoundError as exc:
        raise ApiError(404, "NOT_FOUND", "corpus.db が無いので本文を読めません。") from exc
    entries = corpus.document(doc_id, as_of=cut.replace(tzinfo=JST) if cut else None, engine=engine)
    tags = _tags(db, source, [source_id]).get(source_id, [])
    return {
        "doc_id": doc_id,
        "source": source,
        "code": t.code,
        "company_name": t.company_name,
        "title": t.title,
        "subtitle": t.subtitle,
        "label": TRANSCRIPT_LABELS[transcripts.kind(tags)],
        "published_at": t.published_at.strftime("%Y-%m-%d %H:%M:%S"),
        "held_on": t.held_on.isoformat() if t.held_on else None,
        "url": t.url,
        "attribution": TRANSCRIPT_ATTRIBUTION[source],
        "tags": tags,
        "sections": [{"name": e.section, "text": corpus.text_of(engine, e)} for e in entries],
    }
