from __future__ import annotations

import re
from typing import Any

from sqlalchemy import Date, func
from sqlalchemy.orm import Session

from app.models import Stock, XbrlFiling, XbrlMajorCustomer, XbrlMajorCustomerStatus
from app.xbrl.major_customers import PARSED
from app.xbrl.regions import REGION_SOURCE_LABEL
from app.xbrl.segments import _pct

_SPACE = re.compile(r"\s+")


def _latest_statuses(db: Session, code5: str) -> list[Any]:
    period_end = func.coalesce(XbrlMajorCustomerStatus.period_end, XbrlFiling.fiscal_year_end, type_=Date)
    rows = (
        db.query(
            XbrlMajorCustomerStatus.filing_id, XbrlMajorCustomerStatus.status, XbrlMajorCustomerStatus.reason,
            XbrlMajorCustomerStatus.period_start, period_end.label("period_end"), XbrlMajorCustomerStatus.is_consolidated,
            XbrlMajorCustomerStatus.sales_yen, XbrlMajorCustomerStatus.unit_guessed, XbrlFiling.doc_id,
            XbrlFiling.submitted_at, XbrlFiling.accounting_standard, XbrlFiling.period_type,
        )
        .join(XbrlFiling, XbrlFiling.id == XbrlMajorCustomerStatus.filing_id)
        .filter(XbrlMajorCustomerStatus.code == code5)
        .order_by(XbrlFiling.submitted_at, XbrlFiling.id)
        .all()
    )
    latest = {r.period_end: r for r in rows if r.period_end is not None}
    return [latest[end] for end in sorted(latest)]


def _period_dict(r: Any) -> dict[str, Any]:
    end = r.period_end
    return {
        "period_start": r.period_start.isoformat() if r.period_start else None, "period_end": end.isoformat(),
        "label": f"{end.year % 100:02d}.{end.month:02d}", "period_type": r.period_type or "FY", "status": r.status,
        "reason": r.reason, "sales": r.sales_yen if r.status == PARSED else None,
        "unit_guessed": bool(r.unit_guessed), "source_label": REGION_SOURCE_LABEL, "doc_id": r.doc_id,
        "submitted_at": f"{r.submitted_at:%Y-%m-%d %H:%M}" if r.submitted_at else None,
        "accounting_standard": r.accounting_standard,
    }


def customer_table(db: Session, code5: str, periods: int) -> dict[str, Any]:
    stock = db.get(Stock, code5)
    out: dict[str, Any] = {"code": code5, "name": stock.name if stock else None, "consolidated": True,
                           "periods": [], "customers": []}
    cols = _latest_statuses(db, code5)[-periods:]
    if not cols:
        return out
    col_of = {c.filing_id: i for i, c in enumerate(cols) if c.status == PARSED}
    values: dict[str, dict[int, int]] = {}
    names: dict[str, dict[int, str]] = {}
    segments: dict[str, dict[int, list[str]]] = {}
    for r in (db.query(XbrlMajorCustomer)
              .filter(XbrlMajorCustomer.filing_id.in_(list(col_of)))
              .order_by(XbrlMajorCustomer.filing_id, XbrlMajorCustomer.seq)):
        i, key = col_of[r.filing_id], _SPACE.sub("", r.name)
        got = values.setdefault(key, {})
        got[i] = got.get(i, 0) + r.value
        names.setdefault(key, {}).setdefault(i, r.name)
        seen = segments.setdefault(key, {}).setdefault(i, [])
        if r.segment and r.segment not in seen:
            seen.append(r.segment)
    ranked = []
    for key, got in values.items():
        last = max(got)
        ranked.append(((-last, -got[last], key), {
            "key": key, "name": names[key][last], "segment": "、".join(segments[key][last]) or None,
            "values": [got.get(i) for i in range(len(cols))],
            "share": [_pct(got.get(i), cols[i].sales_yen) for i in range(len(cols))],
        }))
    out["consolidated"] = cols[-1].is_consolidated is not False
    out["periods"] = [_period_dict(c) for c in cols]
    out["customers"] = [row for _, row in sorted(ranked, key=lambda x: x[0])]
    return out
