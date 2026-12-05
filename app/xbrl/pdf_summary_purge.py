from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields

from sqlalchemy import and_, delete, func, not_, or_, select
from sqlalchemy.orm import Session

from app.models import (
    XbrlContext,
    XbrlElement,
    XbrlElementMapping,
    XbrlFact,
    XbrlFiling,
    XbrlFinancial,
    XbrlPdfMatch,
    XbrlSegment,
)
from app.xbrl.normalize import SOURCE_LAYER_SUMMARY

__all__ = ["FILING_CHUNK", "NAMESPACE", "Counts", "blockers", "purge"]

NAMESPACE = "pdf-sum"
PDF_SOURCE = "tdnet_pdf"
FILING_CHUNK = 200


@dataclass
class Counts:
    filings: int = 0
    financials: int = 0
    facts: int = 0
    contexts: int = 0
    elements: int = 0

    def add(self, other: Counts) -> None:
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))

    def as_dict(self) -> dict[str, int]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _elements():
    return select(XbrlElement.id).where(XbrlElement.namespace_key == NAMESPACE).scalar_subquery()


def _summary_facts():
    return select(XbrlFact.id).where(XbrlFact.element_id.in_(_elements())).scalar_subquery()


def _count(db: Session, stmt) -> int:
    return int(db.execute(stmt).scalar() or 0)


def blockers(db: Session) -> dict[str, int]:
    checks = {
        "facts_outside_pdf": select(func.count()).select_from(XbrlFact)
        .join(XbrlFiling, XbrlFiling.id == XbrlFact.filing_id)
        .where(XbrlFact.element_id.in_(_elements()), XbrlFiling.source != PDF_SOURCE),
        "financials_not_pdf_summary": select(func.count()).select_from(XbrlFinancial)
        .join(XbrlFiling, XbrlFiling.id == XbrlFinancial.filing_id)
        .where(XbrlFinancial.source_element_id.in_(_elements()),
               or_(XbrlFiling.source != PDF_SOURCE, XbrlFinancial.source_layer.is_(None),
                   XbrlFinancial.source_layer != SOURCE_LAYER_SUMMARY)),
        "segments": select(func.count()).select_from(XbrlSegment)
        .where(or_(XbrlSegment.source_element_id.in_(_elements()), XbrlSegment.source_fact_id.in_(_summary_facts()))),
        "pdf_matches": select(func.count()).select_from(XbrlPdfMatch).where(XbrlPdfMatch.fact_id.in_(_summary_facts())),
        "mappings": select(func.count()).select_from(XbrlElementMapping)
        .where(XbrlElementMapping.namespace_key == NAMESPACE),
    }
    found = {name: _count(db, stmt) for name, stmt in checks.items()}
    return {name: n for name, n in found.items() if n}


def _filing_ids(db: Session) -> list[int]:
    by_fact = select(XbrlFact.filing_id).where(XbrlFact.element_id.in_(_elements())).distinct()
    by_row = select(XbrlFinancial.filing_id).where(XbrlFinancial.source_element_id.in_(_elements())).distinct()
    return sorted({int(r[0]) for r in db.execute(by_fact)} | {int(r[0]) for r in db.execute(by_row)})


def _orphaned_contexts(ids: Sequence[int]):
    still_used = select(XbrlFact.id).where(
        XbrlFact.filing_id == XbrlContext.filing_id,
        XbrlFact.context_id == XbrlContext.id,
        not_(XbrlFact.element_id.in_(_elements())),
    ).exists()
    used_by_summary = select(XbrlFact.id).where(
        XbrlFact.filing_id == XbrlContext.filing_id,
        XbrlFact.context_id == XbrlContext.id,
        XbrlFact.element_id.in_(_elements()),
    ).exists()
    return and_(XbrlContext.filing_id.in_(ids), used_by_summary, not_(still_used))


def _chunk(db: Session, ids: Sequence[int], *, write: bool) -> Counts:
    financials = and_(XbrlFinancial.filing_id.in_(ids), XbrlFinancial.source_element_id.in_(_elements()))
    facts = and_(XbrlFact.filing_id.in_(ids), XbrlFact.element_id.in_(_elements()))
    contexts = _orphaned_contexts(ids)
    if not write:
        return Counts(
            filings=len(ids),
            financials=_count(db, select(func.count()).select_from(XbrlFinancial).where(financials)),
            facts=_count(db, select(func.count()).select_from(XbrlFact).where(facts)),
            contexts=_count(db, select(func.count()).select_from(XbrlContext).where(contexts)),
        )
    context_ids = [int(r[0]) for r in db.execute(select(XbrlContext.id).where(contexts))]
    out = Counts(filings=len(ids))
    out.financials = db.execute(delete(XbrlFinancial).where(financials)).rowcount or 0
    out.facts = db.execute(delete(XbrlFact).where(facts)).rowcount or 0
    if context_ids:
        unused = not_(select(XbrlFact.id).where(XbrlFact.filing_id == XbrlContext.filing_id,
                                                XbrlFact.context_id == XbrlContext.id).exists())
        out.contexts = db.execute(delete(XbrlContext).where(XbrlContext.id.in_(context_ids), unused)).rowcount or 0
    return out


def _unused_elements():
    return and_(
        XbrlElement.namespace_key == NAMESPACE,
        not_(select(XbrlFact.id).where(XbrlFact.element_id == XbrlElement.id).exists()),
        not_(select(XbrlFinancial.id).where(XbrlFinancial.source_element_id == XbrlElement.id).exists()),
        not_(select(XbrlSegment.id).where(XbrlSegment.source_element_id == XbrlElement.id).exists()),
    )


def purge(db: Session, *, write: bool = True, progress: Callable[[Counts], None] | None = None) -> Counts:
    ids = _filing_ids(db)
    total = Counts()
    for start in range(0, len(ids), FILING_CHUNK):
        total.add(_chunk(db, ids[start:start + FILING_CHUNK], write=write))
        if write:
            db.commit()
        if progress is not None:
            progress(total)
    if write:
        total.elements = db.execute(delete(XbrlElement).where(_unused_elements())).rowcount or 0
        db.commit()
    else:
        total.elements = _count(db, select(func.count()).select_from(XbrlElement)
                                .where(XbrlElement.namespace_key == NAMESPACE))
    return total
