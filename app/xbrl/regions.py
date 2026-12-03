from __future__ import annotations

from typing import Any

from sqlalchemy import Date, func
from sqlalchemy.orm import Session

from app.models import Stock, XbrlFiling, XbrlGeoRegion, XbrlGeoStatus
from app.xbrl.geo_regions import PARSED, REVENUE
from app.xbrl.segments import _growth, _pct

REGION_SOURCE_LABEL = "有報"


def _latest_statuses(db: Session, code5: str) -> list[Any]:
    period_end = func.coalesce(XbrlGeoStatus.period_end, XbrlFiling.fiscal_year_end, type_=Date)
    rows = (
        db.query(
            XbrlGeoStatus.filing_id, XbrlGeoStatus.status, XbrlGeoStatus.period_start, period_end.label("period_end"),
            XbrlGeoStatus.is_consolidated, XbrlGeoStatus.total_yen, XbrlFiling.doc_id, XbrlFiling.submitted_at,
            XbrlFiling.accounting_standard, XbrlFiling.period_type,
        )
        .join(XbrlFiling, XbrlFiling.id == XbrlGeoStatus.filing_id)
        .filter(XbrlGeoStatus.code == code5, XbrlGeoStatus.metric == REVENUE)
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
        "source_label": REGION_SOURCE_LABEL, "doc_id": r.doc_id,
        "submitted_at": f"{r.submitted_at:%Y-%m-%d %H:%M}" if r.submitted_at else None,
        "accounting_standard": r.accounting_standard,
    }


def _at(got: dict[int, XbrlGeoRegion], i: int) -> int | None:
    return got[i].value if i in got else None


def region_table(db: Session, code5: str, periods: int) -> dict[str, Any]:
    stock = db.get(Stock, code5)
    out: dict[str, Any] = {
        "code": code5, "name": stock.name if stock else None, "consolidated": True, "periods": [], "regions": [],
        "overseas": {"values": [], "share": []}, "total": {"values": []},
    }
    cols = _latest_statuses(db, code5)
    if not cols:
        return out
    col_of = {c.filing_id: i for i, c in enumerate(cols) if c.status == PARSED}
    total = [c.total_yen if c.status == PARSED else None for c in cols]
    overseas: list[int | None] = [0 if t is not None else None for t in total]
    cells: dict[str, dict[int, XbrlGeoRegion]] = {}
    for r in (db.query(XbrlGeoRegion)
              .filter(XbrlGeoRegion.filing_id.in_(list(col_of)), XbrlGeoRegion.metric == REVENUE)
              .order_by(XbrlGeoRegion.filing_id, XbrlGeoRegion.seq)):
        i = col_of[r.filing_id]
        if r.in_sum and r.is_domestic is False and overseas[i] is not None:
            overseas[i] += r.value
        if not r.is_total:
            cells.setdefault(r.region_label, {}).setdefault(i, r)

    keep = range(max(0, len(cols) - periods), len(cols))
    ranked = []
    for label, got in cells.items():
        shown = [i for i in keep if i in got]
        if not shown:
            continue
        last = got[shown[-1]]
        ranked.append(((-shown[-1], last.seq), {
            "key": label, "label": label, "is_domestic": last.is_domestic,
            "kind": "region" if last.in_sum else "subtotal",
            "values": [_at(got, i) for i in keep],
            "share": [_pct(_at(got, i), total[i]) for i in keep],
            "yoy": [_growth(_at(got, i), _at(got, i - 1)) for i in keep],
        }))
    out["consolidated"] = cols[-1].is_consolidated is not False
    out["periods"] = [_period_dict(cols[i]) for i in keep]
    out["regions"] = [row for _, row in sorted(ranked, key=lambda x: x[0])]
    out["overseas"] = {"values": [overseas[i] for i in keep], "share": [_pct(overseas[i], total[i]) for i in keep]}
    out["total"] = {"values": [total[i] for i in keep]}
    return out
