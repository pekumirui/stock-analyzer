from __future__ import annotations

import gzip
from dataclasses import asdict
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from ..db import get_session
from ..holders import stock_holders as holders_payload
from ..market.analytics import company_irregular_years, is_actual
from ..market.margin import (alerts_on, balances_on, fee_per_day, lending_fees_on, margin_types_on, newest_balance,
                             short_reports_on)
from ..market.valuation import valuation
from ..models import (
    DailyPrice, EarningsDatePub, Statement, Stock, TdnetPdfDocument, XbrlDocument, XbrlFiling, XbrlGeoStatus,
    XbrlMajorCustomerStatus, XbrlSegment,
)
from ..point_in_time import visible
from ..response_cache import ResponseCache
from ..xbrl.customers import customer_table
from ..xbrl.documents import SANITIZE_VERSION, load_html, sanitize_html
from ..xbrl.regions import region_table
from ..xbrl.segments import segment_table
from ..xbrl.three_statements import DEFAULT_PERIODS, MAX_PERIODS, financial_table
from .monthly._common import ApiError, _parse_as_of, _parse_code
from .shape import Shape, one_of

router = APIRouter()

DOC_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
    "frame-ancestors 'self'; sandbox allow-same-origin"
)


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


class StockMarginAlert(Shape):
    app_date: str
    pub_date: str
    reg_class: str
    restricted: bool
    daily_publication: bool
    monitoring: bool
    restricted_by_jsf: bool
    precaution_by_jsf: bool
    unclear_or_sec_on_alert: bool


class StockMarginBalance(Shape):
    app_date: str
    pub_date: str | None
    short_vol: float | None
    long_vol: float | None
    short_std_vol: float | None
    short_neg_vol: float | None
    long_std_vol: float | None
    long_neg_vol: float | None
    ratio: float | None


class StockShortReport(Shape):
    calc_date: str
    disc_date: str
    seller: str | None
    client: str | None
    fund: str | None
    ratio: float
    shares: float | None


class StockLendingFee(Shape):
    per_day: float
    max_per_day: float


class StockMargin(Shape):
    margin_type: str | None
    alerts_date: str | None
    alert: StockMarginAlert | None
    balance: StockMarginBalance | None
    short_reports: list[StockShortReport]
    lending_fees_date: str | None
    lending_fee: StockLendingFee | None


class StockOverview(Shape):
    code: str
    name: str | None
    market: str | None
    sector33: str | None
    quote: StockQuote | None
    next_earnings: StockNextEarnings | None
    metrics: StockMetrics
    margin: StockMargin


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


class MajorHolderFiling(Shape):
    doc_id: str
    doc_type: Literal["annual", "semiannual", "quarterly"]
    is_amendment: bool
    as_of: str | None
    submitted_date: str
    recorded: bool


class MajorHolderPosition(Shape):
    rank: int
    name: str
    shares_held: int | None
    ratio: float | None


class MajorHolder(MajorHolderPosition):
    previous: MajorHolderPosition | None
    name_repeated: bool


class ShareSplit(Shape):
    ex_date: str
    adj_factor: float


class MajorShareholders(Shape):
    latest: MajorHolderFiling | None
    newer_unrecorded: list[MajorHolderFiling]
    previous: MajorHolderFiling | None
    holders: list[MajorHolder]
    dropped: list[MajorHolderPosition]
    splits: list[ShareSplit]


class StockHolders(Shape):
    code: str
    large_holders: list[StockLargeHolder]
    major_shareholders: MajorShareholders | None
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
    restated_by: str | None
    irregular: bool


class StockSegmentValues(Shape):
    seg_net_sales: list[float | None] | None = None
    seg_external_sales: list[float | None] | None = None
    seg_profit: list[float | None] | None = None
    seg_assets: list[float | None] | None = None


class StockSegmentYoy(Shape):
    seg_net_sales: list[float | None] | None = None
    seg_external_sales: list[float | None] | None = None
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


def _doc_headers(sha: str) -> dict[str, str]:
    return {
        "ETag": f'"{sha}.s{SANITIZE_VERSION}"',
        "Cache-Control": "private, no-cache",
        "Content-Security-Policy": DOC_CSP,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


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


def _reported_since(pub: EarningsDatePub, stmts: list[Statement]) -> bool:
    reports = [s for s in stmts if is_actual(s) and s.type_of_period == pub.fq_name and s.fiscal_year_end]
    known = max((s.fiscal_year_end for s in reports if s.disclosed_date < pub.pub_date), default=date.min)
    return any(s.disclosed_date >= pub.pub_date and s.fiscal_year_end > known for s in reports)


def _next_earnings(db: Session, code5: str, today: date, stmts: list[Statement]) -> dict | None:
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
    if any(r.sch_date is None and not _reported_since(r, stmts) for r in latest.values()):
        return {"date": None, "fq": None}
    return None


def _margin(db: Session, code5: str, day: date) -> dict:
    alerts = alerts_on(db, day)
    alert = alerts.get(code5)
    balance = newest_balance(balances_on(db, day, code5).get(code5), alert)
    lending_date, fees = lending_fees_on(db, day, code5)
    fee = fees.get(code5)
    flags = ("restricted", "daily_publication", "monitoring", "restricted_by_jsf", "precaution_by_jsf",
             "unclear_or_sec_on_alert")
    return {
        "margin_type": margin_types_on(db, day, code5).get(code5),
        "alerts_date": next((a.app_date.isoformat() for a in alerts.values()), None),
        "alert": alert and {"app_date": alert.app_date.isoformat(), "pub_date": alert.pub_date.isoformat(),
                            "reg_class": alert.reg_class, **{f: bool(getattr(alert, f)) for f in flags}},
        "balance": balance and {**asdict(balance), "app_date": balance.app_date.isoformat(),
                                "pub_date": balance.pub_date and balance.pub_date.isoformat(), "ratio": balance.ratio},
        "short_reports": [{"calc_date": r.calc_date.isoformat(), "disc_date": r.disc_date.isoformat(), "seller": r.seller,
                           "client": r.client, "fund": r.fund, "ratio": r.ratio, "shares": r.shares}
                          for r in short_reports_on(db, code5, day)],
        "lending_fees_date": lending_date and lending_date.isoformat(),
        "lending_fee": fee and {"per_day": fee_per_day(fee), "max_per_day": fee.max_fee},
    }


@router.get("/stock/{code}/overview", response_model=StockOverview, response_model_exclude_unset=True)
def stock_overview(code: str, today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                   db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    stock = db.get(Stock, code5)
    if stock is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    quote = _quote(db, code5)
    stmts = db.query(Statement).filter(Statement.code == code5).all()
    close = quote["close"] if quote else None
    px = db.query(DailyPrice.date, DailyPrice.adj_factor).filter(DailyPrice.code == code5).order_by(DailyPrice.date).all()
    v = valuation(stmts, [r[0] for r in px], [r[1] for r in px], close)
    metrics = {"per": v.per, "pbr": v.pbr, "dividend_yield": v.dividend_yield, "roe": v.roe, "equity_ratio": v.equity_ratio}
    day = date.fromisoformat(today) if today else date.today()
    return {
        "code": stock.code,
        "name": stock.name,
        "market": stock.market,
        "sector33": stock.sector33,
        "quote": quote,
        "next_earnings": _next_earnings(db, code5, day, stmts),
        "metrics": metrics,
        "margin": _margin(db, code5, day),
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
