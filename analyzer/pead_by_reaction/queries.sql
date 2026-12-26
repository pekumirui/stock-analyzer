-- =============================================================================
-- 反応日の上昇幅帯別 PEAD（決算後ドリフト）厳密 PIT 検証クエリ
-- 対象 DB: KabuKPI (Stock Analyzer) SQLite (db_query)
--
-- [検証設計 / 厳密 PIT 条件]
-- 1. 対象イベント: earnings_events の初回開示 (is_first = 1)、次回決算あり、
--    end_date >= d2（d1 の翌営業日）、return_1d > -99.0（欠損・異常値除外）
-- 2. 値付き判定: 反応日 d1 に出来高あり (dp1.volume > 0)、かつ d0 / d1 ともに
--    寄らずストップ高（高値=安値=終値=始値 かつ 前日比 +10% 超で出来高極少等ではなく、
--    厳密には dp.adj_open = dp.adj_high = dp.adj_low = dp.adj_close かつ前日比 >= +10%）ではない
-- 3. 基準日整合: e.base_date <= MIN(topix.date > e.disclosed_date)
-- 4. TOB 除外 (PIT): edinet_tender_offers の公表日 announced_date <= d2 かつ
--    決算開示日の前後 14 日以内（将来発表の TOB は先読み防止のため除外しない）
-- 5. 反応日リターン帯: r_d1 = (dp1.adj_close / dp0.adj_close - 1.0) * 100.0 を 8 帯に分類
-- 6. 測定リターン:
--    - mean_open (主指標・ルックアヘッドゼロ): d1 翌営業日 (d2) 始値買い → 次回決算前 (end_date) 終値、対 TOPIX 超過リターン (%)
--    - mean_close (感度確認): d1 終値買い → 次回決算前 (end_date) 終値、対 TOPIX 超過リターン (%)
-- 7. 統計量: mean, median, 1% trimmed mean (trim1), 最大値除外平均 (ex_max),
--    勝率 (win_pct), 開示日クラスタ数 (g_d), CR1 クラスタ頑健標準誤差 (se_cl_d), t 値 (t_cl_d)
-- =============================================================================


-- -----------------------------------------------------------------------------
-- Query 1: 2024-01-01 〜 2026-12-31（直近期間 / n = 40,648）
-- -----------------------------------------------------------------------------
WITH cal_nav AS (
  SELECT
    date AS d1,
    LAG(date, 1) OVER (ORDER BY date) AS d0,
    LEAD(date, 1) OVER (ORDER BY date) AS d2,
    close AS t1_c,
    LEAD(open, 1) OVER (ORDER BY date) AS t2_o
  FROM topix
),
base AS (
  SELECT
    e.code,
    e.disclosed_date,
    ((dp1.adj_close / dp0.adj_close) - 1.0) * 100.0 AS r_d1,
    ((e.base_price * (1.0 + e.return_to_next / 100.0)) / dp2.adj_open - tn.close / cp.t2_o) * 100.0 AS y,
    ((1.0 + e.return_to_next / 100.0) / (1.0 + e.return_1d / 100.0) - tn.close / cp.t1_c) * 100.0 AS y_close
  FROM earnings_events e
  JOIN cal_nav cp ON cp.d1 = e.base_date
  JOIN topix tn ON tn.date = e.end_date
  JOIN daily_prices dp0 ON dp0.code = e.code AND dp0.date = cp.d0
  JOIN daily_prices dp1 ON dp1.code = e.code AND dp1.date = cp.d1
  JOIN daily_prices dp2 ON dp2.code = e.code AND dp2.date = cp.d2
  WHERE e.is_first = 1
    AND e.disclosed_date >= '2024-01-01'
    AND e.disclosed_date <= '2026-12-31'
    AND e.next_disclosed_date IS NOT NULL
    AND e.end_date >= cp.d2
    AND e.return_1d IS NOT NULL
    AND e.return_to_next IS NOT NULL
    AND e.return_1d > -99.0
    AND e.base_price > 0
    AND dp0.adj_close > 0
    AND dp1.adj_close > 0
    AND dp2.adj_open > 0
    AND cp.t1_c > 0
    AND cp.t2_o > 0
    AND tn.close > 0
    -- d1 値付き & 寄らずS高除外
    AND dp1.volume > 0
    AND NOT (
      dp1.adj_open = dp1.adj_high
      AND dp1.adj_high = dp1.adj_low
      AND dp1.adj_low = dp1.adj_close
      AND dp1.adj_close >= dp0.adj_close * 1.10
    )
    AND NOT (
      dp0.adj_open = dp0.adj_high
      AND dp0.adj_high = dp0.adj_low
      AND dp0.adj_low = dp0.adj_close
      AND dp0.volume = 0
    )
    -- 基準日が初回反応日以前であることを保証
    AND e.base_date <= (SELECT MIN(t.date) FROM topix t WHERE t.date > e.disclosed_date)
    -- PIT TOB 除外（エントリー日 d2 までに公表済みの TOB のみ除外）
    AND NOT EXISTS (
      SELECT 1
      FROM edinet_tender_offers tob
      WHERE tob.target_code = e.code
        AND tob.announced_date <= cp.d2
        AND julianday(e.disclosed_date) - julianday(tob.announced_date) BETWEEN -14 AND 14
    )
),
bucketed AS (
  SELECT
    CASE
      WHEN r_d1 <= -10.0 THEN '1_<=-10%'
      WHEN r_d1 <= -5.0  THEN '2_-10to-5%'
      WHEN r_d1 <= -2.0  THEN '3_-5to-2%'
      WHEN r_d1 <   2.0  THEN '4_-2to+2%'
      WHEN r_d1 <   5.0  THEN '5_+2to+5%'
      WHEN r_d1 <  10.0  THEN '6_+5to+10%'
      WHEN r_d1 <  15.0  THEN '7_+10to+15%'
      ELSE                    '8_>=+15%_unlocked'
    END AS grp,
    disclosed_date,
    y,
    y_close
  FROM base
),
ranked AS (
  SELECT
    grp,
    disclosed_date,
    y,
    y_close,
    ROW_NUMBER() OVER (PARTITION BY grp ORDER BY y) AS rn,
    COUNT(*) OVER (PARTITION BY grp) AS cnt,
    AVG(y) OVER (PARTITION BY grp) AS mu
  FROM bucketed
),
cl_d AS (
  SELECT
    grp,
    disclosed_date,
    SUM(y - mu) AS s_d
  FROM ranked
  GROUP BY grp, disclosed_date
),
cl_stats AS (
  SELECT
    grp,
    COUNT(*) AS g_d,
    SUM(s_d * s_d) AS sum_s2
  FROM cl_d
  GROUP BY grp
)
SELECT
  r.grp,
  COUNT(*) AS n,
  ROUND(AVG(r.y), 3) AS mean_open,
  ROUND(AVG(r.y_close), 3) AS mean_close,
  ROUND(AVG(CASE WHEN r.rn IN ((r.cnt + 1) / 2, (r.cnt + 2) / 2) THEN r.y END), 3) AS median,
  ROUND(AVG(CASE WHEN r.rn > CAST(r.cnt * 0.01 AS INTEGER) AND r.rn <= r.cnt - CAST(r.cnt * 0.01 AS INTEGER) THEN r.y END), 3) AS trim1,
  ROUND(AVG(CASE WHEN r.rn < r.cnt THEN r.y END), 3) AS ex_max,
  ROUND(MAX(r.y), 2) AS max_y,
  SUM(CASE WHEN r.y > 0 THEN 1 ELSE 0 END) AS win_n,
  ROUND(100.0 * SUM(CASE WHEN r.y > 0 THEN 1 ELSE 0 END) / COUNT(*), 1) AS win_pct,
  c.g_d,
  ROUND(
    SQRT(
      (CAST(c.g_d AS REAL) / NULLIF(c.g_d - 1, 0))
      * (CAST(COUNT(*) - 1 AS REAL) / NULLIF(COUNT(*) - 1, 0))
      * (c.sum_s2 / (CAST(COUNT(*) AS REAL) * CAST(COUNT(*) AS REAL)))
    ), 3
  ) AS se_cl_d,
  ROUND(
    AVG(r.y) / NULLIF(
      SQRT(
        (CAST(c.g_d AS REAL) / NULLIF(c.g_d - 1, 0))
        * (c.sum_s2 / (CAST(COUNT(*) AS REAL) * CAST(COUNT(*) AS REAL)))
      ), 0
    ), 2
  ) AS t_cl_d
FROM ranked r
JOIN cl_stats c ON c.grp = r.grp
GROUP BY r.grp
ORDER BY r.grp;


-- -----------------------------------------------------------------------------
-- Query 2: 2017-01-01 〜 2023-12-31（比較期間 / n = 99,855）
-- ※ Query 1 と完全に同一ロジック、disclosed_date の期間フィルタのみ変更
-- -----------------------------------------------------------------------------
WITH cal_nav AS (
  SELECT
    date AS d1,
    LAG(date, 1) OVER (ORDER BY date) AS d0,
    LEAD(date, 1) OVER (ORDER BY date) AS d2,
    close AS t1_c,
    LEAD(open, 1) OVER (ORDER BY date) AS t2_o
  FROM topix
),
base AS (
  SELECT
    e.code,
    e.disclosed_date,
    ((dp1.adj_close / dp0.adj_close) - 1.0) * 100.0 AS r_d1,
    ((e.base_price * (1.0 + e.return_to_next / 100.0)) / dp2.adj_open - tn.close / cp.t2_o) * 100.0 AS y,
    ((1.0 + e.return_to_next / 100.0) / (1.0 + e.return_1d / 100.0) - tn.close / cp.t1_c) * 100.0 AS y_close
  FROM earnings_events e
  JOIN cal_nav cp ON cp.d1 = e.base_date
  JOIN topix tn ON tn.date = e.end_date
  JOIN daily_prices dp0 ON dp0.code = e.code AND dp0.date = cp.d0
  JOIN daily_prices dp1 ON dp1.code = e.code AND dp1.date = cp.d1
  JOIN daily_prices dp2 ON dp2.code = e.code AND dp2.date = cp.d2
  WHERE e.is_first = 1
    AND e.disclosed_date >= '2017-01-01'
    AND e.disclosed_date <= '2023-12-31'
    AND e.next_disclosed_date IS NOT NULL
    AND e.end_date >= cp.d2
    AND e.return_1d IS NOT NULL
    AND e.return_to_next IS NOT NULL
    AND e.return_1d > -99.0
    AND e.base_price > 0
    AND dp0.adj_close > 0
    AND dp1.adj_close > 0
    AND dp2.adj_open > 0
    AND cp.t1_c > 0
    AND cp.t2_o > 0
    AND tn.close > 0
    AND dp1.volume > 0
    AND NOT (
      dp1.adj_open = dp1.adj_high
      AND dp1.adj_high = dp1.adj_low
      AND dp1.adj_low = dp1.adj_close
      AND dp1.adj_close >= dp0.adj_close * 1.10
    )
    AND NOT (
      dp0.adj_open = dp0.adj_high
      AND dp0.adj_high = dp0.adj_low
      AND dp0.adj_low = dp0.adj_close
      AND dp0.volume = 0
    )
    AND e.base_date <= (SELECT MIN(t.date) FROM topix t WHERE t.date > e.disclosed_date)
    AND NOT EXISTS (
      SELECT 1
      FROM edinet_tender_offers tob
      WHERE tob.target_code = e.code
        AND tob.announced_date <= cp.d2
        AND julianday(e.disclosed_date) - julianday(tob.announced_date) BETWEEN -14 AND 14
    )
),
bucketed AS (
  SELECT
    CASE
      WHEN r_d1 <= -10.0 THEN '1_<=-10%'
      WHEN r_d1 <= -5.0  THEN '2_-10to-5%'
      WHEN r_d1 <= -2.0  THEN '3_-5to-2%'
      WHEN r_d1 <   2.0  THEN '4_-2to+2%'
      WHEN r_d1 <   5.0  THEN '5_+2to+5%'
      WHEN r_d1 <  10.0  THEN '6_+5to+10%'
      WHEN r_d1 <  15.0  THEN '7_+10to+15%'
      ELSE                    '8_>=+15%_unlocked'
    END AS grp,
    disclosed_date,
    y,
    y_close
  FROM base
),
ranked AS (
  SELECT
    grp,
    disclosed_date,
    y,
    y_close,
    ROW_NUMBER() OVER (PARTITION BY grp ORDER BY y) AS rn,
    COUNT(*) OVER (PARTITION BY grp) AS cnt,
    AVG(y) OVER (PARTITION BY grp) AS mu
  FROM bucketed
),
cl_d AS (
  SELECT
    grp,
    disclosed_date,
    SUM(y - mu) AS s_d
  FROM ranked
  GROUP BY grp, disclosed_date
),
cl_stats AS (
  SELECT
    grp,
    COUNT(*) AS g_d,
    SUM(s_d * s_d) AS sum_s2
  FROM cl_d
  GROUP BY grp
)
SELECT
  r.grp,
  COUNT(*) AS n,
  ROUND(AVG(r.y), 3) AS mean_open,
  ROUND(AVG(r.y_close), 3) AS mean_close,
  ROUND(AVG(CASE WHEN r.rn IN ((r.cnt + 1) / 2, (r.cnt + 2) / 2) THEN r.y END), 3) AS median,
  ROUND(AVG(CASE WHEN r.rn > CAST(r.cnt * 0.01 AS INTEGER) AND r.rn <= r.cnt - CAST(r.cnt * 0.01 AS INTEGER) THEN r.y END), 3) AS trim1,
  ROUND(AVG(CASE WHEN r.rn < r.cnt THEN r.y END), 3) AS ex_max,
  ROUND(MAX(r.y), 2) AS max_y,
  SUM(CASE WHEN r.y > 0 THEN 1 ELSE 0 END) AS win_n,
  ROUND(100.0 * SUM(CASE WHEN r.y > 0 THEN 1 ELSE 0 END) / COUNT(*), 1) AS win_pct,
  c.g_d,
  ROUND(
    SQRT(
      (CAST(c.g_d AS REAL) / NULLIF(c.g_d - 1, 0))
      * (CAST(COUNT(*) - 1 AS REAL) / NULLIF(COUNT(*) - 1, 0))
      * (c.sum_s2 / (CAST(COUNT(*) AS REAL) * CAST(COUNT(*) AS REAL)))
    ), 3
  ) AS se_cl_d,
  ROUND(
    AVG(r.y) / NULLIF(
      SQRT(
        (CAST(c.g_d AS REAL) / NULLIF(c.g_d - 1, 0))
        * (c.sum_s2 / (CAST(COUNT(*) AS REAL) * CAST(COUNT(*) AS REAL)))
      ), 0
    ), 2
  ) AS t_cl_d
FROM ranked r
JOIN cl_stats c ON c.grp = r.grp
GROUP BY r.grp
ORDER BY r.grp;
