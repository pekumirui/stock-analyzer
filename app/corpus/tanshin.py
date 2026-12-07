from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.corpus import JST, Document, Source
from app.corpus.plain import prose
from app.corpus.tanshin_sections import split
from app.models import XbrlDocument, XbrlFiling
from app.xbrl.documents import load_html

EXTRACTOR = "tanshin-qualitative-2"
PART = "qualitative"
WHOLE = "qualitative"


def pending(db: Session, done: set[str], *, since: date | None, limit: int) -> list[XbrlFiling]:
    q = (
        select(XbrlFiling)
        .where(XbrlFiling.source == Source.TDNET.value,
               XbrlFiling.id.in_(select(XbrlDocument.filing_id).where(XbrlDocument.part == PART)))
        .order_by(XbrlFiling.submitted_at.desc(), XbrlFiling.id.desc())
    )
    if since is not None:
        q = q.where(XbrlFiling.submitted_at >= datetime.combine(since, datetime.min.time()))
    out = [f for f in db.scalars(q) if f.doc_id not in done]
    return out[:limit] if limit else out


def document(db: Session, filing: XbrlFiling) -> Document:
    parts = db.scalars(select(XbrlDocument).where(XbrlDocument.filing_id == filing.id, XbrlDocument.part == PART)
                       .order_by(XbrlDocument.seq))
    body = "\n".join(prose(load_html(d)) for d in parts)
    return Document(
        Source.TDNET, filing.doc_id, filing.code, filing.doc_type,
        filing.submitted_at.replace(tzinfo=JST), EXTRACTOR, split(body),
        period_type=filing.period_type, period_end=filing.fiscal_year_end,
        is_amendment=bool(filing.is_amendment),
    )
