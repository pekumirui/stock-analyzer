from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time

from sqlalchemy.orm import Session

from app.models import XbrlFiling, XbrlFinancial, XbrlStdItem
from app.point_in_time import visible

_TANSHIN = ("tdnet", "tdnet_pdf")


def _consolidated(stmt) -> bool:
    return "NonConsolidated" not in (stmt.type_of_document or "")


def _start(stmt):
    return stmt.period_start or stmt.fiscal_year_start


def gross_profit_query(db: Session, codes):
    return (db.query(XbrlFinancial.code, XbrlFinancial.is_consolidated, XbrlFinancial.period_start,
                     XbrlFinancial.period_end, XbrlFinancial.value,
                     XbrlFiling.source, XbrlFiling.doc_id, XbrlFiling.submitted_at)
            .join(XbrlFiling, XbrlFiling.id == XbrlFinancial.filing_id)
            .join(XbrlStdItem, XbrlStdItem.id == XbrlFinancial.std_item_id)
            .filter(XbrlFinancial.code.in_(codes),
                    XbrlStdItem.code == "gross_profit",
                    XbrlFinancial.value_kind == "actual",
                    XbrlFiling.parse_status == "parsed"))


def gross_profit_map(db: Session, stmts, as_of: datetime | None = None) -> dict[str, float]:
    targets = [s for s in stmts
               if s.disclosure_no and s.period_end and "FinancialStatements" in (s.type_of_document or "")]
    if not targets:
        return {}
    codes = sorted({s.code for s in targets})
    rows = (gross_profit_query(db, codes)
            .filter(XbrlFinancial.period_end >= min(s.period_end for s in targets),
                    XbrlFinancial.period_end <= max(s.period_end for s in targets))
            .all())
    by_key: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if not visible(as_of, r.submitted_at):
            continue
        by_key[(r.code, bool(r.is_consolidated), r.period_start, r.period_end)].append(r)

    out: dict[str, float] = {}
    for s in targets:
        cands = by_key.get((s.code, _consolidated(s), _start(s), s.period_end))
        if not cands:
            continue
        pick = _pick(cands, s)
        if pick is not None:
            out[s.disclosure_no] = float(pick.value)
    return out


def _pick(cands: list, stmt):
    no = stmt.disclosure_no
    own = [c for c in cands if c.source in _TANSHIN and (c.doc_id or "")[-14:] == no]
    if own:
        return min(own, key=lambda c: _TANSHIN.index(c.source))
    upto = datetime.combine(stmt.disclosed_date, time.max) if stmt.disclosed_date else None
    other = [c for c in cands if c.source in _TANSHIN and (upto is None or c.submitted_at <= upto)]
    if other:
        return max(other, key=lambda c: c.submitted_at)
    edinet = [c for c in cands if c.source == "edinet"]
    if edinet:
        return min(edinet, key=lambda c: c.submitted_at)
    return None


def attach_gross_profit(db: Session, stmts, as_of: datetime | None = None) -> None:
    gp = gross_profit_map(db, stmts, as_of)
    for s in stmts:
        s.gross_profit = gp.get(s.disclosure_no)
