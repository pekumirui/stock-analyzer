from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from ..config import RS_PRODUCT_CATEGORIES
from ..db import get_session
from ..models import Stock, Indicator, DailyPrice
from .shape import Shape


router = APIRouter()


class ScreenerRow(Shape):
    code: str
    name: str | None
    sector: str | None
    close: float | None
    rs_rank: int | None
    stage: int | None
    ma50: float | None
    ma150: float | None
    ma200: float | None
    pct_from_low52: float | None
    pct_from_high52: float | None


class Screener(Shape):
    date: str
    results: list[ScreenerRow]


@router.get("/screener", response_model=Screener | tuple[()], response_model_exclude_unset=True)
def screener(stage: int | None = None, rs_min: int = 0, sort: str = "rs",
             limit: int = 100, db: Session = Depends(get_session)):
    latest = db.query(func.max(Indicator.date)).scalar()
    if latest is None:
        return []
    q = db.query(Indicator, Stock).join(Stock, Stock.code == Indicator.code) \
          .filter(Indicator.date == latest)
    if db.query(Stock.code).filter(Stock.product_category.in_(RS_PRODUCT_CATEGORIES)).first():
        q = q.filter(Stock.product_category.in_(RS_PRODUCT_CATEGORIES))
    if stage is not None:
        q = q.filter(Indicator.stage == stage)
    if rs_min:
        q = q.filter(Indicator.rs_rank >= rs_min)
    q = q.order_by(Indicator.rs_rank.desc() if sort == "rs" else Indicator.code)
    out = []
    for ind, st in q.limit(limit).all():
        out.append({"code": ind.code, "name": st.name, "sector": st.sector33,
                    "close": ind.close, "rs_rank": ind.rs_rank, "stage": ind.stage,
                    "ma50": ind.ma50, "ma150": ind.ma150, "ma200": ind.ma200,
                    "pct_from_low52": round((ind.close / ind.low_52w - 1) * 100, 1) if ind.low_52w else None,
                    "pct_from_high52": round((ind.close / ind.high_52w - 1) * 100, 1) if ind.high_52w else None})
    return {"date": latest.isoformat(), "results": out}


class DividendRaiseRow(Shape):
    code: str
    name: str | None
    disclosed_date: str
    age: int
    close: float
    dividend: float
    basis: str
    before_dividend: float
    after_dividend: float
    raise_pct: float
    yield_pct: float
    turnover20: float


class DividendRaises(Shape):
    date: str | None
    results: list[DividendRaiseRow]


_DIVIDEND_RAISES = text("""
WITH calendar AS MATERIALIZED (
    SELECT date, row_number() OVER (ORDER BY date DESC) - 1 AS age
    FROM (SELECT DISTINCT date FROM daily_prices ORDER BY date DESC LIMIT 79)
), recent AS MATERIALIZED (
    SELECT DISTINCT s.code FROM statements s JOIN stocks USING(code)
    WHERE product_category = '011'
      AND disclosed_date BETWEEN (SELECT min(date) FROM calendar WHERE age < :days)
                             AND (SELECT max(date) FROM calendar)
), reports AS MATERIALIZED (
    SELECT s.code, disclosed_date AS d, disclosed_time AS tm, disclosure_no,
           type_of_document LIKE 'FY%' AS fy, substr(fiscal_year_end,1,7) AS yr,
           coalesce(nullif(json_extract(raw_json,'$.DivAnn') * 1.0, 0),
                    nullif(json_extract(raw_json,'$.Div2Q') * 1.0, 0) +
                    nullif(json_extract(raw_json,'$.DivFY') * 1.0, 0)) AS actual,
           coalesce(nullif(json_extract(raw_json,'$.FDivAnn') * 1.0, 0),
                    nullif(json_extract(raw_json,'$.FDiv2Q') * 1.0, 0) +
                    nullif(json_extract(raw_json,'$.FDivFY') * 1.0, 0)) AS forecast,
           coalesce(nullif(json_extract(raw_json,'$.NxFDivAnn') * 1.0, 0),
                    nullif(json_extract(raw_json,'$.NxFDiv2Q') * 1.0, 0) +
                    nullif(json_extract(raw_json,'$.NxFDivFY') * 1.0, 0)) AS next_div
    FROM statements s JOIN recent USING(code)
    WHERE disclosed_date BETWEEN date((SELECT min(date) FROM calendar WHERE age < :days),'start of year','-16 months')
                             AND (SELECT max(date) FROM calendar)
      AND fiscal_year_end IS NOT NULL AND json_valid(raw_json)
      AND type_of_document NOT LIKE '%REIT%'
), annual AS (
    SELECT *, yr AS period, CASE WHEN fy THEN actual ELSE forecast END AS amount, 0 AS forward
    FROM reports WHERE (fy AND actual > 0) OR (NOT fy AND forecast > 0)
    UNION ALL
    SELECT *, printf('%04d',cast(yr AS int)+1) || substr(yr,5), next_div, 1
    FROM reports WHERE fy AND next_div > 0
), history AS (
    SELECT *, lag(amount) OVER w AS previous, lag(d) OVER w AS prev_date
    FROM annual WINDOW w AS (PARTITION BY code,period ORDER BY d,tm,disclosure_no,forward)
), comparisons AS (
    SELECT h.*, age, close, CASE WHEN fy THEN next_div ELSE forecast END AS dividend,
           CASE WHEN fy THEN next_div / actual END AS next_ratio,
           CASE WHEN prev_date >= date(d,'start of year','-16 months') AND NOT EXISTS (
               SELECT 1 FROM daily_prices z WHERE z.code=h.code AND z.date>prev_date
               AND z.date<=d AND abs(adj_factor-1) > 0.001
           ) THEN amount / previous END AS revision_ratio
    FROM history h JOIN calendar c ON c.date=d
    JOIN daily_prices p ON p.code=h.code AND p.date=d
    WHERE forward=0 AND age < :days AND close>0
), ranked AS (
    SELECT *, row_number() OVER (
        PARTITION BY code,d ORDER BY max(coalesce(next_ratio,0),coalesce(revision_ratio,0)) DESC,tm,disclosure_no
    ) AS ranking
    FROM comparisons WHERE dividend>0
), signals AS (
    SELECT *, max(coalesce(next_ratio,0),coalesce(revision_ratio,0)) AS ratio,
           (SELECT sum(turnover)/20.0 FROM daily_prices z
            WHERE z.code=r.code AND z.date BETWEEN
                (SELECT date FROM calendar WHERE age=r.age+19) AND r.d) AS turnover20
    FROM ranked r WHERE ranking=1 AND dividend / close >= 0.035 AND dividend / close < 0.15
)
SELECT s.code, name, d AS disclosed_date, age, close, dividend,
       CASE WHEN next_ratio=ratio THEN '来期予想' WHEN fy THEN '実績' ELSE '期中修正' END AS basis,
       CASE WHEN next_ratio=ratio THEN actual ELSE previous END AS before_dividend,
       CASE WHEN next_ratio=ratio THEN next_div ELSE amount END AS after_dividend,
       round((ratio-1)*100,2) AS raise_pct, round(dividend/close*100,2) AS yield_pct, turnover20
FROM signals s JOIN stocks USING(code)
WHERE ratio>=1.1 AND ratio<6 AND turnover20>=50000000
ORDER BY d DESC, yield_pct DESC, s.code
""")


@router.get("/screener/dividend-raises", response_model=DividendRaises, response_model_exclude_unset=True)
def dividend_raises(days: int = Query(20, ge=1, le=60), db: Session = Depends(get_session)):
    latest = db.query(func.max(DailyPrice.date)).scalar()
    rows = db.execute(_DIVIDEND_RAISES, {"days": days}).mappings().all()
    return {"date": latest.isoformat() if latest else None, "results": rows}
