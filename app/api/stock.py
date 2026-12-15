from __future__ import annotations

import gzip
import json
import re
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..db import get_session
from ..holders import stock_holders as holders_payload
from ..market.analytics import company_irregular_years
from ..market.chart_fund import adjust_per_share, fund_steps
from ..market.forecasts import Withdrawn, forecast_points, latest_forecast
from ..market.reported import latest_book_value
from ..market.withdrawals import withdrawn_items
from ..models import (
    DIVIDEND_ITEM, DailyPrice, EarningsDatePub, Statement, Stock, TdnetPdfDocument, XbrlDocument, XbrlFiling, XbrlGeoStatus,
    XbrlMajorCustomerStatus, XbrlSegment,
)
from ..point_in_time import visible, visible_sql
from ..response_cache import ResponseCache
from ..xbrl.customers import customer_table
from ..xbrl.documents import SANITIZE_VERSION, load_html, sanitize_html
from ..xbrl.regions import region_table
from ..xbrl.segments import segment_table
from ..xbrl.three_statements import DEFAULT_PERIODS, MAX_PERIODS, financial_table
from .earnings import NEWEST_IN_A_DAY
from .monthly._common import ApiError, _parse_as_of, _parse_code
from .shape import Shape, one_of

router = APIRouter()

FILINGS_LIMIT = 200
DOC_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
    "frame-ancestors 'self'; sandbox allow-same-origin"
)
PDF_SOURCE = "IR BANK（TDnet）"
_QUARTER_TITLE = re.compile(r"第\s*[1-3１-３]\s*四半期|中間")


FilingSource = one_of(XbrlFiling.source)
FilingDocType = one_of(XbrlFiling.doc_type)
FilingPeriodType = one_of(XbrlFiling.period_type)
AccountingStandard = one_of(XbrlFiling.accounting_standard)
FilingDocumentPart = one_of(XbrlDocument.part)
SegmentPeriodType = one_of(XbrlSegment.period_type)
GeoStatus = one_of(XbrlGeoStatus.status)
CustomerStatus = one_of(XbrlMajorCustomerStatus.status)


class StockQuote(Shape):
    date: str
    close: float
    change: float | None
    change_pct: float | None
    market_cap: float | None


class StockNextEarnings(Shape):
    date: str | None
    fq: str | None


class StockMetrics(Shape):
    per: float | None
    pbr: float | None
    dividend_yield: float | None
    roe: float | None
    equity_ratio: float | None


class StockOverview(Shape):
    code: str
    name: str | None
    market: str | None
    sector33: str | None
    quote: StockQuote | None
    next_earnings: StockNextEarnings | None
    metrics: StockMetrics


class StockHolderPoint(Shape):
    date: str | None
    ratio: float | None


class StockLargeHolder(Shape):
    filer_edinet_code: str | None
    filer_name: str | None
    holding_ratio: float | None
    holding_ratio_prev: float | None
    obligation_date: str | None
    file_date: str
    purpose: str | None
    history: list[StockHolderPoint]


class StockBuybackResolution(Shape):
    resolution_date: str | None
    acquire_to: str
    limit_shares: int | None
    cumulative_shares: int | None
    progress_shares: float | None


class StockTreasury(Shape):
    report_month: str | None
    issued_shares: int | None
    treasury_shares: int | None
    treasury_ratio: float | None
    active: list[StockBuybackResolution]


class StockHolders(Shape):
    code: str
    large_holders: list[StockLargeHolder]
    treasury: StockTreasury | None


class StockFinancialPeriod(Shape):
    period_end: str
    label: str
    period_type: FilingPeriodType | None
    source: FilingSource
    source_label: Literal["有報", "XBRL", "PDF"]
    doc_id: str
    submitted_at: str | None
    accounting_standard: AccountingStandard | None
    consolidated: bool
    mixed_quarter: bool
    irregular: bool


class StockFinancialHead(Shape):
    key: str
    name: str


class StockFinancialCell(Shape):
    value: float
    source: FilingSource
    elements: list[str] | None = None
    quarter: float | None = None


class StockFinancialRow(Shape):
    key: str
    label: str
    unit: Literal["money", "per_share"]
    role: Literal["item", "subtotal", "total", "grand"]
    kind: Literal["pick", "rest"]
    elements: list[str]
    heads: list[StockFinancialHead]
    cells: list[StockFinancialCell | None]


StockFinancialSummary = Literal["general", "ifrs", "financial", "bank", "plain", "full"]


class StockFinancialTable(Shape):
    consolidated: bool | None
    basis: Literal["連結", "個別", "連結・個別"]
    accounting_standards: list[AccountingStandard]
    periods: list[StockFinancialPeriod]
    summary: StockFinancialSummary
    rows: list[StockFinancialRow]


class StockFinancialEmpty(Shape):
    reason: Literal["no_material"]
    message: str
    other_basis_available: bool


class StockFinancialSeries(Shape):
    net_sales: list[float | None] | None = None
    gross_profit: list[float | None] | None = None
    operating_income: list[float | None] | None = None
    ordinary_income: list[float | None] | None = None
    net_income: list[float | None] | None = None
    current_assets: list[float | None] | None = None
    noncurrent_assets: list[float | None] | None = None
    total_assets: list[float | None] | None = None
    current_liabilities: list[float | None] | None = None
    noncurrent_liabilities: list[float | None] | None = None
    total_liabilities: list[float | None] | None = None
    net_assets: list[float | None] | None = None
    operating_cf: list[float | None] | None = None
    investing_cf: list[float | None] | None = None
    financing_cf: list[float | None] | None = None
    cash_end: list[float | None] | None = None


class StockFinancialQuarter(Shape):
    net_sales: list[float | None]
    gross_profit: list[float | None]
    operating_income: list[float | None]
    ordinary_income: list[float | None]
    net_income: list[float | None]


class StockFinancialChart(Shape):
    series: StockFinancialSeries
    quarter: StockFinancialQuarter | None = None


class StockFinancials(Shape):
    code: str
    name: str | None
    statement: Literal["BS", "PL", "CF"]
    cumulative: bool
    unit: Literal["JPY"]
    consolidated: bool | None
    basis: Literal["連結", "個別", "連結・個別"]
    accounting_standards: list[AccountingStandard]
    periods: list[StockFinancialPeriod]
    summary: StockFinancialSummary
    rows: list[StockFinancialRow]
    earlier: list[StockFinancialTable]
    empty: None
    chart: StockFinancialChart


class StockFinancialsNone(Shape):
    code: str
    name: str | None
    statement: Literal["BS", "PL", "CF"]
    cumulative: bool
    unit: Literal["JPY"]
    consolidated: bool
    basis: Literal["連結", "個別"]
    accounting_standards: list[AccountingStandard]
    periods: list[StockFinancialPeriod]
    rows: list[StockFinancialRow]
    summary: None
    earlier: list[StockFinancialTable]
    empty: StockFinancialEmpty
    chart: StockFinancialChart


class StockSegmentItemLabels(Shape):
    seg_net_sales: str | None = None
    seg_external_sales: str | None = None
    seg_profit: str | None = None
    seg_assets: str | None = None


class StockSegmentPeriod(Shape):
    period_start: str
    period_end: str
    label: str
    period_type: SegmentPeriodType
    source: FilingSource
    source_label: Literal["有報", "半期報", "四半期報", "短信"]
    doc_id: str
    submitted_at: str | None
    accounting_standard: AccountingStandard | None
    irregular: bool


class StockSegmentValues(Shape):
    seg_net_sales: list[float | None] | None = None
    seg_external_sales: list[float | None] | None = None
    seg_profit: list[float | None] | None = None
    seg_assets: list[float | None] | None = None


class StockSegmentYoy(Shape):
    seg_net_sales: list[float | None] | None = None
    seg_profit: list[float | None] | None = None


class StockSegment(Shape):
    key: str
    label: str
    kind: Literal["bottom", "segment"]
    values: StockSegmentValues
    margin: list[float | None]
    yoy: StockSegmentYoy
    roa: list[float | None]


class StockSegments(Shape):
    code: str
    name: str | None
    view: Literal["annual", "quarterly"]
    consolidated: bool
    other_view_available: bool
    item_labels: StockSegmentItemLabels
    periods: list[StockSegmentPeriod]
    segments: list[StockSegment]


class StockRegionPeriod(Shape):
    period_start: str | None
    period_end: str
    label: str
    period_type: FilingPeriodType
    status: GeoStatus
    source_label: Literal["有報"]
    doc_id: str
    submitted_at: str | None
    accounting_standard: AccountingStandard | None
    irregular: bool


class StockRegion(Shape):
    key: str
    label: str
    is_domestic: bool | None
    kind: Literal["region", "subtotal"]
    values: list[int | None]
    share: list[float | None]
    yoy: list[float | None]


class StockRegionOverseas(Shape):
    values: list[int | None]
    share: list[float | None]


class StockRegionTotal(Shape):
    values: list[int | None]


class StockRegions(Shape):
    code: str
    name: str | None
    consolidated: bool
    periods: list[StockRegionPeriod]
    regions: list[StockRegion]
    overseas: StockRegionOverseas
    total: StockRegionTotal


class StockCustomerPeriod(Shape):
    period_start: str | None
    period_end: str
    label: str
    period_type: FilingPeriodType
    status: CustomerStatus
    reason: str | None
    sales: int | None
    unit_guessed: bool
    source_label: Literal["有報"]
    doc_id: str
    submitted_at: str | None
    accounting_standard: AccountingStandard | None
    irregular: bool


class StockCustomer(Shape):
    key: str
    name: str
    segment: str | None
    values: list[int | None]
    share: list[float | None]


class StockCustomers(Shape):
    code: str
    name: str | None
    consolidated: bool
    periods: list[StockCustomerPeriod]
    customers: list[StockCustomer]


class StockFilingDocument(Shape):
    seq: int
    part: FilingDocumentPart
    file_name: str
    url: str


class StockFilingXbrl(Shape):
    id: int
    doc_id: str
    source: Literal["xbrl"]
    submitted_at: str | None
    title: str | None
    doc_type: FilingDocType
    period_type: FilingPeriodType | None
    is_amendment: bool
    documents: list[StockFilingDocument]


class StockFilingPdfDocument(Shape):
    seq: Literal[0]
    part: Literal["pdf"]
    pages: int | None
    url: str


class StockFilingPdf(Shape):
    id: None
    source: Literal["pdf"]
    disclosure_no: str
    submitted_at: str | None
    title: str | None
    doc_type: Literal["other", "quarterly", "annual"]
    period_type: None
    is_amendment: bool
    attribution: Literal["IR BANK（TDnet）"]
    documents: list[StockFilingPdfDocument]


class StockFilings(Shape):
    code: str
    name: str | None
    market: str | None
    sector33: str | None
    filings: list[Annotated[StockFilingXbrl | StockFilingPdf, Field(discriminator="source")]]


def _pdf_doc_type(title: str | None) -> str:
    t = title or ""
    if "決算短信" not in t and "Financial" not in t:
        return "other"
    return "quarterly" if _QUARTER_TITLE.search(t) else "annual"


def _doc_headers(sha: str) -> dict[str, str]:
    return {
        "ETag": f'"{sha}.s{SANITIZE_VERSION}"',
        "Cache-Control": "private, no-cache",
        "Content-Security-Policy": DOC_CSP,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def _num(raw: dict, key: str) -> float | None:
    v = raw.get(key)
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _statements_newest_first(db: Session, code5: str) -> list[tuple[Statement, dict]]:
    rows = (
        db.query(Statement)
        .filter(Statement.code == code5)
        .order_by(Statement.disclosed_date.desc(), *NEWEST_IN_A_DAY)
        .all()
    )
    out = []
    for s in rows:
        try:
            raw = json.loads(s.raw_json) if s.raw_json else {}
        except ValueError:
            raw = {}
        out.append((s, raw))
    return out


def _is_actual(s: Statement) -> bool:
    return "FinancialStatements" in (s.type_of_document or "")


def _is_fy_actual(s: Statement) -> bool:
    return _is_actual(s) and (s.type_of_document or "").startswith("FY")


def _latest_with_date(stmts: list[tuple[Statement, dict]], key: str,
                      *, fy_only: bool = False) -> tuple[float | None, date | None]:
    for s, raw in stmts:
        if not _is_actual(s) or (fy_only and not _is_fy_actual(s)):
            continue
        v = _num(raw, key)
        if v is not None:
            return v, s.disclosed_date
    return None, None


def _latest(stmts: list[tuple[Statement, dict]], key: str, *, fy_only: bool = False) -> float | None:
    return _latest_with_date(stmts, key, fy_only=fy_only)[0]


def _per_share_now(value: float | None, disclosed: date | None, days: list[date],
                   factors: list[float]) -> float | None:
    if value is None or disclosed is None:
        return value
    return adjust_per_share(value, disclosed, days, factors, None)


def _dividend_forecast(stmts: list[Statement], days: list[date], factors: list[float],
                       withdrawn: Withdrawn = withdrawn_items) -> float | None:
    div = latest_forecast(forecast_points(stmts, withdrawn), DIVIDEND_ITEM)
    return _per_share_now(div.value, div.disclosed_date, days, factors)


def _forward_eps(stmts: list[Statement], days: list[date], factors: list[float],
                 withdrawn: Withdrawn = withdrawn_items) -> float | None:
    steps = fund_steps(stmts, days, factors, withdrawn)["eps"]
    return steps[-1] if steps else None


def _ratio(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b else None


def _quote(db: Session, code5: str) -> dict | None:
    rows = (
        db.query(DailyPrice)
        .filter(DailyPrice.code == code5, DailyPrice.close.isnot(None))
        .order_by(DailyPrice.date.desc())
        .limit(2)
        .all()
    )
    if not rows:
        return None
    cur = rows[0]
    change = change_pct = None
    if len(rows) == 2:
        prev = rows[1]
        if cur.adj_close and prev.adj_close:
            change_pct = cur.adj_close / prev.adj_close - 1
            change = round(cur.close - cur.close / (1 + change_pct), 4)
        elif prev.close:
            change = cur.close - prev.close
            change_pct = change / prev.close
    return {
        "date": cur.date.isoformat(),
        "close": cur.close,
        "change": change,
        "change_pct": change_pct,
        "market_cap": cur.market_cap,
    }


def _next_earnings(db: Session, code5: str, today: date) -> dict | None:
    latest: dict[str, EarningsDatePub] = {}
    for r in db.query(EarningsDatePub).filter(EarningsDatePub.code == code5).all():
        cur = latest.get(r.fq_name)
        if cur is None or r.pub_date > cur.pub_date:
            latest[r.fq_name] = r
    if not latest:
        return None
    upcoming = sorted((r.sch_date, r.fq_name) for r in latest.values() if r.sch_date and r.sch_date >= today)
    if upcoming:
        d, fq = upcoming[0]
        return {"date": d.isoformat(), "fq": fq}
    if any(r.sch_date is None for r in latest.values()):
        return {"date": None, "fq": None}
    return None


@router.get("/stock/{code}/overview", response_model=StockOverview, response_model_exclude_unset=True)
def stock_overview(code: str, today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                   db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    stock = db.get(Stock, code5)
    if stock is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    quote = _quote(db, code5)
    stmts = _statements_newest_first(db, code5)
    close = quote["close"] if quote else None
    px = db.query(DailyPrice.date, DailyPrice.adj_factor).filter(DailyPrice.code == code5).order_by(DailyPrice.date).all()
    days, factors = [r[0] for r in px], [r[1] for r in px]
    rows = [s for s, _ in stmts]
    eps = _forward_eps(rows, days, factors)
    div = _dividend_forecast(rows, days, factors)
    book = latest_book_value(rows)
    bps = _per_share_now(book.value, book.disclosed_date, days, factors)
    metrics = {
        "per": _ratio(close, eps) if eps and eps > 0 else None,
        "pbr": _ratio(close, bps) if bps and bps > 0 else None,
        "dividend_yield": _ratio(div, close),
        "roe": _latest(stmts, "ROE", fy_only=True),
        "equity_ratio": _latest(stmts, "EqAR"),
    }
    day = date.fromisoformat(today) if today else date.today()
    return {
        "code": stock.code,
        "name": stock.name,
        "market": stock.market,
        "sector33": stock.sector33,
        "quote": quote,
        "next_earnings": _next_earnings(db, code5, day),
        "metrics": metrics,
    }


@router.get("/stock/{code}/holders", response_model=StockHolders, response_model_exclude_unset=True)
def stock_holders(code: str, today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                  db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    stock = db.get(Stock, code5)
    if stock is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    day = date.fromisoformat(today) if today else date.today()
    return holders_payload(db, code5, today=day)


_financials_cache = ResponseCache(max_entries=256)


@router.get("/stock/{code}/financials", response_model=StockFinancials | StockFinancialsNone,
            response_model_exclude_unset=True)
def stock_financials(request: Request, code: str, statement: str = Query("BS", pattern=r"^(BS|PL|CF)$"),
                     periods: int = Query(DEFAULT_PERIODS, ge=1, le=MAX_PERIODS),
                     consolidated: str = Query("auto", pattern=r"^(auto|true|false)$"),
                     detail: str = Query("summary", pattern=r"^(summary|full)$"),
                     as_of: str | None = None,
                     db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)

    def build() -> bytes:
        stock = db.get(Stock, code5)
        if stock is None:
            raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
        basis = None if consolidated == "auto" else consolidated == "true"
        table = financial_table(db, code5, statement=statement, periods=periods, consolidated=basis, as_of=cut,
                                detail=detail)
        odd = company_irregular_years(db, code5, as_of=cut)
        for t in (table, *table["earlier"]):
            t["periods"] = [{**p, "irregular": any(start <= date.fromisoformat(p["period_end"]) <= end for start, end in odd)}
                            for p in t["periods"]]
        return JSONResponse(jsonable_encoder({"code": stock.code, "name": stock.name, **table})).body

    return _financials_cache.response(request, (code5, statement, periods, consolidated, detail, cut), build)


@router.get("/stock/{code}/segments", response_model=StockSegments, response_model_exclude_unset=True)
def stock_segments(code: str, view: str = Query("annual", pattern=r"^(annual|quarterly)$"),
                   periods: int = Query(DEFAULT_PERIODS, ge=1, le=MAX_PERIODS),
                   as_of: str | None = None,
                   db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)
    if db.get(Stock, code5) is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    return _with_irregular(db, segment_table(db, code5, view, periods, as_of=cut), as_of=cut)


@router.get("/stock/{code}/regions", response_model=StockRegions, response_model_exclude_unset=True)
def stock_regions(code: str, periods: int = Query(DEFAULT_PERIODS, ge=1, le=MAX_PERIODS),
                  db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    if db.get(Stock, code5) is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    return _with_irregular(db, region_table(db, code5, periods))


@router.get("/stock/{code}/customers", response_model=StockCustomers, response_model_exclude_unset=True)
def stock_customers(code: str, periods: int = Query(DEFAULT_PERIODS, ge=1, le=MAX_PERIODS),
                    db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    if db.get(Stock, code5) is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    return _with_irregular(db, customer_table(db, code5, periods))


def _with_irregular(db: Session, table: dict, as_of: datetime | None = None) -> dict:
    odd = company_irregular_years(db, table["code"], as_of=as_of)
    table["periods"] = [{**p, "irregular": any(start <= date.fromisoformat(p["period_end"]) <= end for start, end in odd)}
                        for p in table["periods"]]
    return table


@router.get("/stock/{code}/filings", response_model=StockFilings, response_model_exclude_unset=True)
def stock_filings(code: str, as_of: str | None = None, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)
    stock = db.get(Stock, code5)
    if stock is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    q = db.query(XbrlFiling).filter(XbrlFiling.code == code5, XbrlFiling.source == "tdnet")
    if cut is not None:
        q = q.filter(visible_sql(XbrlFiling.submitted_at, cut))
    filings = (
        q.order_by(XbrlFiling.submitted_at.desc(), XbrlFiling.id.desc())
        .limit(FILINGS_LIMIT)
        .all()
    )
    parts: dict[int, list[dict]] = {}
    if filings:
        rows = (
            db.query(XbrlDocument.filing_id, XbrlDocument.seq, XbrlDocument.part, XbrlDocument.file_name)
            .filter(XbrlDocument.filing_id.in_([f.id for f in filings]))
            .order_by(XbrlDocument.filing_id, XbrlDocument.seq)
            .all()
        )
        for fid, seq, part, name in rows:
            parts.setdefault(fid, []).append({"seq": seq, "part": part, "file_name": name})
    out = [
        {
            "id": f.id,
            "doc_id": f.doc_id,
            "source": "xbrl",
            "submitted_at": f.submitted_at.isoformat(sep=" ", timespec="minutes") if f.submitted_at else None,
            "title": f.title,
            "doc_type": f.doc_type,
            "period_type": f.period_type,
            "is_amendment": bool(f.is_amendment),
            "documents": [
                {**d, "url": f"/api/stock/filings/{f.id}/documents/{d['seq']}"} for d in parts.get(f.id, [])
            ],
        }
        for f in filings
    ]
    have_html = {f.disclosure_no for f in filings if parts.get(f.id)}
    pdfs = (
        db.query(
            TdnetPdfDocument.disclosure_no, TdnetPdfDocument.disclosed_date, TdnetPdfDocument.disclosed_time,
            TdnetPdfDocument.title, TdnetPdfDocument.pages,
        )
        .filter(TdnetPdfDocument.code == code5, TdnetPdfDocument.status == "ok")
        .all()
    )
    for no, day, tm, title, pages in pdfs:
        if no in have_html or not visible(cut, day, tm):
            continue
        at = f"{day.isoformat()} {(tm or '')[:5]}".strip() if day else None
        out.append({
            "id": None,
            "source": "pdf",
            "disclosure_no": no,
            "submitted_at": at,
            "title": title,
            "doc_type": _pdf_doc_type(title),
            "period_type": None,
            "is_amendment": "訂正" in (title or ""),
            "attribution": PDF_SOURCE,
            "documents": [{"seq": 0, "part": "pdf", "pages": pages, "url": f"/api/stock/pdf/{no}"}],
        })
    out.sort(key=lambda x: x["submitted_at"] or "", reverse=True)
    return {
        "code": stock.code,
        "name": stock.name,
        "market": stock.market,
        "sector33": stock.sector33,
        "filings": out[:FILINGS_LIMIT],
    }


@router.get("/stock/filings/{filing_id}/documents/{seq}", response_class=HTMLResponse)
def stock_document(filing_id: int, seq: int, request: Request, as_of: str | None = None,
                   db: Session = Depends(get_session)):
    cut = _parse_as_of(as_of)
    doc = db.get(XbrlDocument, (filing_id, seq))
    if doc is None or (cut is not None and not visible(cut, db.get(XbrlFiling, filing_id).submitted_at)):
        raise ApiError(404, "NOT_FOUND", "原文がありません。")
    headers = _doc_headers(doc.sha256)
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return HTMLResponse(sanitize_html(load_html(doc)), headers=headers)


@router.get("/stock/pdf/{disclosure_no}", response_class=HTMLResponse)
def stock_pdf_document(disclosure_no: str, request: Request, as_of: str | None = None,
                       db: Session = Depends(get_session)):
    """IR BANK の PDF から変換した原文（tools/tdnet_pdf）。中身は変換器が作った SVG。"""
    cut = _parse_as_of(as_of)
    doc = db.get(TdnetPdfDocument, disclosure_no)
    if doc is None or doc.status != "ok" or doc.html_gz is None or not visible(cut, doc.disclosed_date, doc.disclosed_time):
        raise ApiError(404, "NOT_FOUND", "原文がありません。")
    headers = _doc_headers(doc.sha256)
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return HTMLResponse(sanitize_html(gzip.decompress(doc.html_gz).decode("utf-8")), headers=headers)
