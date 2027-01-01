from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import lru_cache
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.point_in_time import visible
from app.config import XBRL_PDF_SEGMENT_LABEL_FIXES_PATH, XBRL_SEGMENT_LABEL_FIXES_PATH
from app.models import (
    Stock,
    XbrlContext,
    XbrlElement,
    XbrlElementMapping,
    XbrlFact,
    XbrlFiling,
    XbrlSegment,
    XbrlStdItem,
)

SEGMENT_STATEMENT = "SEG"
PDF_SOURCE = "tdnet_pdf"
SEGMENT_AXES = {"OperatingSegmentsAxis"}
CONSOL_AXIS = "ConsolidatedOrNonConsolidatedAxis"
RECONCILING_WORDS = ("Elimination", "Reconcil", "Adjustment")
STANDARD_MEMBER_KIND = {
    "ReportableSegmentsMember": "subtotal",
    "OperatingSegmentsNotIncludedInReportableSegmentsAndOtherRevenueGeneratingBusinessActivitiesMember": "other",
    "OtherReportableSegmentsMember": "other",
    "OtherOperatingSegmentsAxisMember": "other",
    "TotalOfReportableSegmentsAndOthersMember": "total",
    "ReconcilingItemsMember": "reconciling",
    "UnallocatedAmountsAndEliminationMember": "reconciling",
    "CorporateSharedMember": "reconciling",
}


def _local(qname: str) -> str:
    return qname.split(":", 1)[-1]


def segment_axis_of(dimensions: dict[str, str]) -> str | None:
    axes = [a for a in dimensions if _local(a) != CONSOL_AXIS]
    if len(axes) != 1 or _local(axes[0]) not in SEGMENT_AXES:
        return None
    return axes[0]


def is_segment_context(ctx) -> bool:
    dims = getattr(ctx, "dimensions", None)
    if dims is None:
        dims = _dims(ctx.dimensions_json)
    return segment_axis_of(dims) is not None


def member_kind(member: str) -> str:
    local = _local(member)
    kind = STANDARD_MEMBER_KIND.get(local)
    if kind:
        return kind
    if any(w in local for w in RECONCILING_WORDS):
        return "reconciling"
    return "segment" if "ReportableSegment" in local else "unknown"


def _dims(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def normalize_segments(db: Session, filing: XbrlFiling, now: datetime | None = None) -> int:
    from app.xbrl.normalize import mapping_applies, skip_jppfs_on_ifrs_filing

    generated = now or datetime.now(timezone.utc).replace(tzinfo=None)
    std_items = {
        s.id: s for s in db.query(XbrlStdItem).filter_by(statement=SEGMENT_STATEMENT).all()
    }
    db.query(XbrlSegment).filter_by(filing_id=filing.id).delete(synchronize_session="fetch")
    db.flush()
    if not std_items:
        return 0
    if filing.source == PDF_SOURCE:
        from app.xbrl.pdf.segments import store_pdf_segments

        stored = store_pdf_segments(db, filing, generated)
        return len(stored.values) + len(stored.prior)
    by_elem: dict[tuple[str, str], list[XbrlElementMapping]] = {}
    for m in db.query(XbrlElementMapping).filter(
        XbrlElementMapping.std_item_id.in_(list(std_items))
    ):
        by_elem.setdefault((m.namespace_key, m.local_name), []).append(m)

    contexts = {}
    for c in db.query(XbrlContext).filter_by(filing_id=filing.id, has_dimensions=True):
        if c.relative_period != "current" and not (c.relative_period == "prior1" and c.start_date):
            continue
        dims = _dims(c.dimensions_json)
        axis = segment_axis_of(dims)
        if axis is not None:
            contexts[c.id] = (c, axis, dims[axis])
    if not contexts:
        return 0
    facts = (
        db.query(XbrlFact)
        .filter(XbrlFact.filing_id == filing.id, XbrlFact.context_id.in_(list(contexts)))
        .all()
    )
    element_ids = {f.element_id for f in facts}
    elements = {
        e.id: e for e in db.query(XbrlElement).filter(XbrlElement.id.in_(list(element_ids)))
    } if element_ids else {}

    chosen: dict[tuple, tuple] = {}
    for fact in facts:
        if fact.is_nil or fact.value_num is None:
            continue
        ctx, axis, member = contexts[fact.context_id]
        el = elements.get(fact.element_id)
        if el is None or skip_jppfs_on_ifrs_filing(filing, el):
            continue
        cands = [m for m in by_elem.get((el.namespace_key, el.local_name), [])
                 if mapping_applies(m, filing, el, ctx)]
        if not cands:
            continue
        mapping = min(cands, key=lambda m: m.priority)
        std = std_items[mapping.std_item_id]
        key = (std.id, axis, member, bool(ctx.is_consolidated), ctx.end_date)
        days = (ctx.end_date - ctx.start_date).days if ctx.start_date else 0
        rank = (mapping.priority, -days)
        prev = chosen.get(key)
        if prev is None or rank < prev[0]:
            chosen[key] = (rank, fact, el, ctx, std, member, axis)

    current = {(c.start_date, c.end_date) for _, _, _, c, _, _, _ in chosen.values()
               if c.relative_period == "current" and c.start_date}
    n = 0
    for _rank, fact, el, ctx, std, member, axis in chosen.values():
        is_prior = ctx.relative_period != "current"
        if is_prior and not any(_year_apart((ctx.start_date, ctx.end_date), p) for p in current):
            continue
        value = Decimal(str(fact.value_num))
        if std.sign == "invert":
            value = -value
        labels = _dims(ctx.member_labels_json)
        db.add(XbrlSegment(
            code=filing.code,
            filing_id=filing.id,
            std_item_id=std.id,
            axis=axis,
            member=member,
            member_label_ja=(labels.get(member) or None),
            member_kind=member_kind(member),
            is_consolidated=bool(ctx.is_consolidated),
            period_type=filing.period_type or "FY",
            period_start=ctx.start_date,
            period_end=ctx.end_date,
            value=value,
            unit=(fact.unit or "JPY")[:32],
            source_fact_id=fact.id,
            source_element_id=el.id,
            is_prior=is_prior,
            generated_at=generated,
        ))
        n += 1
    return n


SEGMENT_VIEWS = ("annual", "quarterly")
SEGMENT_ITEMS = ("seg_net_sales", "seg_external_sales", "seg_profit", "seg_assets")
SEGMENT_YOY_ITEMS = ("seg_net_sales", "seg_external_sales", "seg_profit")
SEGMENT_MATCH_DAYS = 20
RESTATED_MIN = 1_000_000
SEGMENT_DOC_KIND = {("edinet", "annual"): "有報", ("edinet", "semiannual"): "半期報", ("edinet", "quarterly"): "四半期報"}
STANDARD_MEMBER_LABEL = {
    "ReportableSegmentsMember": "報告セグメント",
    "OperatingSegmentsNotIncludedInReportableSegmentsAndOtherRevenueGeneratingBusinessActivitiesMember": "その他",
    "TotalOfReportableSegmentsAndOthersMember": "合計",
    "ReconcilingItemsMember": "調整額",
    "UnallocatedAmountsAndEliminationMember": "消去又は全社",
    "CorporateSharedMember": "全社",
    "OtherReportableSegmentsMember": "その他",
    "EntityTotalMember": "連結合計又は会社合計",
}
BOTTOM_KINDS = frozenset({"subtotal", "other", "total", "reconciling"})
BOTTOM_LABEL_RE = re.compile(r"調整|全社|消去|合計|小計|^計$|^報告セグメント$|その他")
MEMBER_SUFFIX_RE = re.compile(r"(、報告セグメント)?\s*\[メンバー\]$|、報告セグメント$")
ITEM_SUFFIX_RE = re.compile(r"又は.*$|（[^）]*△[^）]*）$")
OLDEST = (False, datetime.min, 0)

Period = tuple[date, date]


def segment_member_label(raw: str | None) -> str:
    return MEMBER_SUFFIX_RE.sub("", (raw or "").strip()).strip()


def segment_item_label(element_label: str | None, std_label: str) -> str:
    return ITEM_SUFFIX_RE.sub("", (element_label or "").strip()) or std_label


@lru_cache(maxsize=1)
def _label_fixes() -> tuple[dict[tuple[str, str], str], dict[tuple[str, str, str], str], frozenset[tuple[str, str]]]:
    raw = json.loads(XBRL_SEGMENT_LABEL_FIXES_PATH.read_text(encoding="utf-8"))
    pdf = json.loads(XBRL_PDF_SEGMENT_LABEL_FIXES_PATH.read_text(encoding="utf-8"))
    rows = (raw.get("rows") or []) + (pdf.get("rows") or [])
    members = {(str(f["code"]), str(f["shown"])): str(f["as"]) for f in rows}
    items = {(str(f["ns"]), str(f["name"]), str(f["shown"])): str(f["as"]) for f in raw.get("items") or []}
    bottom = frozenset((str(f["code"]), str(f["shown"])) for f in raw.get("bottom") or [])
    return members, items, bottom


def _item_label(r: Any) -> str:
    shown = segment_item_label(r.element_label, r.std_label)
    return _label_fixes()[1].get((r.element_ns, r.element_name, shown), shown)


def _years_back(d: date, k: int) -> date:
    try:
        return d.replace(year=d.year - k)
    except ValueError:
        return d.replace(year=d.year - k, day=28)


def _span(p: Period) -> int:
    return (p[1] - p[0]).days


def _year_apart(earlier: Period, later: Period) -> bool:
    return (abs((earlier[1] - _years_back(later[1], 1)).days) <= SEGMENT_MATCH_DAYS
            and abs(_span(earlier) - _span(later)) <= SEGMENT_MATCH_DAYS)


def _prior_year(cols: list[Period], i: int) -> int | None:
    want = _years_back(cols[i][1], 1)
    near = [j for j, p in enumerate(cols)
            if abs((p[1] - want).days) <= SEGMENT_MATCH_DAYS and abs(_span(p) - _span(cols[i])) <= SEGMENT_MATCH_DAYS]
    return min(near, key=lambda j: (abs((cols[j][1] - want).days), abs(_span(cols[j]) - _span(cols[i]))), default=None)


def _pct(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den <= 0:
        return None
    return round(num / den * 100, 1)


def _growth(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None or cur <= 0 or prev <= 0:
        return None
    return round((cur / prev - 1) * 100, 1)


def _value(got: dict[int, Any], i: int | None) -> float | None:
    return float(got[i].value) if i is not None and i in got else None


def _segment_rows(db: Session, code5: str, consolidated: bool, as_of: datetime | None = None) -> list[Any]:
    rows = (
        db.query(
            XbrlSegment.filing_id, XbrlSegment.period_type, XbrlSegment.period_start, XbrlSegment.period_end,
            XbrlSegment.member, XbrlSegment.member_kind, XbrlSegment.member_label_ja, XbrlSegment.value,
            XbrlSegment.source_fact_id, XbrlSegment.is_prior, XbrlStdItem.code.label("item"), XbrlStdItem.label_ja.label("std_label"),
            XbrlElement.label_ja.label("element_label"), XbrlElement.namespace_key.label("element_ns"),
            XbrlElement.local_name.label("element_name"), XbrlFiling.source,
            XbrlFiling.doc_id, XbrlFiling.doc_type, XbrlFiling.submitted_at, XbrlFiling.accounting_standard,
        )
        .join(XbrlFiling, XbrlFiling.id == XbrlSegment.filing_id)
        .join(XbrlStdItem, XbrlStdItem.id == XbrlSegment.std_item_id)
        .outerjoin(XbrlElement, XbrlElement.id == XbrlSegment.source_element_id)
        .filter(XbrlSegment.code == code5, XbrlSegment.is_consolidated == consolidated)
        .order_by(XbrlSegment.source_fact_id.is_(None), XbrlSegment.source_fact_id)
        .all()
    )
    return [r for r in rows if visible(as_of, r.submitted_at)]


def _columns(rows: list[Any], view: str) -> tuple[list[Period], dict[Period, Any]]:
    newest: dict[Period, Any] = {}
    for r in rows:
        p = (r.period_start, r.period_end)
        if r.period_start is not None and _stamp(r) > _stamp(newest.get(p)):
            newest[p] = r
    longest: dict[date, Period] = {}
    for p, r in newest.items():
        if (view == "quarterly" or r.period_type == "FY") and (p[1] not in longest or _span(p) > _span(longest[p[1]])):
            longest[p[1]] = p
    cols = sorted(longest.values(), key=lambda p: p[1])
    return cols, {p: newest[p] for p in cols}


def _stamp(r: Any) -> tuple:
    return (r.source != PDF_SOURCE, r.submitted_at, r.filing_id) if r is not None else OLDEST


Cells = dict[str, dict[str, float]]


def _restated_rows(rows: list[Any], cols: list[Period]) -> dict[int, list[Any]]:
    out: dict[int, list[Any]] = {}
    for i, p in enumerate(cols):
        mine = [r for r in rows if r.period_end == p[1] and r.period_start == p[0]]
        if mine:
            newest = max(mine, key=_stamp).filing_id
            out[i] = [r for r in mine if r.filing_id == newest]
    return out


def _by_cell(rows: list[Any], names: dict[str, str]) -> Cells:
    out: Cells = {}
    for r in rows:
        out.setdefault(names[r.member], {}).setdefault(r.item, float(r.value))
    return out


def _is_restated(old: Cells, new: Cells) -> bool:
    return any(
        name not in old or (item in old[name] and abs(old[name][item] - value) > RESTATED_MIN)
        for name, by_item in new.items() if not BOTTOM_LABEL_RE.search(name) for item, value in by_item.items()
    )


def _member_names(code5: str, rows: list[Any]) -> dict[str, str]:
    best: dict[str, tuple] = {}
    for r in rows:
        local = r.member.split(":", 1)[-1]
        if r.member_label_ja and _stamp(r) > best.get(local, (OLDEST, ""))[0]:
            best[local] = (_stamp(r), segment_member_label(r.member_label_ja))
    fixes = _label_fixes()[0]
    names = {}
    for r in rows:
        local = r.member.split(":", 1)[-1]
        shown = best.get(local, (None, ""))[1] or STANDARD_MEMBER_LABEL.get(local) or local.removesuffix("Member")
        names[r.member] = fixes.get((code5, shown), shown)
    return names


def _period_dict(p: Period, r: Any, restated_by: str | None) -> dict[str, Any]:
    return {
        "period_start": p[0].isoformat(), "period_end": p[1].isoformat(),
        "label": f"{p[1].year % 100:02d}.{p[1].month:02d}", "period_type": r.period_type,
        "source": r.source, "source_label": SEGMENT_DOC_KIND.get((r.source, r.doc_type), "短信"),
        "doc_id": r.doc_id, "submitted_at": f"{r.submitted_at:%Y-%m-%d %H:%M}" if r.submitted_at else None,
        "accounting_standard": r.accounting_standard, "restated_by": restated_by,
    }


def _basis(db: Session, code5: str, as_of: datetime | None) -> bool | None:
    if as_of is None:
        return db.query(func.max(XbrlSegment.is_consolidated)).filter(XbrlSegment.code == code5).scalar()
    seen = (db.query(XbrlSegment.is_consolidated, XbrlFiling.submitted_at)
            .join(XbrlFiling, XbrlFiling.id == XbrlSegment.filing_id)
            .filter(XbrlSegment.code == code5).distinct().all())
    return max((bool(c) for c, at in seen if visible(as_of, at)), default=None)


def segment_table(db: Session, code5: str, view: str, periods: int, as_of: datetime | None = None,
                  *, model_basis: bool | None = None) -> dict[str, Any]:
    stock = db.get(Stock, code5)
    basis = _basis(db, code5, as_of) if model_basis is None else model_basis
    out: dict[str, Any] = {
        "code": code5, "name": stock.name if stock else None, "view": view,
        "consolidated": basis is None or bool(basis), "other_view_available": False,
        "item_labels": {}, "periods": [], "segments": [],
    }
    if basis is None:
        return out
    every = _segment_rows(db, code5, bool(basis), as_of)
    rows = [r for r in every if not r.is_prior]
    cols, chosen = _columns(rows, view)
    out["other_view_available"] = bool(_columns(rows, next(v for v in SEGMENT_VIEWS if v != view))[0])
    names = _member_names(code5, every if model_basis is None else rows)
    col_of = {(chosen[p].filing_id, p[1]): i for i, p in enumerate(cols)}
    cells: dict[str, dict[str, dict[int, Any]]] = {}
    for r in rows:
        i = col_of.get((r.filing_id, r.period_end))
        if i is not None and r.period_start in (None, cols[i][0]):
            cells.setdefault(names[r.member], {}).setdefault(r.item, {}).setdefault(i, r)

    reported: dict[int, Cells] = {i: {} for i in range(len(cols))}
    for name, by_item in cells.items():
        for item, got in by_item.items():
            for i, r in got.items():
                reported[i].setdefault(name, {})[item] = float(r.value)
    later = _restated_rows([r for r in every if r.is_prior], cols) if model_basis is None else {}
    base = {**reported, **{i: _by_cell(got, names) for i, got in later.items()}}
    restated = {i: got for i, got in later.items() if _is_restated(reported[i], base[i])}
    for i, got in restated.items():
        items = {r.item for r in got}
        for by_item in cells.values():
            for item in items & by_item.keys():
                by_item[item].pop(i, None)
        for r in got:
            cells.setdefault(names[r.member], {}).setdefault(r.item, {}).setdefault(i, r)

    keep = range(max(0, len(cols) - periods), len(cols))
    prior = {i: _prior_year(cols, i) for i in keep}
    label_rows: dict[str, Any] = {}
    ranked = []
    for name, by_item in cells.items():
        present = [(i, r) for got in by_item.values() for i, r in got.items() if i in keep]
        if not present:
            continue
        values = {item: [_value(by_item[item], i) for i in keep] for item in SEGMENT_ITEMS
                  if any(i in keep for i in by_item.get(item, {}))}
        for item in values:
            rank, r = max((((r.source_fact_id is not None, i), r) for i, r in by_item[item].items() if i in keep),
                          key=lambda x: x[0])
            if rank > label_rows.get(item, ((False, -1), None))[0]:
                label_rows[item] = (rank, r)
        last = max(i for i, _ in present)
        cited = max((i for i, r in present if r.source_fact_id is not None), default=None)
        facts = sorted(r.source_fact_id for i, r in present if i == cited and r.source_fact_id is not None)
        bottom = (any(member_kind(r.member) in BOTTOM_KINDS for _, r in present) or bool(BOTTOM_LABEL_RE.search(name))
                  or (code5, name) in _label_fixes()[2])
        none = [None] * len(keep)
        sales, profit = (values.get(k, none) for k in ("seg_net_sales", "seg_profit"))
        lead = next(iter(values.values()))[-1] or 0
        ranked.append(((bottom, -last, not facts, facts[0] if facts else 0, -lead), {
            **({"role": max(present, key=lambda pair: pair[0])[1].member_kind} if model_basis is not None else {}),
            "key": name, "label": name, "kind": "bottom" if bottom else "segment", "values": values,
            "margin": [_pct(p, s) for p, s in zip(profit, sales)],
            "yoy": {item: [_growth(reported[i].get(name, {}).get(item), base.get(prior[i], {}).get(name, {}).get(item)) for i in keep]
                    for item in SEGMENT_YOY_ITEMS if item in values},
            "roa": [_pct(of.get("seg_profit"), of.get("seg_assets")) for of in (reported[i].get(name, {}) for i in keep)],
        }))
    if not ranked:
        return out
    out["segments"] = [seg for _, seg in sorted(ranked, key=lambda x: x[0])]
    out["item_labels"] = {item: _item_label(label_rows[item][1]) for item in SEGMENT_ITEMS if item in label_rows}
    out["periods"] = [_period_dict(cols[i], chosen[cols[i]], restated[i][0].doc_id if i in restated else None) for i in keep]
    return out
