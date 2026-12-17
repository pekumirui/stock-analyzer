from sqlalchemy.orm import Session

MARKETS = ("プライム", "スタンダード", "グロース")
SCALES = {"TOPIX Core30": "Core30", "TOPIX Large70": "Large70", "TOPIX Mid400": "Mid400",
          "TOPIX Small 1": "Small", "TOPIX Small 2": "Small"}

_q = "'{}'".format
_POPULATION = (f"product_category = '011' AND substr(code, 5, 1) = '0' "
               f"AND market IN ({', '.join(map(_q, MARKETS))})")
_SCALE = "CASE s.scale_category " + " ".join(f"WHEN {_q(k)} THEN {_q(v)}" for k, v in SCALES.items()) + " END"

_CELLS = f"""
CREATE TEMP TABLE market_cells AS
WITH px AS (
  SELECT code, date, adj_close, volume, turnover,
         LAG(adj_close) OVER w AS prev_close, LAG(market_cap) OVER w AS prev_cap
  FROM daily_prices
  WHERE code IN (SELECT code FROM stocks WHERE {_POPULATION})
  WINDOW w AS (PARTITION BY code ORDER BY date)
), r AS (
  SELECT px.*, s.sector33, s.market, {_SCALE} AS scale,
         CASE WHEN prev_close > 0 AND prev_cap > 0 THEN adj_close / prev_close - 1 END AS ret
  FROM px JOIN stocks s USING (code)
)
SELECT date, sector33, scale, market,
       SUM(prev_cap * ret) AS wr, SUM(CASE WHEN ret IS NOT NULL THEN prev_cap END) AS w, COUNT(ret) AS n,
       SUM(adj_close > prev_close) AS up, SUM(adj_close < prev_close) AS down, SUM(adj_close = prev_close) AS flat,
       SUM(volume) AS volume, SUM(turnover) AS turnover
FROM r GROUP BY date, sector33, scale, market
"""

_INDEX = """
INSERT INTO market_index_daily (date, kind, key, ret, n)
SELECT date, ?, {col}, SUM(wr) / SUM(w), SUM(n) FROM market_cells
WHERE {col} IS NOT NULL GROUP BY date, {col} HAVING SUM(n) > 0
"""

_BREADTH = f"""
INSERT INTO market_breadth_daily (date, market, up, down, flat, new_high, new_low, volume, turnover)
SELECT c.date, c.market, SUM(c.up), SUM(c.down), SUM(c.flat), h.new_high, h.new_low,
       SUM(COALESCE(c.volume, 0)), SUM(COALESCE(c.turnover, 0))
FROM market_cells c LEFT JOIN (
  SELECT i.date, s.market, SUM(i.close >= i.high_52w) AS new_high, SUM(i.close <= i.low_52w) AS new_low
  FROM indicators i JOIN stocks s ON s.code = i.code
  WHERE i.code IN (SELECT code FROM stocks WHERE {_POPULATION}) GROUP BY i.date, s.market
) h ON h.date = c.date AND h.market = c.market
GROUP BY c.date, c.market HAVING SUM(c.up) + SUM(c.down) + SUM(c.flat) > 0
"""


def rebuild(db: Session) -> dict[str, int]:
    conn = db.connection()
    conn.exec_driver_sql("DROP TABLE IF EXISTS temp.market_cells")
    conn.exec_driver_sql(_CELLS)
    conn.exec_driver_sql("DELETE FROM market_index_daily")
    conn.exec_driver_sql("DELETE FROM market_breadth_daily")
    for kind, col in (("sector33", "sector33"), ("scale", "scale"), ("market", "market")):
        conn.exec_driver_sql(_INDEX.format(col=col), (kind,))
    conn.exec_driver_sql(_BREADTH)
    conn.exec_driver_sql("DROP TABLE temp.market_cells")
    counts = {t: conn.exec_driver_sql(f"SELECT COUNT(*) FROM {t}").scalar()
              for t in ("market_index_daily", "market_breadth_daily")}
    db.commit()
    return counts


def current(db: Session) -> bool:
    conn = db.connection()
    last_px = conn.exec_driver_sql("SELECT MAX(date) FROM daily_prices").scalar()
    last_mk = conn.exec_driver_sql("SELECT MAX(date) FROM market_breadth_daily").scalar()
    return last_px is None or (last_mk is not None and last_mk >= last_px)
