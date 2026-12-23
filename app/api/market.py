import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_session
from ..market.jquants_names import TOPIX_TR_CODE
from ..models import MARKET_INDEX_KINDS
from ..response_cache import ResponseCache
from .shape import Shape

router = APIRouter()
RET_SCALE = 1_000_000

_SERIES = f"""
SELECT kind, key, json_group_array(date ORDER BY date),
       json_group_array(CAST(round(ret * {RET_SCALE}) AS INTEGER) ORDER BY date)
FROM market_index_daily GROUP BY kind, key
"""


class MarketIndices(Shape):
    dates: list[str]
    topix: list[float | None]
    topix_tr: list[float | None]
    series: dict[str, dict[str, list[int | None]]]


def indices_payload(db: Session) -> dict:
    conn = db.connection()
    dates = [d for (d,) in conn.exec_driver_sql("SELECT DISTINCT date FROM market_index_daily ORDER BY date")]
    series: dict[str, dict[str, list[int | None]]] = {kind: {} for kind in MARKET_INDEX_KINDS}
    for kind, key, days, values in conn.exec_driver_sql(_SERIES):
        values = json.loads(values)
        if len(values) != len(dates):
            got = dict(zip(json.loads(days), values))
            values = [got.get(d) for d in dates]
        series[kind][key] = values
    first = (dates or [""])[0]
    topix = dict(conn.exec_driver_sql("SELECT date, round(close, 2) FROM topix WHERE date >= ?", (first,)).fetchall())
    topix_tr = dict(conn.exec_driver_sql("SELECT date, round(close, 2) FROM index_bars WHERE code = ? AND date >= ?",
                                         (TOPIX_TR_CODE, first)).fetchall())
    return {"dates": dates, "topix": [topix.get(d) for d in dates],
            "topix_tr": [topix_tr.get(d) for d in dates], "series": series}


_cache = ResponseCache(max_entries=1)


@router.get("/market/indices", response_model=MarketIndices, response_model_exclude_unset=True)
def market_indices(request: Request, db: Session = Depends(get_session)):
    return _cache.response(request, "indices", lambda: JSONResponse(indices_payload(db)).body)
