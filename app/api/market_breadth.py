from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_session
from ..market.jquants_names import TOPIX_TR_CODE
from ..market.market_index import MARKETS
from ..response_cache import ResponseCache
from .shape import Shape

router = APIRouter()
RATIO_DAYS = (25, 15, 10, 6)
ROWS = 60

_RATIOS = ", ".join(f"CASE WHEN COUNT(*) OVER w{n} = {n} "
                    f"THEN round(100.0 * SUM(up) OVER w{n} / SUM(down) OVER w{n}, 2) END AS r{n}" for n in RATIO_DAYS)
_WINDOWS = ", ".join(f"w{n} AS (PARTITION BY market ORDER BY date ROWS {n - 1} PRECEDING)" for n in RATIO_DAYS)
_ROWS = f"""
WITH b AS (
  SELECT date, market, up, down, new_high, new_low, volume, turnover,
         ROW_NUMBER() OVER (PARTITION BY market ORDER BY date DESC) AS k, {_RATIOS}
  FROM market_breadth_daily
  WINDOW {_WINDOWS}
), t AS (
  SELECT date, close, close - LAG(close) OVER (ORDER BY date) AS chg FROM topix
)
SELECT b.market, b.date, b.up, b.down, {", ".join(f"b.r{n}" for n in RATIO_DAYS)}, b.new_high, b.new_low,
       round(t.close, 2), round(t.chg, 2), round(tr.close, 2),
       round(tr.close - (SELECT p.close FROM index_bars p WHERE p.code = tr.code AND p.date < tr.date ORDER BY p.date DESC LIMIT 1), 2),
       CAST(round(b.volume / 1e6) AS INTEGER), CAST(round(b.turnover / 1e8) AS INTEGER)
FROM b LEFT JOIN t USING (date) LEFT JOIN index_bars tr ON tr.code = '{TOPIX_TR_CODE}' AND tr.date = b.date
WHERE b.k <= {ROWS}
ORDER BY b.date DESC
"""


class BreadthRow(Shape):
    date: str
    up: int
    down: int
    ratios: list[float | None]
    new_high: int | None
    new_low: int | None
    topix: float | None
    topix_chg: float | None
    topix_tr: float | None
    topix_tr_chg: float | None
    volume: int
    turnover: int


class MarketBreadth(Shape):
    days: list[int]
    markets: dict[str, list[BreadthRow]]


def breadth_payload(db: Session) -> dict:
    markets: dict[str, list[dict]] = {m: [] for m in MARKETS}
    k = len(RATIO_DAYS)
    for market, day, up, down, *rest in db.connection().exec_driver_sql(_ROWS):
        new_high, new_low, topix, chg, tr, tr_chg, volume, turnover = rest[k:]
        markets[market].append({"date": day, "up": up, "down": down, "ratios": rest[:k],
                                "new_high": new_high, "new_low": new_low, "topix": topix, "topix_chg": chg,
                                "topix_tr": tr, "topix_tr_chg": tr_chg, "volume": volume, "turnover": turnover})
    return {"days": list(RATIO_DAYS), "markets": markets}


_cache = ResponseCache(max_entries=1)


@router.get("/market/breadth", response_model=MarketBreadth, response_model_exclude_unset=True)
def market_breadth(request: Request, db: Session = Depends(get_session)):
    return _cache.response(request, "breadth", lambda: JSONResponse(breadth_payload(db)).body)
