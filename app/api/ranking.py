from bisect import bisect_right
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session
from ..market.analytics import is_after_close
from ..models import DailyPrice, EarningsEvent, Stock, Topix
from .shape import Shape


router = APIRouter()


class EarningsPerfRow(Shape):
    code: str
    name: str
    market: str | None
    sector33: str | None
    disclosed_date: str
    disclosed_time: str | None
    session: Literal["after", "intraday"]
    base_date: str | None
    base_price: float | None
    return_to_next: float | None
    alpha_to_next: float | None
    next_disclosed_date: str | None
    end_date: str | None
    bdays: int | None
    rank: int


class EarningsPerf(Shape):
    months: list[str]
    month: str | None
    as_of: str | None
    rows: list[EarningsPerfRow]

MONTHS_LIMIT = 36


def _month_ok(s: str) -> bool:
    try:
        y, m = s.split("-")
        date(int(y), int(m), 1)
    except ValueError:
        return False
    return len(y) == 4 and len(m) == 2


@router.get("/ranking/earnings-perf", response_model=EarningsPerf, response_model_exclude_unset=True)
def earnings_perf(month: str | None = None, db: Session = Depends(get_session)):
    """その期の最初の決算短信（earnings_events.is_first。日次バッチが入れる）だけを並べる。

    表示のたびに statements（raw_json を持つ重い表）を読まない。
    """
    if month is not None and not _month_ok(month):
        raise HTTPException(400, "month は YYYY-MM")
    ym = func.strftime("%Y-%m", EarningsEvent.disclosed_date)
    months = [m for (m,) in db.query(ym).filter(EarningsEvent.is_first.is_(True))
              .distinct().order_by(ym.desc()).limit(MONTHS_LIMIT)]
    pick = month or (months[0] if months else None)
    as_of = db.query(func.max(DailyPrice.date)).scalar()
    out = {"months": months, "month": pick, "as_of": as_of.isoformat() if as_of else None, "rows": []}
    if pick is None:
        return out
    y, m = (int(x) for x in pick.split("-"))
    start, end = date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
    evs = (db.query(EarningsEvent)
           .filter(EarningsEvent.is_first.is_(True),
                   EarningsEvent.disclosed_date >= start, EarningsEvent.disclosed_date < end).all())
    stocks = {c: (n, mk, sec) for c, n, mk, sec in
              db.query(Stock.code, Stock.name, Stock.market, Stock.sector33)
              .filter(Stock.code.in_({e.code for e in evs})).all()}
    bdays = [d for (d,) in db.query(Topix.date).filter(Topix.date > start).order_by(Topix.date)]

    def held(e) -> int | None:
        if not e.end_date:
            return None
        return bisect_right(bdays, e.end_date) - bisect_right(bdays, e.disclosed_date)

    rows = []
    for e in evs:
        name, market, sector = stocks.get(e.code, (None, None, None))
        rows.append({
            "code": e.code, "name": name or e.code, "market": market, "sector33": sector,
            "disclosed_date": e.disclosed_date.isoformat(),
            "disclosed_time": (e.disclosed_time or "")[:5] or None,
            "session": "after" if is_after_close(e.disclosed_date, e.disclosed_time) else "intraday",
            "base_date": e.base_date.isoformat() if e.base_date else None, "base_price": e.base_price,
            "return_to_next": e.return_to_next, "alpha_to_next": e.alpha_to_next,
            "next_disclosed_date": e.next_disclosed_date.isoformat() if e.next_disclosed_date else None,
            "end_date": e.end_date.isoformat() if e.end_date else None,
            "bdays": held(e),
        })
    rows.sort(key=lambda r: (r["return_to_next"] is None, -(r["return_to_next"] or 0), r["code"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return {**out, "rows": rows}
