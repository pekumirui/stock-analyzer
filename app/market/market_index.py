from sqlalchemy.orm import Session

from ..config import SPAN_52W_DAYS

MARKET_OF = {"プライム": "プライム", "東証一部": "プライム",
             "スタンダード": "スタンダード", "東証二部": "スタンダード", "JASDAQ スタンダード": "スタンダード",
             "グロース": "グロース", "マザーズ": "グロース", "JASDAQ グロース": "グロース"}
MARKETS = tuple(dict.fromkeys(MARKET_OF.values()))
SCALES = {"TOPIX Core30": "Core30", "TOPIX Large70": "Large70", "TOPIX Mid400": "Mid400",
          "TOPIX Small 1": "Small", "TOPIX Small 2": "Small"}

_q = "'{}'".format
POPULATION = ("product_category = '011' AND substr(code, 5, 1) = '0' "
              f"AND market IN ({', '.join(map(_q, MARKET_OF))})")


def _case(col: str, mapping: dict[str, str]) -> str:
    return f"CASE {col} " + " ".join(f"WHEN {_q(k)} THEN {_q(v)}" for k, v in mapping.items()) + " END"


_CLASSES = f"""(SELECT code, valid_from, valid_to, sector33,
  MAX(CASE WHEN joined THEN valid_from END) OVER (PARTITION BY code ORDER BY valid_from) AS listed_since, {_case("market", MARKET_OF)} AS market,
  {_case("scale_category", SCALES)} AS scale
  FROM (SELECT *, valid_from IS NOT LAG(valid_to) OVER (PARTITION BY code ORDER BY valid_from) AS joined
        FROM stock_class_intervals WHERE {POPULATION}))"""
_ON_DAY = "s.code = {t}.code AND {t}.date >= s.valid_from AND {t}.date < s.valid_to"

_CELLS = f"""
CREATE TEMP TABLE market_cells AS
WITH lagged AS (
  SELECT code, date, adj_close, volume, turnover,
         LAG(date) OVER w AS last_date, LAG(adj_close) OVER w AS last_close, LAG(market_cap) OVER w AS prev_cap,
         adj_high > MAX(adj_high) OVER span AS new_high, adj_low < MIN(adj_low) OVER span AS new_low
  FROM daily_prices
  WHERE code IN (SELECT code FROM stock_class_intervals WHERE {POPULATION})
  WINDOW w AS (PARTITION BY code ORDER BY date),
         span AS (PARTITION BY code ORDER BY julianday(date) RANGE BETWEEN {SPAN_52W_DAYS} PRECEDING AND 1 PRECEDING)
), px AS (
  SELECT l.*, s.sector33, s.market, s.scale, CASE WHEN last_date >= s.listed_since THEN last_close END AS prev_close
  FROM lagged l JOIN {_CLASSES} s ON {_ON_DAY.format(t="l")}
), r AS (
  SELECT *, CASE WHEN prev_close > 0 AND prev_cap > 0 THEN adj_close / prev_close - 1 END AS ret FROM px
)
SELECT date, sector33, scale, market,
       SUM(prev_cap * ret) AS wr, SUM(CASE WHEN ret IS NOT NULL THEN prev_cap END) AS w, COUNT(ret) AS n,
       SUM(adj_close > prev_close) AS up, SUM(adj_close < prev_close) AS down, SUM(adj_close = prev_close) AS flat,
       SUM(new_high) AS new_high, SUM(new_low) AS new_low,
       SUM(volume) AS volume, SUM(turnover) AS turnover
FROM r GROUP BY date, sector33, scale, market
"""

_INDEX = """
INSERT INTO market_index_daily (date, kind, key, ret, n)
SELECT date, ?, {col}, SUM(wr) / SUM(w), SUM(n) FROM market_cells
WHERE {col} IS NOT NULL GROUP BY date, {col} HAVING SUM(n) > 0
"""

_BREADTH = """
INSERT INTO market_breadth_daily (date, market, up, down, flat, new_high, new_low, volume, turnover)
SELECT date, market, SUM(up), SUM(down), SUM(flat),
       CASE WHEN date >= (SELECT MIN(date) FROM indicators) THEN SUM(new_high) END,
       CASE WHEN date >= (SELECT MIN(date) FROM indicators) THEN SUM(new_low) END,
       SUM(COALESCE(volume, 0)), SUM(COALESCE(turnover, 0))
FROM market_cells
GROUP BY date, market HAVING SUM(up) + SUM(down) + SUM(flat) > 0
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
