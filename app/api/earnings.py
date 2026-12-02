import gzip
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from ..config import EARNINGS_PARAMS as EP, EARNINGS_EXCLUDE_PRODUCT_CATEGORIES, GZIP_MINIMUM_SIZE
from ..db import data_version, get_session
from ..models import Stock, Statement
from ..market.analytics import (ORDER, METRIC_KEYS, PL_KEYS, attach_restated, attach_standards, quarter_summary, is_actual, period_label,
                        align_eps, disclosure_state, earnings_detail as build_earnings_detail, split_factors)
from ..market.earnings_schedule import ActualMonth, Announced, day_payload, month_payload, reported_quarters
from ..market.pts import latest_by_code as pts_by_code
from ..market.revisions import jquants_points
from ..revisions import revision_rows
from ..xbrl.gross_profit import attach_gross_profit
from ..xbrl.revisions import xbrl_points


router = APIRouter()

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


_LIST_HISTORY_COLUMNS = tuple(
    c for c in Statement.__table__.columns if c.key not in ("raw_json", "source", "withdrawn_forecasts"))


def prefetch_list_history(db: Session, codes, day: date) -> dict[str, list]:
    hist_by_code: dict[str, list] = defaultdict(list)
    since = day - timedelta(days=EP["list_history_days"])
    for row in db.execute(
            select(*_LIST_HISTORY_COLUMNS)
            .where(Statement.code.in_(codes),
                   Statement.disclosed_date <= day,
                   Statement.disclosed_date >= since)
            .order_by(Statement.code, Statement.disclosed_date, Statement.disclosure_no)):
        hist_by_code[row.code].append(SimpleNamespace(**row._asdict()))
    attach_gross_profit(db, [s for hist in hist_by_code.values() for s in hist])
    attach_standards(db, [s for hist in hist_by_code.values() for s in hist])
    attach_restated(db, [s for hist in hist_by_code.values() for s in hist], day)
    splits = split_factors(db, codes, since, day)
    for code, hist in hist_by_code.items():
        align_eps(hist, splits.get(code, []), day)
    return hist_by_code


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


def newest_report_key(s) -> tuple:
    return (s.disclosed_date, s.fiscal_year_end or date.min, ORDER.get(s.type_of_period or "", 0),
            s.disclosed_time or "", s.disclosure_no or "")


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
    rows = (payload.get("actuals") or []) + (payload.get("scheduled") or [])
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


@router.get("/earnings/calendar")
def earnings_calendar(month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
                      today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                      db: Session = Depends(get_session)):
    today_d = resolve_today(today)
    return month_payload(db, month, today_d, actual_month_facts(db, month, today_d))


_DAY_BODIES_MAX = 8
_day_lock = threading.Lock()
_day_bodies: dict[tuple[date, date], tuple[tuple[int, int], bytes, bytes | None]] = {}


def _day_body(db: Session, day: date, today_d: date) -> tuple[bytes, bytes | None]:
    version = data_version()
    hit = _day_bodies.get((day, today_d))
    if version is not None and hit is not None and hit[0] == version:
        return hit[1], hit[2]
    announced = announced_on(db, day) if day == today_d else frozenset()
    payload = day_payload(db, day, today_d, earnings_rows(db, day), announced)
    payload = attach_pts(db, attach_latest_actuals(db, payload, day), day)
    body = JSONResponse(jsonable_encoder(payload)).body
    packed = gzip.compress(body, compresslevel=9) if len(body) >= GZIP_MINIMUM_SIZE else None
    if version is not None:
        with _day_lock:
            for key in [k for k, v in _day_bodies.items() if v[0] != version]:
                del _day_bodies[key]
            _day_bodies[(day, today_d)] = (version, body, packed)
            while len(_day_bodies) > _DAY_BODIES_MAX:
                del _day_bodies[next(iter(_day_bodies))]
    return body, packed


@router.get("/earnings")
def earnings_by_date(request: Request, date_: str = Query(..., alias="date"),
                     today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                     db: Session = Depends(get_session)):
    body, packed = _day_body(db, _pd(date_), resolve_today(today))
    if packed is not None and "gzip" in request.headers.get("Accept-Encoding", ""):
        return Response(packed, media_type="application/json",
                        headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return Response(body, media_type="application/json")


@router.get("/earnings/detail/{code}")
def earnings_detail(code: str, date_: str | None = Query(None, alias="date"),
                    disclosure_no: str | None = None,
                    rev_source: str | None = Query(None, pattern=r"^(jquants|xbrl)$"),
                    db: Session = Depends(get_session)):
    """累計テーブル・3か月決算テーブル・修正履歴。

    修正履歴のデータ源は既定が `EARNINGS_PARAMS["revision_source"]`。`rev_source` で上書きする。

    同一銘柄が同じ日に複数開示する日があるため、一覧からは disclosure_no で一意に引く。
    """
    stmt = None
    if disclosure_no:
        stmt = db.get(Statement, disclosure_no)
        if stmt is not None and stmt.code != code:
            stmt = None
    if stmt is None:
        q = db.query(Statement).filter(Statement.code == code, _ACTUAL_DOC)
        if date_:
            day = _pd(date_)
            stmt = (q.filter(Statement.disclosed_date == day, Statement.is_revision.isnot(True))
                    .order_by(*NEWEST_IN_A_DAY).first())
            q = q.filter(Statement.disclosed_date <= day)
        if stmt is None:
            stmt = q.order_by(Statement.disclosed_date.desc(), *NEWEST_IN_A_DAY).first()
    if stmt is None:
        raise HTTPException(404, "no statement")

    stock = db.get(Stock, code)
    src = rev_source or EP["revision_source"]
    points = xbrl_points(db, code, stmt.disclosed_date) if src == "xbrl" else jquants_points(db, stmt)
    return {
        "code": code, "name": stock.name if stock else code,
        "disclosure_no": stmt.disclosure_no,
        "disclosed_date": stmt.disclosed_date.isoformat(),
        "disclosed_time": stmt.disclosed_time,
        "period": stmt.type_of_period,
        "fiscal_year_end": stmt.fiscal_year_end.isoformat() if stmt.fiscal_year_end else None,
        "unit": "yen", "metrics": list(METRIC_KEYS),
        **build_earnings_detail(db, stmt),
        "revisions": revision_rows(points, EP["revision_history_years"]),
        "revision_source": src,
    }
