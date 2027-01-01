from __future__ import annotations

import gzip
import json
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import XBRL_PDF_SEGMENT_READINGS_PATH
from app.models import Statement, TdnetPdfDocument, XbrlFiling, XbrlFinancial, XbrlSegment, XbrlStdItem
from app.xbrl.context import shift_years
from app.xbrl.pdf.segment_reader import Item, Kind, Reading, SegmentRow, read_segments
from app.xbrl.pdf._tanshin import UnitKind, scaled
from app.xbrl.pdf.segment_gate import check, sales_rows, unit_size

SOURCE = "tdnet_pdf"
PERIODS = frozenset({"Q1", "Q3"})
AXIS = "jpcrp_cor:OperatingSegmentsAxis"
MEMBER_PREFIX = "pdf:"
BOTTOM_MEMBER: dict[Kind, str] = {
    "subtotal": "ReportableSegmentsMember",
    "other": "OperatingSegmentsNotIncludedInReportableSegmentsAndOtherRevenueGeneratingBusinessActivitiesMember",
    "total": "TotalOfReportableSegmentsAndOthersMember",
    "reconciling": "ReconcilingItemsMember",
}
STD_ITEM: dict[Item, str] = {"sales": "seg_net_sales", "external": "seg_external_sales", "profit": "seg_profit"}
FROM_RULES = "rules"
FROM_READINGS = "readings"


@dataclass(frozen=True)
class SegmentValue:
    member: str
    label: str | None
    kind: Kind
    std_item: str
    value: Decimal


@dataclass(frozen=True)
class PdfSegments:
    cause: str
    values: tuple[SegmentValue, ...] = ()
    profit_measure: str | None = None
    reading: Reading | None = None
    prior: tuple[SegmentValue, ...] = ()

    @property
    def ok(self) -> bool:
        return self.cause in (FROM_RULES, FROM_READINGS)


def _members(rows: list[SegmentRow]) -> dict[int, tuple[str, str | None]] | None:
    cols: dict[int, SegmentRow] = {}
    for r in rows:
        if r.kind != "consolidated":
            cols.setdefault(r.col, r)
    per_kind = Counter(r.kind for r in cols.values())
    out: dict[int, tuple[str, str | None]] = {}
    for col, r in cols.items():
        if r.kind in BOTTOM_MEMBER and per_kind[r.kind] == 1:
            out[col] = (MEMBER_PREFIX + BOTTOM_MEMBER[r.kind], None)
        else:
            out[col] = (MEMBER_PREFIX + r.label, r.label)
    if len({m for m, _ in out.values()}) != len(out):
        return None
    return out


def _reportable_total(rows: list[SegmentRow], unit: Decimal) -> int | None:
    subtotals = sorted({r.col for r in rows if r.kind == "subtotal"})
    if len(subtotals) <= 1:
        return subtotals[0] if subtotals else None
    last = subtotals[-1]
    for item in {r.item for r in rows}:
        mine = [r for r in rows if r.item == item]
        segments = [r.value for r in mine if r.kind == "segment" and r.col < last]
        total = next((r.value for r in mine if r.col == last), None)
        if total is not None and abs(sum(segments, Decimal(0)) - total) > len(segments) * unit:
            return None
    return last


def segment_values(reading: Reading) -> tuple[SegmentValue, ...] | None:
    picked = sales_rows(reading.rows) + [r for r in reading.rows if r.item in ("external", "profit")]
    picked = [r for r in picked if r.kind != "consolidated"]
    kept = _reportable_total(picked, unit_size(reading))
    picked = [r for r in picked if r.kind != "subtotal" or r.col == kept]
    last = {r.label: r.col for r in sorted(picked, key=lambda r: r.col) if r.kind != "segment"}
    picked = [r for r in picked if r.kind == "segment" or last[r.label] == r.col]
    members = _members(picked)
    if members is None:
        return None
    out: dict[tuple[str, str], SegmentValue] = {}
    for r in picked:
        member, label = members[r.col]
        out.setdefault((STD_ITEM[r.item], member), SegmentValue(member, label, r.kind, STD_ITEM[r.item], r.value))
    return tuple(out.values())


def evaluate(reading: Reading, fin: dict, stmt: dict, source: str = FROM_RULES) -> PdfSegments:
    if reading.status != "parsed":
        return PdfSegments(f"{reading.status}:{reading.reason.split(':')[0]}", reading=reading)
    verdict = check(reading, fin, stmt)
    if not verdict.ok:
        return PdfSegments(f"gate:{verdict.cause}", reading=reading)
    values = segment_values(reading)
    if values is None:
        return PdfSegments("gate:duplicate-label", reading=reading)
    return PdfSegments(source, values, verdict.profit_measure, reading)


def reading_from_json(raw: dict[str, Any]) -> Reading:
    unit = UnitKind[raw["unit"]]
    columns = raw["columns"]
    rows = tuple(
        SegmentRow(columns[col]["label"], columns[col]["kind"], item, scaled(Decimal(str(value)), unit), col)
        for item, values in raw["rows"].items()
        for col, value in enumerate(values)
        if value is not None
    )
    bridge, sales_bridge = (tuple(
        SegmentRow(b["label"], b["kind"], item, scaled(Decimal(str(b["value"])), unit))
        for b in raw.get(key) or []
    ) for key, item in (("bridge", "profit"), ("sales_bridge", "sales")))
    return Reading("parsed", "", unit.name, rows, None, tuple(c["label"] for c in columns), bridge, sales_bridge)


def load_readings(path: Path | None = None) -> dict[str, Reading]:
    src = XBRL_PDF_SEGMENT_READINGS_PATH if path is None else path
    if not src.exists():
        return {}
    raw = json.loads(src.read_text(encoding="utf-8"))
    out: dict[str, Reading] = {}
    for item in raw.get("readings") or []:
        no = str(item["disclosure_no"])
        if no in out:
            raise ValueError(f"duplicate disclosure_no in pdf segment readings: {no}")
        out[no] = reading_from_json(item)
    return out


@lru_cache(maxsize=1)
def stored_readings() -> dict[str, Reading]:
    return load_readings()


def gate_inputs(db: Session, filing_id: int | None, statement: Statement) -> tuple[dict, dict]:
    fin: dict[str, float] = {}
    rows = (
        db.query(XbrlStdItem.code, XbrlFinancial.value)
        .join(XbrlStdItem, XbrlStdItem.id == XbrlFinancial.std_item_id)
        .filter(
            XbrlFinancial.filing_id == filing_id, XbrlFinancial.period_end == statement.period_end,
            XbrlFinancial.value_kind == "actual", XbrlStdItem.statement == "PL",
        )
        .order_by(XbrlFinancial.period_start)
    )
    for code, value in rows:
        fin.setdefault(code, float(value))
    stmt = {"net_sales": statement.net_sales, "operating_profit": statement.operating_profit,
            "ordinary_profit": statement.ordinary_profit}
    return fin, stmt


def _period(statement: Statement) -> tuple[date, date] | None:
    if statement.fiscal_year_start is None or statement.period_end is None:
        return None
    return statement.fiscal_year_start, statement.period_end


def read_pdf_segments(db: Session, filing: XbrlFiling, readings: dict[str, Reading] | None = None) -> PdfSegments:
    if filing.source != SOURCE or filing.period_type not in PERIODS:
        return PdfSegments("skip:period")
    statement = db.get(Statement, filing.doc_id)
    doc = db.get(TdnetPdfDocument, filing.doc_id)
    period = _period(statement) if statement is not None else None
    if period is None or doc is None or not doc.html_gz:
        return PdfSegments("skip:no-source")
    db.flush()
    fin, stmt = gate_inputs(db, filing.id, statement)
    html = gzip.decompress(doc.html_gz).decode("utf-8", "replace")
    found = evaluate(read_segments(html, *period), fin, stmt)
    prior = _read_prior(db, statement, html)
    if found.ok:
        return replace(found, prior=prior)
    stored = (stored_readings() if readings is None else readings).get(filing.doc_id)
    if stored is None:
        return found
    second = evaluate(stored, fin, stmt, FROM_READINGS)
    return replace(second, prior=prior) if second.ok else PdfSegments(f"readings-{second.cause}", reading=stored)


def prior_statement(db: Session, statement: Statement) -> Statement | None:
    start, end = _period(statement)
    return (
        db.query(Statement)
        .filter(
            Statement.code == statement.code, Statement.type_of_period == statement.type_of_period,
            Statement.fiscal_year_start == shift_years(start, -1), Statement.period_end == shift_years(end, -1),
            Statement.type_of_document.contains("NonConsolidated") == ("NonConsolidated" in (statement.type_of_document or "")),
            Statement.net_sales.isnot(None),
        )
        .order_by(Statement.disclosed_date.desc(), Statement.disclosure_no.desc())
        .first()
    )


def _read_prior(db: Session, statement: Statement, html: str) -> tuple[SegmentValue, ...]:
    before = prior_statement(db, statement)
    if before is None:
        return ()
    filed = db.query(XbrlFiling.id).filter(XbrlFiling.disclosure_no == before.disclosure_no).order_by(XbrlFiling.id).first()
    fin, stmt = gate_inputs(db, filed[0] if filed else None, before)
    return evaluate(read_segments(html, *_period(before), side="前"), fin, stmt).values


def store_pdf_segments(
    db: Session, filing: XbrlFiling, now: datetime, readings: dict[str, Reading] | None = None,
) -> PdfSegments:
    found = read_pdf_segments(db, filing, readings)
    if not found.ok:
        return found
    statement = db.get(Statement, filing.doc_id)
    start, end = _period(statement)
    consolidated = "NonConsolidated" not in (statement.type_of_document or "")
    _add_values(db, filing, now, found.values, (start, end), consolidated, False)
    _add_values(db, filing, now, found.prior, (shift_years(start, -1), shift_years(end, -1)), consolidated, True)
    return found


def _add_values(
    db: Session, filing: XbrlFiling, now: datetime, values: tuple[SegmentValue, ...], period: tuple[date, date],
    consolidated: bool, is_prior: bool,
) -> None:
    std_ids = dict(db.query(XbrlStdItem.code, XbrlStdItem.id).filter(XbrlStdItem.code.in_(list(STD_ITEM.values()))))
    for v in values:
        if v.std_item not in std_ids:
            continue
        db.add(XbrlSegment(
            code=filing.code,
            filing_id=filing.id,
            std_item_id=std_ids[v.std_item],
            axis=AXIS,
            member=v.member,
            member_label_ja=v.label,
            member_kind=v.kind,
            is_consolidated=consolidated,
            period_type=filing.period_type,
            period_start=period[0],
            period_end=period[1],
            value=v.value,
            unit="JPY",
            source_fact_id=None,
            source_element_id=None,
            is_prior=is_prior,
            generated_at=now,
        ))


def replace_pdf_segments(
    db: Session, filing: XbrlFiling, now: datetime, readings: dict[str, Reading] | None = None,
) -> PdfSegments:
    db.query(XbrlSegment).filter_by(filing_id=filing.id).delete(synchronize_session="fetch")
    return store_pdf_segments(db, filing, now, readings)


def pdf_segment_filings(
    db: Session, since: date | None = None, until: date | None = None, codes: list[str] | None = None,
) -> list[XbrlFiling]:
    q = db.query(XbrlFiling).filter(
        XbrlFiling.source == SOURCE, XbrlFiling.parse_status == "parsed", XbrlFiling.period_type.in_(sorted(PERIODS)),
    )
    if since is not None:
        q = q.filter(XbrlFiling.submitted_at >= datetime.combine(since, datetime.min.time()))
    if until is not None:
        q = q.filter(XbrlFiling.submitted_at < datetime.combine(until, datetime.min.time()) + timedelta(days=1))
    if codes:
        q = q.filter(XbrlFiling.code.in_(codes))
    return q.order_by(XbrlFiling.submitted_at, XbrlFiling.id).all()
