from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from ..config import EARNINGS_PARAMS as EP, EARNINGS_EXCLUDE_PRODUCT_CATEGORIES
from ..db import get_session
from ..models import Stock, Statement, XbrlFiling
from ..market.analytics import (FOREIGN_UNKNOWN, ORDER, METRIC_KEYS, PL_KEYS, quarter_summary, is_actual, period_label,
                        disclosure_state, earnings_detail as build_earnings_detail, prefetch_list_history)
from ..market.earnings_schedule import ActualMonth, Announced, DayKind, FQName, day_payload, month_payload, reported_quarters
from ..market.pts import latest_by_code as pts_by_code
from ..point_in_time import visible
from ..market.revisions import (RevisionMark, RevisionScope, forecast_change, jquants_points, revision_histories,
                                revision_progress, revision_scope)
from ..response_cache import ResponseCache
from ..revisions import revision_rows
from ..xbrl.revisions import xbrl_points
from .monthly._common import _parse_as_of
from .shape import Shape, one_of


router = APIRouter()


class EarningsMetrics(Shape):
    net_sales: float | None
    gross_profit: float | None
    operating_profit: float | None
    ordinary_profit: float | None
    profit: float | None
    eps: float | None


class EarningsForecastFy(Shape):
    net_sales: float | None
    gross_profit: None
    operating_profit: float | None
    ordinary_profit: float | None
    profit: float | None
    eps: float | None


class EarningsCumulativeValues(Shape):
    net_sales: float | None
    gross_profit: float | None = None
    operating_profit: float | None
    ordinary_profit: float | None
    profit: float | None
    eps: float | None


class EarningsForecastValues(Shape):
    net_sales: float | None
    operating_profit: float | None
    ordinary_profit: float | None
    profit: float | None
    eps: float | None


class EarningsForecastBounds(Shape):
    net_sales: tuple[float, float] = None
    operating_profit: tuple[float, float] = None
    ordinary_profit: tuple[float, float] = None
    profit: tuple[float, float] = None
    eps: tuple[float, float] = None


class EarningsProgressPct(Shape):
    net_sales: float | None
    operating_profit: float | None
    ordinary_profit: float | None
    profit: float | None
    eps: float | None


class EarningsGrowthCell(Shape):
    pct: float | None
    state: Literal["up", "down", "turn_loss", "turn_profit", "loss", "na"]


class EarningsGrowth(Shape):
    net_sales: EarningsGrowthCell
    gross_profit: EarningsGrowthCell
    operating_profit: EarningsGrowthCell
    ordinary_profit: EarningsGrowthCell
    profit: EarningsGrowthCell
    eps: EarningsGrowthCell


class EarningsRevisionCell(Shape):
    pct: float | None
    state: Literal["up", "down", "flat", "turn_loss", "turn_profit", "loss", "na"]


class EarningsRevisionGrowth(Shape):
    net_sales: EarningsRevisionCell
    operating_profit: EarningsRevisionCell
    ordinary_profit: EarningsRevisionCell
    profit: EarningsRevisionCell
    eps: EarningsRevisionCell


class EarningsForecastRevision(Shape):
    direction: Literal["up", "down"]
    pct: float


class EarningsListProgress(Shape):
    cur: EarningsProgressPct
    prev: EarningsProgressPct | None


class EarningsPts(Shape):
    price: float | None
    chg_pct: float | None
    base_close: float | None
    as_of: str | None


class EarningsDayActual(Shape):
    restated: bool
    forecast_revision: EarningsForecastRevision | None
    disclosure_no: str
    code: str
    name: str | None
    disclosed_time: str | None
    period: str | None
    fiscal_year_end: str | None
    fy_label: str
    qoq: EarningsGrowth | None
    yoy: EarningsGrowth | None
    single: EarningsMetrics | None
    cumulative: EarningsMetrics
    forecast_fy: EarningsForecastFy
    progress: EarningsListProgress | None
    sector33: str | None
    pts: EarningsPts | None


class EarningsDayRevision(Shape):
    scope: RevisionScope
    mark: RevisionMark
    disclosure_no: str
    code: str
    name: str | None
    disclosed_time: str | None
    fiscal_year_end: str
    fy_label: str
    values: EarningsForecastValues
    bounds: EarningsForecastBounds = None
    growth: EarningsRevisionGrowth | None
    op_pct: float | None
    progress: EarningsListProgress | None
    sector33: str | None
    pts: EarningsPts | None


class EarningsLatest(Shape):
    disclosure_no: str
    period: str | None
    fiscal_year_end: str | None
    fy_label: str
    qoq: EarningsGrowth | None
    yoy: EarningsGrowth | None
    single: EarningsMetrics | None
    cumulative: EarningsMetrics
    forecast_fy: EarningsForecastFy
    progress: EarningsListProgress | None


class EarningsSchedulePeriod(Shape):
    fq: Literal[tuple(fq.value for fq in FQName)]
    fye: str
    label: str


class EarningsDayScheduled(Shape):
    code: str
    name: str
    periods: list[EarningsSchedulePeriod]
    sector33: str | None
    latest: EarningsLatest | None
    pts: EarningsPts | None


class EarningsDay(Shape):
    kind: DayKind
    actuals: list[EarningsDayActual]
    revisions: list[EarningsDayRevision]
    scheduled: list[EarningsDayScheduled]
    ready: Literal[False] = None


class EarningsCalendarDay(Shape):
    kind: DayKind
    n: int
    pending: int = None


EarningsAccountingStandard = one_of(XbrlFiling.accounting_standard) | Literal[FOREIGN_UNKNOWN] | None


class EarningsProgressRow(Shape):
    label: str
    range: str
    kind: Literal["actual", "actual_current"]
    fiscal_year_end: str
    period: Literal["1Q", "2Q", "3Q"]
    disclosed_date: str
    accounting_standard: None
    irregular: Literal[False]
    values: EarningsMetrics
    growth: None
    base: EarningsMetrics | None
    base_bounds: EarningsForecastBounds = None
    progress: EarningsProgressPct | None


class EarningsCumulativeRow(Shape):
    label: str
    range: str
    kind: Literal["actual", "actual_current", "forecast_h", "forecast_fy", "actual_fy_prev"]
    fiscal_year_end: str
    period: str | None
    disclosed_date: str
    accounting_standard: EarningsAccountingStandard
    irregular: bool
    values: EarningsCumulativeValues
    bounds: EarningsForecastBounds = None
    growth: EarningsGrowth | None


class EarningsQuarterlyRow(Shape):
    label: str
    range: str
    kind: Literal["single"]
    fiscal_year_end: str
    period: Literal[tuple(ORDER)]
    disclosed_date: str
    accounting_standard: EarningsAccountingStandard
    irregular: bool
    consolidated: bool | None
    values: EarningsMetrics
    growth: EarningsGrowth | None


class EarningsDetailNotes(Shape):
    no_ordinary: bool
    single_unavailable: bool
    half_forecast: Literal["given", "unknown", "fy_only", "none"] | None


class EarningsRevisionRow(Shape):
    label: str
    range: str
    kind: Literal["forecast_withdrawn", "forecast_initial", "forecast", "forecast_revised", "actual_fy"]
    fiscal_year_end: str
    period: None
    disclosed_date: str
    values: EarningsForecastValues
    growth: EarningsRevisionGrowth | None


class EarningsDetail(Shape):
    code: str
    name: str | None
    disclosure_no: str
    disclosed_date: str
    disclosed_time: str | None
    period: str | None
    fiscal_year_end: str | None
    unit: Literal["yen"]
    metrics: list[Literal[METRIC_KEYS]]
    progress: list[EarningsProgressRow]
    label: str
    cumulative: list[EarningsCumulativeRow]
    quarterly: list[EarningsQuarterlyRow]
    notes: EarningsDetailNotes
    revisions: list[EarningsRevisionRow]
    revision_source: Literal["jquants", "xbrl"]

_ACTUAL_DOC = Statement.type_of_document.contains("FinancialStatements")


def _pd(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _not_duplicate(a):
    b = aliased(Statement)
    same_values = and_(*[getattr(b, k).is_not_distinct_from(getattr(a, k)) for k in PL_KEYS])
    return ~(select(1).where(
        b.code == a.code,
        b.fiscal_year_end.is_not_distinct_from(a.fiscal_year_end),
        b.type_of_period == a.type_of_period,
        b.type_of_document.contains("FinancialStatements"),
        or_(b.disclosed_date < a.disclosed_date,
            and_(b.disclosed_date == a.disclosed_date, b.disclosure_no < a.disclosure_no)),
        same_values).exists())


def _not_excluded_product(code_col):
    return ~code_col.in_(
        select(Stock.code).where(Stock.product_category.in_(EARNINGS_EXCLUDE_PRODUCT_CATEGORIES))
    )


def resolve_today(today: str | None) -> date:
    if today is None:
        return date.today()
    return _pd(today)


def actual_month_facts(db: Session, month: str, today: date) -> ActualMonth:
    a = aliased(Statement)
    first = _pd(f"{month}-01")
    after = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    rows = (db.query(a.disclosed_date, func.count(func.distinct(a.code)))
            .filter(a.disclosed_date >= first, a.disclosed_date < after,
                    a.type_of_document.contains("FinancialStatements"),
                    _not_duplicate(a),
                    _not_excluded_product(a.code))
            .group_by(a.disclosed_date).all())
    announced = announced_on(db, today) if today.strftime("%Y-%m") == month else frozenset()
    return ActualMonth({d: int(n) for d, n in rows}, announced)


def announced_on(db: Session, day: date) -> Announced:
    a = aliased(Statement)
    rows = (db.query(a.code, a.type_of_period, a.type_of_document)
            .filter(a.disclosed_date == day,
                    a.type_of_document.contains("FinancialStatements"),
                    _not_duplicate(a),
                    _not_excluded_product(a.code))
            .all())
    return frozenset((code, fq) for code, period, document in rows
                     for fq in reported_quarters(period, document))


def revision_marks_query(disclosure_nos):
    return (select(Statement.disclosure_no, Statement.withdrawn_forecasts)
            .where(Statement.disclosure_no.in_(disclosure_nos), Statement.withdrawn_forecasts.isnot(None)))


def attach_revision_marks(db: Session, hist_by_code: dict[str, list]) -> None:
    revisions = {s.disclosure_no: s for hist in hist_by_code.values() for s in hist if not is_actual(s)}
    if not revisions:
        return
    for no, items in db.execute(revision_marks_query(list(revisions))):
        revisions[no].withdrawn_forecasts = items


_LATEST_KEYS = (
    "disclosure_no", "period", "fiscal_year_end", "fy_label",
    "qoq", "yoy", "single", "cumulative", "forecast_fy", "progress",
)


def _list_row(db: Session, s, hist, code: str, name: str) -> dict:
    state = disclosure_state(hist, s)
    summary = quarter_summary(db, s, hist=hist)
    return {
        "restated": state == "restated",
        "forecast_revision": summary["forecast_revision"],
        "disclosure_no": s.disclosure_no,
        "code": code, "name": name,
        "disclosed_time": s.disclosed_time,
        "period": s.type_of_period,
        "fiscal_year_end": s.fiscal_year_end.isoformat() if s.fiscal_year_end else None,
        "fy_label": period_label(s.fiscal_year_end),
        "qoq": summary["qoq"],
        "yoy": summary["yoy"],
        "single": summary["single"],
        "cumulative": summary["cumulative"],
        "forecast_fy": summary["forecast_fy"],
        "progress": summary["progress"],
    }


NEWEST_IN_A_DAY = (Statement.fiscal_year_end.desc(),
                    case(ORDER, value=Statement.type_of_period, else_=0).desc(),
                    Statement.disclosed_time.desc(), Statement.disclosure_no.desc())


NEWEST_PERIOD = (Statement.period_end.desc(), Statement.fiscal_year_end.desc(),
                 case(ORDER, value=Statement.type_of_period, else_=0).desc(),
                 Statement.disclosed_date.desc(), Statement.disclosed_time.desc(), Statement.disclosure_no.desc())


def newest_report_key(s) -> tuple:
    return (s.period_end or date.min, s.fiscal_year_end or date.min, ORDER.get(s.type_of_period or "", 0),
            s.disclosed_date, s.disclosed_time or "", s.disclosure_no or "")


def _latest_statement(hist):
    reports = [s for s in hist if is_actual(s) and disclosure_state(hist, s) != "duplicate"]
    return max(reports, key=newest_report_key, default=None)


def latest_actuals(db: Session, codes, as_of: date) -> dict[str, dict]:
    if not codes:
        return {}
    hist_by_code = prefetch_list_history(db, codes, as_of)
    out: dict[str, dict] = {}
    for code, hist in hist_by_code.items():
        s = _latest_statement(hist)
        if s is None:
            continue
        row = _list_row(db, s, hist, code, code)
        out[code] = {k: row[k] for k in _LATEST_KEYS}
    return out


def attach_latest_actuals(db: Session, payload: dict, as_of: date) -> dict:
    scheduled = payload.get("scheduled") or []
    found = latest_actuals(db, [row["code"] for row in scheduled], as_of)
    for row in scheduled:
        row["latest"] = found.get(row["code"])
    return payload


def attach_pts(db: Session, payload: dict, day: date) -> dict:
    rows = [*payload["actuals"], *payload["revisions"], *payload["scheduled"]]
    found = pts_by_code(db, day, {r["code"] for r in rows})
    for r in rows:
        r["pts"] = found.get(r["code"])
    return payload


def earnings_rows(db: Session, day: date) -> list[dict]:
    codes = select(Statement.code).where(
        Statement.disclosed_date == day, _ACTUAL_DOC, _not_excluded_product(Statement.code))
    hist_by_code = prefetch_list_history(db, codes, day)
    attach_revision_marks(db, hist_by_code)
    names = dict(db.query(Stock.code, Stock.name).filter(Stock.code.in_(codes)).all())

    out = []
    for code, hist in hist_by_code.items():
        for s in hist:
            if s.disclosed_date != day or not is_actual(s):
                continue
            if disclosure_state(hist, s) == "duplicate":
                continue
            out.append(_list_row(db, s, hist, code, names.get(code, code)))
    out.sort(key=lambda r: (r["disclosed_time"] or "", r["code"]))
    return out


def _revision_row(hist: list, s, name: str) -> dict | None:
    change = forecast_change(hist, s)
    if change is None:
        return None
    return {
        "scope": change.scope,
        "mark": change.mark,
        "disclosure_no": s.disclosure_no,
        "code": s.code, "name": name,
        "disclosed_time": s.disclosed_time,
        "fiscal_year_end": change.fy_end.isoformat(),
        "fy_label": period_label(change.fy_end),
        "values": change.values,
        **({"bounds": change.bounds} if change.bounds else {}),
        "growth": change.growth,
        "op_pct": change.op_pct,
        "progress": revision_progress(hist, _latest_statement(hist), change),
    }


def solo_revision_rows(db: Session, day: date, reported: set[str]) -> list[dict]:
    filed = db.query(Statement).filter(Statement.disclosed_date == day,
                                       Statement.type_of_document == "EarnForecastRevision",
                                       _not_excluded_product(Statement.code)).all()
    codes = sorted({s.code for s in filed if s.code not in reported and revision_scope(s)})
    if not codes:
        return []
    names = dict(db.query(Stock.code, Stock.name).filter(Stock.code.in_(codes)).all())
    rows = [_revision_row(hist, s, names.get(code, code))
            for code, hist in revision_histories(db, codes, day).items() for s in hist if s.disclosed_date == day]
    return sorted((r for r in rows if r), key=lambda r: (r["disclosed_time"] or "", r["code"], r["disclosure_no"]))


@router.get("/earnings/calendar", response_model=dict[str, EarningsCalendarDay],
            response_model_exclude_unset=True)
def earnings_calendar(month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
                      today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                      db: Session = Depends(get_session)):
    today_d = resolve_today(today)
    return month_payload(db, month, today_d, actual_month_facts(db, month, today_d))


_day_cache = ResponseCache(max_entries=8)


@router.get("/earnings", response_model=EarningsDay, response_model_exclude_unset=True)
def earnings_by_date(request: Request, date_: str = Query(..., alias="date"),
                     today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                     db: Session = Depends(get_session)):
    day = _pd(date_)
    today_d = resolve_today(today)

    def build() -> bytes:
        announced = announced_on(db, day) if day == today_d else frozenset()
        actuals = earnings_rows(db, day)
        revisions = solo_revision_rows(db, day, {r["code"] for r in actuals})
        payload = day_payload(db, day, today_d, actuals, announced, revisions)
        payload = attach_pts(db, attach_latest_actuals(db, payload, day), day)
        return JSONResponse(payload).body

    return _day_cache.response(request, (day, today_d), build)


def _newest(q, as_of: datetime | None) -> Statement | None:
    if as_of is None:
        return q.first()
    return next((s for s in q if visible(as_of, s.disclosed_date, s.disclosed_time)), None)


@router.get("/earnings/detail/{code}", response_model=EarningsDetail,
            response_model_exclude_unset=True)
def earnings_detail(code: str, date_: str | None = Query(None, alias="date"),
                    disclosure_no: str | None = None,
                    rev_source: str | None = Query(None, pattern=r"^(jquants|xbrl)$"),
                    as_of: str | None = None,
                    history: Literal["recent", "all"] = "recent",
                    db: Session = Depends(get_session)):
    """累計テーブル・3か月決算テーブル・修正履歴。

    `history=all` で、累計・進捗率・3 か月を持っている全期間に広げる。

    修正履歴のデータ源は既定が `EARNINGS_PARAMS["revision_source"]`。`rev_source` で上書きする。

    同一銘柄が同じ日に複数開示する日があるため、一覧からは disclosure_no で一意に引く。
    省くと、決算期間の終わりの日がいちばん新しい短信を出し、後から出た過去の期の訂正も反映する。
    修正履歴は、その短信のあとに出た業績予想の修正まで並べる。
    修正の開示番号は、その開示日を `date` に渡したときと同じに読む。

    `as_of`（JST）を渡すと、その時刻までに読めた開示と XBRL だけで組む。
    """
    cut = _parse_as_of(as_of)
    stmt = upto = revised_upto = None
    if disclosure_no:
        stmt = db.get(Statement, disclosure_no)
        if stmt is not None and (stmt.code != code or not visible(cut, stmt.disclosed_date, stmt.disclosed_time)):
            stmt = None
        elif stmt is not None and not is_actual(stmt):
            date_, stmt = stmt.disclosed_date.isoformat(), None
    if stmt is None:
        every = db.query(Statement).filter(Statement.code == code)
        if cut is not None:
            every = every.filter(Statement.disclosed_date <= cut.date())
        q = every.filter(_ACTUAL_DOC)
        if date_:
            day = _pd(date_)
            stmt = _newest(q.filter(Statement.disclosed_date == day, Statement.is_revision.isnot(True))
                           .order_by(*NEWEST_IN_A_DAY), cut)
            q = q.filter(Statement.disclosed_date <= day)
            every = every.filter(Statement.disclosed_date <= day)
        if stmt is None:
            stmt = _newest(q.order_by(*NEWEST_PERIOD), cut)
            last = _newest(q.order_by(Statement.disclosed_date.desc(), *NEWEST_IN_A_DAY), cut)
            newest = _newest(every.order_by(Statement.disclosed_date.desc(), *NEWEST_IN_A_DAY), cut)
            upto = last.disclosed_date if last else None
            revised_upto = newest.disclosed_date if newest else None
    if stmt is None:
        raise HTTPException(404, "no statement")

    stock = db.get(Stock, code)
    upto = upto or stmt.disclosed_date
    revised_upto = revised_upto or upto
    src = rev_source or EP["revision_source"]
    points = (xbrl_points(db, code, revised_upto, as_of=cut) if src == "xbrl"
              else jquants_points(db, stmt, as_of=cut, upto=revised_upto))
    return {
        "code": code, "name": stock.name if stock else code,
        "disclosure_no": stmt.disclosure_no,
        "disclosed_date": stmt.disclosed_date.isoformat(),
        "disclosed_time": stmt.disclosed_time,
        "period": stmt.type_of_period,
        "fiscal_year_end": stmt.fiscal_year_end.isoformat() if stmt.fiscal_year_end else None,
        "unit": "yen", "metrics": list(METRIC_KEYS),
        **build_earnings_detail(db, stmt, as_of=cut, full=history == "all", upto=upto),
        "revisions": revision_rows(points, EP["revision_history_years"]),
        "revision_source": src,
    }
