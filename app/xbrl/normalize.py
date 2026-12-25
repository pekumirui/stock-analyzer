from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    XbrlContext,
    XbrlElement,
    XbrlElementMapping,
    XbrlFact,
    XbrlFiling,
    XbrlFinancial,
    XbrlMajorShareholder,
    XbrlSegment,
    XbrlShareholderFiling,
    XbrlShareholdingByCategory,
    XbrlStdItem,
)
from app.xbrl.revenue_tags import INCOME_OF_REVENUE, revenue_tag_fixes
from app.xbrl.segments import SEGMENT_STATEMENT, normalize_segments
from app.xbrl.shareholders import normalize_shareholders, refresh_versions


CONSOL_ONLY_MEMBERS = {"ConsolidatedMember", "NonConsolidatedMember"}
RESULT_FORECAST_MEMBERS = {"ResultMember", "ForecastMember"}
REVISION_MEMBERS = {"CurrentMember", "PreviousMember"}
RANGE_LOWER = {"LowerMember", "MinimumMember"}
RANGE_UPPER = {"UpperMember", "MaximumMember"}
DIVIDEND_SLOT = {
    "FirstQuarterMember": "Q1",
    "SecondQuarterMember": "Q2",
    "InterimMember": "Q2",
    "ThirdQuarterMember": "Q3",
    "YearEndMember": "year_end",
    "AnnualMember": "annual",
}
ALLOWED_MEMBERS = (
    CONSOL_ONLY_MEMBERS
    | RESULT_FORECAST_MEMBERS
    | REVISION_MEMBERS
    | RANGE_LOWER
    | RANGE_UPPER
    | set(DIVIDEND_SLOT)
)

LEGACY_PRIMARY_CODES = {
    "cash_and_deposits",
    "current_assets",
    "noncurrent_assets",
    "total_assets",
    "current_liabilities",
    "noncurrent_liabilities",
    "total_liabilities",
    "shareholders_equity",
    "net_assets",
    "net_sales",
    "cost_of_sales",
    "gross_profit",
    "sga",
    "operating_income",
    "ordinary_income",
    "profit_before_tax",
    "net_income",
    "operating_cf",
    "investing_cf",
    "financing_cf",
    "capex",
    "depreciation",
    "cash_end",
}
FORECAST_ITEM_CODES = {
    "net_sales",
    "operating_income",
    "ordinary_income",
    "net_income",
    "eps_basic",
    "dps",
}
EPS_ITEM_CODES = {"eps_basic", "eps_diluted"}
DPS_ITEM_CODES = {"dps"}
SUMMARY_ACTUAL_CODES = EPS_ITEM_CODES | {"bps", "equity_ratio", "roe"}

VALUE_KIND_ACTUAL = "actual"
VALUE_KIND_FORECAST = "forecast"
VALUE_KIND_FORECAST_PREV = "forecast_previous"
RANGE_POINT = "point"
RANGE_LOWER_SIDE = "lower"
RANGE_UPPER_SIDE = "upper"
SUMMARY_NS = "tse-ed-t"
REIT_SUMMARY_NS = "tse-re-t"
ZIP_SUMMARY_NAMESPACES = frozenset({SUMMARY_NS, REIT_SUMMARY_NS})
SUMMARY_FIRST_CODES = frozenset({"net_sales", "operating_income", "ordinary_income", "net_income"})
SOURCE_LAYER_PRIMARY = "primary"
SOURCE_LAYER_SUMMARY = "summary"
MONTHS_PART = "months"
OPERATING_GROSS_PROFIT = {
    ("jppfs_cor", "GrossOperatingRevenue"): ("jppfs_cor", "OperatingGrossProfit"),
    ("tse-ed-t", "GrossOperatingRevenues"): ("jppfs_cor", "OperatingGrossProfit"),
    ("pdf-pl", "営業総収入"): ("pdf-pl", "営業総利益"),
    ("pdf-pl", "営業総収入合計"): ("pdf-pl", "営業総利益"),
}
ELEMENT_CHUNK = 900
CONSOLIDATED_DEI = ("jpdei_cor", "WhetherConsolidatedFinancialStatementsArePreparedDEI")


def _dims(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _member_local(raw: str) -> str:
    return str(raw).split(":", 1)[-1]


def _members_of(ctx: XbrlContext) -> list[str]:
    return [_member_local(v) for v in _dims(ctx.dimensions_json).values()]


def is_primary_statement(ctx: XbrlContext) -> bool:
    if not ctx.has_dimensions:
        return True
    dims = _dims(ctx.dimensions_json)
    if not dims:
        return True
    for member in dims.values():
        if _member_local(member) not in CONSOL_ONLY_MEMBERS:
            return False
    return True


@dataclass(frozen=True)
class ContextClass:
    value_kind: str
    range_side: str
    dividend_slot: str | None


def classify_context(ctx: XbrlContext) -> ContextClass | None:
    members = _members_of(ctx)
    if any(m not in ALLOWED_MEMBERS for m in members):
        return None
    is_range = any(m in RANGE_LOWER or m in RANGE_UPPER for m in members)
    if "ForecastMember" in members or is_range:
        kind = (
            VALUE_KIND_FORECAST_PREV
            if "PreviousMember" in members
            else VALUE_KIND_FORECAST
        )
    else:
        kind = VALUE_KIND_ACTUAL
    if any(m in RANGE_LOWER for m in members):
        range_side = RANGE_LOWER_SIDE
    elif any(m in RANGE_UPPER for m in members):
        range_side = RANGE_UPPER_SIDE
    else:
        range_side = RANGE_POINT
    slot = next((DIVIDEND_SLOT[m] for m in members if m in DIVIDEND_SLOT), None)
    return ContextClass(value_kind=kind, range_side=range_side, dividend_slot=slot)


def infer_target_period(
    ctx: XbrlContext,
    filing: XbrlFiling,
    klass: ContextClass,
    std_code: str,
) -> str:
    if std_code in DPS_ITEM_CODES and klass.dividend_slot:
        return klass.dividend_slot
    if klass.value_kind == VALUE_KIND_ACTUAL:
        return filing.period_type or "FY"
    ref = (ctx.context_ref or "").lower()
    if "accumulatedq1" in ref or "firstquarter" in ref:
        return "Q1"
    if "interim" in ref or "accumulatedq2" in ref or "secondquarter" in ref:
        return "H1"
    if "accumulatedq3" in ref or "thirdquarter" in ref:
        return "Q3"
    if "nextyear" in ref or "currentyear" in ref or "fiscalyear" in ref:
        return "FY"
    if ctx.start_date and ctx.end_date:
        days = (ctx.end_date - ctx.start_date).days
        if 80 <= days <= 100:
            return "Q1"
        if 150 <= days <= 220:
            return "H1"
        if 240 <= days <= 300:
            return "Q3"
        if days >= 300:
            return "FY"
    return "FY"


def _accepts_fact(std: XbrlStdItem, ctx: XbrlContext, klass: ContextClass) -> bool:
    code = std.code
    if klass.value_kind in (VALUE_KIND_FORECAST, VALUE_KIND_FORECAST_PREV):
        return code in FORECAST_ITEM_CODES
    if code in DPS_ITEM_CODES:
        return klass.dividend_slot is not None
    if code in SUMMARY_ACTUAL_CODES:
        if klass.dividend_slot:
            return False
        members = _members_of(ctx)
        if "ForecastMember" in members:
            return False
        return is_primary_statement(ctx) or "ResultMember" in members or not members
    if code in LEGACY_PRIMARY_CODES:
        return is_primary_statement(ctx) and ctx.relative_period == "current"
    return (
        klass.value_kind == VALUE_KIND_ACTUAL
        and klass.range_side == RANGE_POINT
        and klass.dividend_slot is None
        and is_primary_statement(ctx)
        and ctx.relative_period == "current"
    )


def is_normalizable_context(ctx: XbrlContext) -> bool:
    klass = classify_context(ctx)
    if klass is None:
        return False
    return not _skip_non_current_actual(ctx, klass)


def _skip_non_current_actual(ctx: XbrlContext, klass: ContextClass) -> bool:
    if klass.value_kind != VALUE_KIND_ACTUAL:
        return False
    if ctx.relative_period == "current":
        return False
    if klass.dividend_slot and ctx.relative_period is None:
        return False
    return True


def local_name_is_ifrs(el: XbrlElement | None) -> bool:
    if el is None:
        return False
    return (el.local_name or "").endswith("IFRS")


def is_jppfs_element(el: XbrlElement) -> bool:
    key = (el.namespace_key or "").lower()
    uri = (el.namespace_uri or "").lower()
    return key.startswith("jppfs") or "/jppfs/" in uri or "taxonomy/jppfs" in uri


def skip_jppfs_on_ifrs_filing(filing: XbrlFiling, el: XbrlElement) -> bool:
    if filing.accounting_standard != "IFRS":
        return False
    return is_jppfs_element(el)


def mapping_applies(
    mapping: XbrlElementMapping,
    filing: XbrlFiling,
    el: XbrlElement | None = None,
    ctx: XbrlContext | None = None,
) -> bool:
    if mapping.accounting_standard is None:
        return True
    if mapping.accounting_standard == filing.accounting_standard:
        return True
    if mapping.accounting_standard == "IFRS" and local_name_is_ifrs(el):
        return True
    if (
        mapping.accounting_standard == "JPGAAP"
        and ctx is not None
        and not ctx.is_consolidated
        and el is not None
        and (el.namespace_key or "").startswith("pdf-")
    ):
        return True
    return False


def source_layer_of(el: XbrlElement) -> str:
    if (el.namespace_key or "") in ZIP_SUMMARY_NAMESPACES:
        return SOURCE_LAYER_SUMMARY
    return SOURCE_LAYER_PRIMARY


def _legacy_actual_key(std: XbrlStdItem) -> tuple:
    return ("legacy", std.id)


def _is_summary_result(el: XbrlElement, ctx: XbrlContext, klass: ContextClass, namespaces: frozenset) -> bool:
    if (el.namespace_key or "") not in namespaces:
        return False
    if klass.value_kind != VALUE_KIND_ACTUAL or klass.range_side != RANGE_POINT:
        return False
    return "ResultMember" in _members_of(ctx)


def is_summary_first_actual(
    el: XbrlElement,
    ctx: XbrlContext,
    klass: ContextClass,
    std: XbrlStdItem,
) -> bool:
    return std.code in SUMMARY_FIRST_CODES and _is_summary_result(el, ctx, klass, ZIP_SUMMARY_NAMESPACES)


def _chosen_key(
    std: XbrlStdItem,
    ctx: XbrlContext,
    klass: ContextClass,
    target_period: str,
    consolidated: bool,
) -> tuple:
    if (
        std.code in LEGACY_PRIMARY_CODES
        and klass.value_kind == VALUE_KIND_ACTUAL
        and klass.range_side == RANGE_POINT
    ):
        return ("legacy", std.id)
    return (
        std.id,
        consolidated,
        ctx.end_date,
        klass.value_kind,
        klass.range_side,
        target_period,
    )


def _add_months(chosen: dict[tuple, tuple], months: dict[tuple, tuple]) -> None:
    for key, (mval, mfact, mel, mctx, mpri, mklass, mtp, mstd) in months.items():
        base = chosen.get(key)
        years = base[0] if base else Decimal(0)
        value = (years + mval / 12).quantize(Decimal("0.01"))
        if base:
            chosen[key] = (value, *base[1:])
        else:
            chosen[key] = (value, mfact, mel, mctx, mpri, mklass, mtp, mstd)


def is_pure_unit(raw: str | None) -> bool:
    u = (raw or "").strip().lower()
    return (not u) or u == "pure" or u.endswith(":pure")


def financial_unit(std_unit: str | None, fact_unit: str | None) -> str:
    if is_pure_unit(fact_unit) and std_unit:
        return std_unit[:32]
    return ((fact_unit or "").strip() or "JPY")[:32]


def _elements_of(db: Session, facts: list[XbrlFact]) -> dict[int, XbrlElement]:
    ids = sorted({f.element_id for f in facts})
    out: dict[int, XbrlElement] = {}
    for i in range(0, len(ids), ELEMENT_CHUNK):
        chunk = ids[i:i + ELEMENT_CHUNK]
        out.update({e.id: e for e in db.execute(select(XbrlElement.__table__).where(XbrlElement.id.in_(chunk)))})
    return out


def has_no_consolidated_statements(facts: list[XbrlFact], elements: dict[int, XbrlElement]) -> bool:
    for fact in facts:
        el = elements.get(fact.element_id)
        if el is not None and (el.namespace_key, el.local_name) == CONSOLIDATED_DEI:
            return (fact.value_text or "").strip().lower() == "false"
    return False


@dataclass(frozen=True)
class MappingBook:
    std_items: dict[int, XbrlStdItem]
    by_elem: dict[tuple[str, str], list[XbrlElementMapping]]


@dataclass
class _Inputs:
    std_items: dict[int, XbrlStdItem]
    by_elem: dict[tuple[str, str], list[XbrlElementMapping]]
    contexts: dict[int, Any]
    facts: list[XbrlFact]
    elements: dict[int, XbrlElement]
    single_entity: bool

    def consolidated(self, ctx) -> bool:
        return bool(ctx.is_consolidated) and not self.single_entity


def mapping_book(db: Session) -> MappingBook:
    std_items = {
        s.id: s for s in db.query(XbrlStdItem).all() if s.statement != SEGMENT_STATEMENT
    }
    by_elem: dict[tuple[str, str], list[XbrlElementMapping]] = {}
    for m in db.query(XbrlElementMapping).all():
        if m.std_item_id in std_items:
            by_elem.setdefault((m.namespace_key, m.local_name), []).append(m)
    return MappingBook(std_items, by_elem)


def _inputs(db: Session, filing: XbrlFiling, book: MappingBook) -> _Inputs:
    contexts = {
        c.id: c
        for c in db.execute(select(XbrlContext.__table__).where(XbrlContext.filing_id == filing.id))
    }
    facts = db.execute(select(XbrlFact.__table__).where(XbrlFact.filing_id == filing.id)).all()
    elements = _elements_of(db, facts)
    return _Inputs(book.std_items, book.by_elem, contexts, facts, elements,
                   has_no_consolidated_statements(facts, elements))


def _element_key(el: XbrlElement) -> tuple[str, str]:
    return (el.namespace_key or "", el.local_name)


def _read_as(filing: XbrlFiling, el: XbrlElement, fact: XbrlFact) -> tuple[str, str]:
    fix = revenue_tag_fixes().get(filing.disclosure_no or "")
    if (fix is not None and _element_key(el) == (SUMMARY_NS, fix.element)
            and Decimal(str(fact.value_num)) in fix.values):
        return SUMMARY_NS, INCOME_OF_REVENUE[fix.element]
    return _element_key(el)


def _revenue_tag_warning(filing: XbrlFiling, given: _Inputs) -> str | None:
    tables: dict[tuple, dict[str, list[tuple[str, Decimal]]]] = {}
    for fact in given.facts:
        el, ctx = given.elements.get(fact.element_id), given.contexts.get(fact.context_id)
        if el is None or ctx is None or el.namespace_key != SUMMARY_NS or fact.is_nil or fact.value_num is None:
            continue
        klass = classify_context(ctx)
        if klass is None or _skip_non_current_actual(ctx, klass):
            continue
        _ns, name = key = _read_as(filing, el, fact)
        for mapping in given.by_elem.get(key, []):
            code = given.std_items[mapping.std_item_id].code
            table = (bool(ctx.is_consolidated), klass.value_kind, infer_target_period(ctx, filing, klass, code),
                     ctx.end_date)
            tables.setdefault(table, {}).setdefault(code, []).append((name, Decimal(str(fact.value_num))))

    fix = revenue_tag_fixes().get(filing.disclosure_no or "")
    found: set[tuple[str, Decimal]] = set()
    for items in tables.values():
        sales = items.get("net_sales", [])
        revenues = {(name, value) for name, value in sales if name in INCOME_OF_REVENUE}
        if fix is not None or (len(revenues) < len(sales) and "operating_income" not in items):
            found |= revenues
    if not found:
        return None
    kind = "candidate" if fix is None else "fix-mismatch"
    got = ",".join(f"{name}={value:.0f}" for name, value in sorted(found))
    return f"WARNING xbrl revenue-tag-{kind} disclosure_no={filing.disclosure_no} code={filing.code} {got}"


def _gross_profit_after_sales(chosen: dict[tuple, tuple], operating_gross: dict[tuple, tuple], given: _Inputs) -> None:
    for _value, _fact, el, ctx, _pri, klass, target_period, std in list(chosen.values()):
        gross_el = OPERATING_GROSS_PROFIT.get(_element_key(el)) if std.code == "net_sales" else None
        for (key, consolidated, candidate_el), entry in operating_gross.items():
            if (candidate_el == gross_el and consolidated == given.consolidated(ctx)
                    and key == _chosen_key(entry[7], ctx, klass, target_period, consolidated)):
                chosen[key] = entry


def _choose(filing: XbrlFiling, given: _Inputs) -> list[tuple]:
    chosen: dict[tuple, tuple] = {}
    months: dict[tuple, tuple] = {}
    summary_first: dict[int, list[tuple]] = {}
    operating_gross: dict[tuple, tuple] = {}
    for fact in given.facts:
        if fact.is_nil or fact.value_num is None:
            continue
        ctx = given.contexts.get(fact.context_id)
        if ctx is None:
            continue
        klass = classify_context(ctx)
        if klass is None:
            continue
        if _skip_non_current_actual(ctx, klass):
            continue
        el = given.elements.get(fact.element_id)
        if el is None:
            continue
        if skip_jppfs_on_ifrs_filing(filing, el):
            continue
        cands = given.by_elem.get(_read_as(filing, el, fact), [])
        applicable = [m for m in cands if mapping_applies(m, filing, el, ctx)]
        if not applicable:
            continue
        applicable.sort(key=lambda m: m.priority)
        mapping = applicable[0]
        std = given.std_items.get(mapping.std_item_id)
        if std is None:
            continue
        if not _accepts_fact(std, ctx, klass):
            if is_summary_first_actual(el, ctx, klass, std):
                target_period = infer_target_period(ctx, filing, klass, std.code)
                value = Decimal(str(fact.value_num))
                if std.sign == "invert":
                    value = -value
                summary_first.setdefault(std.id, []).append((
                    0 if given.consolidated(ctx) else 1,
                    mapping.priority,
                    value, fact, el, ctx, mapping.priority, klass, target_period, std,
                ))
            continue
        target_period = infer_target_period(ctx, filing, klass, std.code)
        value = Decimal(str(fact.value_num))
        if std.sign == "invert":
            value = -value
        consolidated = given.consolidated(ctx)
        key = _chosen_key(std, ctx, klass, target_period, consolidated)
        entry = (value, fact, el, ctx, (not consolidated, mapping.priority), klass, target_period, std)
        if std.code == "gross_profit" and _element_key(el) in OPERATING_GROSS_PROFIT.values():
            operating_gross.setdefault((key, consolidated, _element_key(el)), entry)
        pick = months if mapping.part == MONTHS_PART else chosen
        prev = pick.get(key)
        if prev is None or entry[4] < prev[4]:
            pick[key] = entry
    _add_months(chosen, months)

    for std_id, cands in summary_first.items():
        cands.sort(key=lambda t: (t[0], t[1]))
        chosen[_legacy_actual_key(given.std_items[std_id])] = cands[0][2:]
    _gross_profit_after_sales(chosen, operating_gross, given)
    return list(chosen.values())


def _as_of(ctx: XbrlContext, start: date, end: date) -> SimpleNamespace:
    here = ctx.end_date == end and (ctx.period_type == "instant" or ctx.start_date == start)
    return SimpleNamespace(
        context_ref=ctx.context_ref, period_type=ctx.period_type, start_date=ctx.start_date, end_date=ctx.end_date,
        is_consolidated=ctx.is_consolidated, has_dimensions=ctx.has_dimensions, dimensions_json=ctx.dimensions_json,
        relative_period="current" if here else "prior1",
    )


def actuals_of_period(
    db: Session, filing: XbrlFiling, start: date, end: date, book: MappingBook,
) -> list[tuple[str, bool, Decimal]]:
    given = _inputs(db, filing, book)
    given.contexts = {i: _as_of(c, start, end) for i, c in given.contexts.items()}
    return [
        (std.code, given.consolidated(ctx), value)
        for value, _fact, _el, ctx, _pri, klass, _tp, std in _choose(filing, given)
        if klass.value_kind == VALUE_KIND_ACTUAL and klass.range_side == RANGE_POINT and klass.dividend_slot is None
        and ctx.relative_period == "current"
    ]


def normalize_filing(db: Session, filing: XbrlFiling, now: datetime | None = None) -> dict:
    generated = now or datetime.now(timezone.utc).replace(tzinfo=None)
    given = _inputs(db, filing, mapping_book(db))
    std_items = given.std_items
    consolidated = given.consolidated
    chosen = _choose(filing, given)
    warning = _revenue_tag_warning(filing, given)
    if warning:
        print(warning, flush=True)

    db.query(XbrlFinancial).filter_by(filing_id=filing.id).delete(synchronize_session="fetch")
    db.flush()

    upserted = 0
    filled_std_ids: set[int] = set()
    for value, fact, el, ctx, _pri, klass, target_period, std in chosen:
        row = XbrlFinancial(
            code=filing.code,
            filing_id=filing.id,
            std_item_id=std.id,
            is_consolidated=consolidated(ctx),
            period_end=ctx.end_date,
            value_kind=klass.value_kind,
            range_side=klass.range_side,
            target_period=target_period,
        )
        db.add(row)
        row.period_type = filing.period_type or "FY"
        row.period_start = ctx.start_date
        row.value = value
        row.unit = financial_unit(std.unit, fact.unit)
        row.source_fact_id = fact.id
        row.source_element_id = el.id
        row.source_layer = source_layer_of(el)
        row.generated_at = generated
        upserted += 1
        if std.code in LEGACY_PRIMARY_CODES and klass.value_kind == VALUE_KIND_ACTUAL:
            filled_std_ids.add(std.id)

    if filing.doc_type in {"forecast_revision", "dividend_revision"}:
        missing = []
    else:
        missing = [
            s.code for s in std_items.values()
            if s.is_required and s.id not in filled_std_ids
        ]
    segments = normalize_segments(db, filing, now=generated)
    shareholders = normalize_shareholders(db, filing, now=generated)
    filing.normalized_at = generated
    return {
        "upserted": upserted,
        "missing_required": missing,
        "segments": segments,
        "shareholders": shareholders,
    }


def rebuild_all(db: Session, *, code: str | None = None) -> dict[str, int]:
    def scoped(model):
        q = db.query(model)
        return q.filter_by(code=code) if code else q

    n = scoped(XbrlFinancial).delete(synchronize_session="fetch")
    n_seg = scoped(XbrlSegment).delete(synchronize_session="fetch")
    if code:
        filing_ids = [fid for (fid,) in db.query(XbrlFiling.id).filter_by(code=code)]
        maj_q = db.query(XbrlMajorShareholder)
        cat_q = db.query(XbrlShareholdingByCategory)
        if filing_ids:
            maj_q = maj_q.filter(XbrlMajorShareholder.filing_id.in_(filing_ids))
            cat_q = cat_q.filter(XbrlShareholdingByCategory.filing_id.in_(filing_ids))
        else:
            maj_q = maj_q.filter(False)
            cat_q = cat_q.filter(False)
        n_maj = maj_q.delete(synchronize_session="fetch")
        n_cat = cat_q.delete(synchronize_session="fetch")
    else:
        n_maj = db.query(XbrlMajorShareholder).delete(synchronize_session="fetch")
        n_cat = db.query(XbrlShareholdingByCategory).delete(synchronize_session="fetch")
    n_hdr = scoped(XbrlShareholderFiling).delete(synchronize_session="fetch")
    scoped(XbrlFiling).update({XbrlFiling.normalized_at: None}, synchronize_session=False)
    db.commit()
    db.expire_all()
    processed = errors = 0
    filings_q = db.query(XbrlFiling).filter_by(parse_status="parsed")
    if code:
        filings_q = filings_q.filter_by(code=code)
    for filing in filings_q.all():
        try:
            normalize_filing(db, filing)
            db.commit()
            processed += 1
        except Exception:
            db.rollback()
            errors += 1
    refreshed = refresh_versions(db)
    return {
        "deleted": n,
        "financials": scoped(XbrlFinancial).count(),
        "segments_deleted": n_seg,
        "segments": scoped(XbrlSegment).count(),
        "shareholders_deleted": n_maj + n_cat + n_hdr,
        "shareholders": scoped(XbrlShareholderFiling).count(),
        "processed": processed,
        "errors": errors,
        "refreshed": refreshed,
    }
