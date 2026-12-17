from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_session
from ..market.market_index import POPULATION
from ..response_cache import ResponseCache
from .market import RET_SCALE
from .shape import Shape

router = APIRouter()

_STOCKS = f"""
SELECT code, name, sector33, market,
       CASE WHEN prev > 0 THEN CAST(round((adj_close / prev - 1) * {RET_SCALE}) AS INTEGER) END,
       CAST(round(turnover / 1e6) AS INTEGER), CAST(round(market_cap) AS INTEGER)
FROM (
  SELECT d.code, s.name, s.sector33, s.market, d.adj_close, d.turnover, d.market_cap,
         (SELECT q.adj_close FROM daily_prices q WHERE q.code = d.code AND q.date < d.date
          ORDER BY q.date DESC LIMIT 1) AS prev
  FROM daily_prices d JOIN stocks s ON s.code = d.code
  WHERE d.date = ? AND d.code IN (SELECT code FROM stocks WHERE {POPULATION})
)
"""


class MarketHeatmap(Shape):
    date: str | None
    sectors: dict[str, int]
    stocks: list[tuple[str, str, str, str, int | None, int | None, int | None]]


def heatmap_payload(db: Session) -> dict:
    conn = db.connection()
    day = conn.exec_driver_sql("SELECT MAX(date) FROM market_index_daily WHERE kind = 'sector33'").scalar()
    sectors = conn.exec_driver_sql(
        f"SELECT key, CAST(round(ret * {RET_SCALE}) AS INTEGER) FROM market_index_daily "
        "WHERE kind = 'sector33' AND date = ?", (day,)).fetchall()
    stocks = conn.exec_driver_sql(_STOCKS, (day,)).fetchall()
    return {"date": day, "sectors": dict(sectors), "stocks": [list(r) for r in stocks]}


_cache = ResponseCache(max_entries=1)


@router.get("/market/heatmap", response_model=MarketHeatmap, response_model_exclude_unset=True)
def market_heatmap(request: Request, db: Session = Depends(get_session)):
    return _cache.response(request, "heatmap", lambda: JSONResponse(heatmap_payload(db)).body)
