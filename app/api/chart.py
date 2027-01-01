import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy.orm import Session

from ..db import get_session
from ..market.analytics import attach_standards, reacts_next_day
from ..market.chart_fund import actual_fy_eps, fund_steps
from ..models import Stock, DailyPrice, Topix, EarningsEvent, Statement
from ..monthly.publications import visible_publication_marks
from ..models import MonthlyPublication
from .shape import Shape, one_of


router = APIRouter()


class PublicationMark(Shape):
    date: str
    confidence: one_of(MonthlyPublication.confidence)
    year: int
    month: int


class ChartFund(Shape):
    t: list[str]
    eps: list[float | None]
    op_q: list[float | None]
    op_ttm: list[float | None]


class ActualFyEps(Shape):
    start: str
    end: str
    disclosed: str
    eps: float | None


class Chart(Shape):
    code: str
    name: str | None
    t: list[str]
    o: list[int | float]
    h: list[int | float]
    l: list[int | float]
    c: list[int | float]
    v: list[int]
    tv: list[int]
    mc: list[int | None]
    earnings_dates: list[str]
    monthly_publications: list[PublicationMark]
    fund: ChartFund
    actual_fy: list[ActualFyEps] = Field(default_factory=list)


class TopixSeries(Shape):
    t: list[str]
    c: list[float]


class EarningsPerformance(Shape):
    disclosed_date: str
    reacts_next_day: bool
    return_1d: float | None
    alpha_1d: float | None
    return_5d: float | None
    alpha_5d: float | None
    return_20d: float | None
    alpha_20d: float | None
    return_60d: float | None
    alpha_60d: float | None
    return_to_date: float | None
    alpha_to_date: float | None


def _px(v: float) -> float:
    r = round(v, 1)
    return int(r) if r == int(r) else r


def _etag_json(request: Request, body: dict) -> Response:
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {"ETag": '"' + hashlib.sha256(raw).hexdigest()[:32] + '"',
               "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return Response(raw, media_type="application/json", headers=headers)


@router.get("/chart/{code}", response_model=Chart, response_model_exclude_unset=True)
def chart(code: str, request: Request, db: Session = Depends(get_session)):
    """日足を列ごとの配列で。四本値と出来高は調整後（無い日は生の値）、売買代金は円、時価総額は百万円。
    fund は業績の階段（app/market/chart_fund.py）"""
    rows = (db.query(DailyPrice.date, DailyPrice.adj_open, DailyPrice.adj_high, DailyPrice.adj_low,
                     DailyPrice.adj_close, DailyPrice.adj_volume,
                     DailyPrice.open, DailyPrice.high, DailyPrice.low,
                     DailyPrice.close, DailyPrice.volume, DailyPrice.turnover,
                     DailyPrice.market_cap, DailyPrice.adj_factor)
            .filter(DailyPrice.code == code).order_by(DailyPrice.date).all())
    t, o, h, lo, c, v, tv, mc = [], [], [], [], [], [], [], []
    for d, ao, ah, al, ac, av, ro, rh, rl, rc, rv, rtv, rmc, _ in rows:
        close = ac if ac is not None else rc
        if close is None:
            continue
        op = ao if ao is not None else ro
        hi = ah if ah is not None else rh
        low = al if al is not None else rl
        vol = av if av is not None else rv
        t.append(d.isoformat())
        o.append(_px(op if op is not None else close))
        h.append(_px(hi if hi is not None else close))
        lo.append(_px(low if low is not None else close))
        c.append(_px(close))
        v.append(round(vol or 0))
        tv.append(round(rtv or 0))
        mc.append(None if rmc is None else round(rmc))
    if not t:
        raise HTTPException(404, "no data")
    stock = db.get(Stock, code)
    events = sorted(e.disclosed_date.isoformat() for e in
                    db.query(EarningsEvent.disclosed_date)
                    .filter(EarningsEvent.code == code, EarningsEvent.is_first.is_(True)).all())
    stmts = db.query(Statement).filter(Statement.code == code).all()
    attach_standards(db, stmts)
    day_list = [r[0] for r in rows]
    factor_list = [r[-1] for r in rows]
    fund = fund_steps(stmts, day_list, factor_list)
    return _etag_json(request, {"code": code, "name": stock.name if stock else code,
                                "t": t, "o": o, "h": h, "l": lo, "c": c, "v": v, "tv": tv, "mc": mc,
                                "earnings_dates": events,
                                "monthly_publications": visible_publication_marks(db, code),
                                "fund": fund,
                                "actual_fy": actual_fy_eps(stmts, day_list, factor_list)})


@router.get("/topix", response_model=TopixSeries, response_model_exclude_unset=True)
def topix(request: Request, db: Session = Depends(get_session)):
    """TOPIX の終値。対TOPIX 相対はブラウザで作る"""
    rows = db.query(Topix.date, Topix.close).filter(Topix.close.isnot(None)).order_by(Topix.date).all()
    return _etag_json(request, {"t": [d.isoformat() for d, _ in rows], "c": [round(x, 2) for _, x in rows]})


@router.get("/earnings-performance/{code}", response_model=list[EarningsPerformance], response_model_exclude_unset=True)
def earnings_performance(code: str, db: Session = Depends(get_session)):
    evs = (db.query(EarningsEvent).filter(EarningsEvent.code == code, EarningsEvent.is_first.is_(True))
           .order_by(EarningsEvent.disclosed_date.desc()).all())
    return [{"disclosed_date": e.disclosed_date.isoformat(),
             "reacts_next_day": reacts_next_day(e.disclosed_date, e.disclosed_time),
             "return_1d": e.return_1d, "alpha_1d": e.alpha_1d,
             "return_5d": e.return_5d, "alpha_5d": e.alpha_5d,
             "return_20d": e.return_20d, "alpha_20d": e.alpha_20d,
             "return_60d": e.return_60d, "alpha_60d": e.alpha_60d,
             "return_to_date": e.return_to_date, "alpha_to_date": e.alpha_to_date}
            for e in evs]
