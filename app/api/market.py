from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import MARKET_INDEX_KINDS
from ..response_cache import ResponseCache
from .shape import Shape

router = APIRouter()
RET_DIGITS = 6


class MarketIndices(Shape):
    dates: list[str]
    topix: list[float | None]
    series: dict[str, dict[str, list[float | None]]]


def indices_payload(db: Session) -> dict:
    conn = db.connection()
    dates = [d for (d,) in conn.exec_driver_sql("SELECT DISTINCT date FROM market_index_daily ORDER BY date")]
    at = {d: i for i, d in enumerate(dates)}
    series: dict[str, dict[str, list[float | None]]] = {kind: {} for kind in MARKET_INDEX_KINDS}
    for d, kind, key, ret in conn.exec_driver_sql("SELECT date, kind, key, ret FROM market_index_daily"):
        series[kind].setdefault(key, [None] * len(dates))[at[d]] = round(ret, RET_DIGITS)
    topix: list[float | None] = [None] * len(dates)
    if dates:
        for d, close in conn.exec_driver_sql("SELECT date, close FROM topix WHERE date >= ?", (dates[0],)):
            if d in at and close is not None:
                topix[at[d]] = round(close, 2)
    return {"dates": dates, "topix": topix, "series": series}


_cache = ResponseCache(max_entries=1)


@router.get("/market/indices", response_model=MarketIndices)
def market_indices(request: Request, db: Session = Depends(get_session)):
    """業種・規模・市場区分の日次騰落率の全期間と、同じ日の TOPIX の終値"""
    return _cache.response(request, "indices", lambda: JSONResponse(indices_payload(db)).body)
