from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import case, select, union
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.corpus import JST, DocumentMeta, ExtractionRow, SectionRow, Source, upsert_documents
from app.corpus.edinet import AMENDMENT_CODES, DOC_TYPES, PERIOD_TYPE_MAP
from app.models import EdinetDocument, XbrlFiling

CHUNK = 500
TDNET_SOURCES = ("tdnet", "tdnet_pdf")


def _chunks(items: list[str], size: int = CHUNK) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _corpus_doc_ids(engine: Engine) -> dict[Source, list[str]]:
    q = union(
        select(ExtractionRow.source, ExtractionRow.doc_id),
        select(SectionRow.source, SectionRow.doc_id),
    )
    out: dict[Source, list[str]] = {Source.EDINET: [], Source.TDNET: []}
    with engine.connect() as conn:
        for src, doc_id in conn.execute(q):
            out.setdefault(Source(src), []).append(doc_id)
    for ids in out.values():
        ids.sort()
    return out


def _edinet_metas(db: Session, doc_ids: list[str]) -> list[DocumentMeta]:
    T = EdinetDocument
    valid = case(
        ((T.withdrawal_status != "2") & (T.disclosure_status == "0") & (T.doc_info_edit_status != "1"), 0),
        else_=1,
    )
    found: dict[str, EdinetDocument] = {}
    for batch in _chunks(doc_ids):
        q = (
            select(T)
            .where(T.doc_id.in_(batch), T.doc_type_code.in_(DOC_TYPES), T.code.is_not(None), T.submit_datetime.is_not(None))
            .order_by(valid, T.file_date.desc(), T.seq_number)
        )
        for doc in db.scalars(q):
            if doc.doc_id not in found:
                found[doc.doc_id] = doc
    return [
        DocumentMeta(
            Source.EDINET, doc.doc_id, doc.code, PERIOD_TYPE_MAP.get(doc.doc_type_code, "FY"), doc.period_end,
            doc.doc_type_code in AMENDMENT_CODES or doc.parent_doc_id is not None,
            doc.submit_datetime.replace(tzinfo=JST),
        )
        for doc_id in doc_ids
        if (doc := found.get(doc_id)) is not None
    ]


def _tdnet_metas(db: Session, doc_ids: list[str]) -> list[DocumentMeta]:
    F = XbrlFiling
    priority = case((F.source == Source.TDNET.value, 0), else_=1)
    found: dict[str, XbrlFiling] = {}
    for batch in _chunks(doc_ids):
        q = (
            select(F)
            .where(F.doc_id.in_(batch), F.source.in_(TDNET_SOURCES))
            .order_by(priority, F.id.desc())
        )
        for filing in db.scalars(q):
            if filing.doc_id not in found:
                found[filing.doc_id] = filing
    return [
        DocumentMeta(
            Source.TDNET, filing.doc_id, filing.code, filing.period_type, filing.fiscal_year_end,
            bool(filing.is_amendment), filing.submitted_at.replace(tzinfo=JST),
        )
        for doc_id in doc_ids
        if (filing := found.get(doc_id)) is not None
    ]


def backfill(db: Session, engine: Engine) -> dict[str, int]:
    ids = _corpus_doc_ids(engine)
    edinet = _edinet_metas(db, ids[Source.EDINET])
    tdnet = _tdnet_metas(db, ids[Source.TDNET])
    upsert_documents(engine, [*edinet, *tdnet])
    return {
        "edinet": len(edinet),
        "tdnet": len(tdnet),
        "missing_edinet": len(ids[Source.EDINET]) - len(edinet),
        "missing_tdnet": len(ids[Source.TDNET]) - len(tdnet),
    }
