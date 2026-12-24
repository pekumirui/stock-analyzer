-- ============================================================================
-- 決算後の寄らずストップ高・初寄り買い 検証用 SQL 集（SQLite / KabuKPI MCP 用）
-- 対象期間: 2016-12-26 〜 2026-12-23
-- 使い方:
--   各セクション（Q1〜Q6）は単独で完結する WITH 句になっているため、
--   そのまま KabuKPI MCP の db_query や sqlite3 -readonly stock.db に流せます。
-- 注意:
--   SQLite 標準関数のみで構成しています（中央値は PERCENT_RANK / ウィンドウ関数で算出）。
-- ============================================================================


-- ----------------------------------------------------------------------------
-- Q1. 全体パフォーマンス（保有期間別: 0d / 5d / 20d / 60d / 次回決算まで, TOB除外）
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.disclosed_time,
        e.end_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2016-12-26' AND '2026-12-23'
      AND NOT EXISTS (
          SELECT 1
          FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND ABS(julianday(t.announced_date) - julianday(e.disclosed_date)) <= 14
      )
),
ev_idx AS (
    SELECT
        ev.*,
        c1.idx AS d1_idx,
        c0.date AS d0
    FROM ev
    JOIN cal c1 ON c1.date = ev.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
),
entries AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.d0,
        e.d1,
        e.d1_idx,
        e.end_date,
        (
            SELECT MIN(dp2.date)
            FROM daily_prices dp2
            WHERE dp2.code = e.code
              AND dp2.date > e.d1
              AND dp2.adj_open > 0
              AND NOT (
                  dp2.upper_limit = 1
                  AND dp2.open = dp2.high
                  AND dp2.high = dp2.low
                  AND dp2.low = dp2.close
              )
        ) AS entry_date,
        dp1.upper_limit AS d1_ul,
        dp1.open AS d1_o,
        dp1.high AS d1_h,
        dp1.low AS d1_l,
        dp1.close AS d1_c,
        dp1.volume AS d1_v
    FROM ev_idx e
    LEFT JOIN daily_prices dp1 ON dp1.code = e.code AND dp1.date = e.d1
),
locked AS (
    SELECT
        en.code,
        en.disclosed_date,
        en.d0,
        en.d1,
        en.entry_date,
        ce.idx AS entry_idx,
        ce.idx - en.d1_idx AS locked_days,
        en.end_date,
        dp0.adj_close AS p0,
        dpe.adj_open AS pe_open,
        dpe.adj_close AS pe_close,
        (dpe.adj_open / dp0.adj_close - 1.0) * 100.0 AS gap_pct,
        te.open AS tpx_open,
        te.close AS tpx_0d
    FROM entries en
    JOIN cal ce ON ce.date = en.entry_date
    JOIN daily_prices dp0 ON dp0.code = en.code AND dp0.date = en.d0 AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = en.code AND dpe.date = en.entry_date AND dpe.adj_open > 0
    JOIN topix te ON te.date = en.entry_date AND te.open > 0
    WHERE (
        en.d1_ul = 1 AND en.d1_o = en.d1_h AND en.d1_h = en.d1_l AND en.d1_l = en.d1_c
    ) OR (
        (en.d1_v IS NULL OR en.d1_v = 0)
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
),
returns AS (
    SELECT
        l.code,
        l.disclosed_date,
        substr(l.disclosed_date, 1, 4) AS yr,
        l.locked_days,
        l.gap_pct,
        (l.pe_close / l.pe_open - 1.0) * 100.0 AS r0,
        (l.tpx_0d / l.tpx_open - 1.0) * 100.0 AS t0,
        (dp5.adj_close / l.pe_open - 1.0) * 100.0 AS r5,
        (t5.close / l.tpx_open - 1.0) * 100.0 AS t5,
        (dp20.adj_close / l.pe_open - 1.0) * 100.0 AS r20,
        (t20.close / l.tpx_open - 1.0) * 100.0 AS t20,
        (dp60.adj_close / l.pe_open - 1.0) * 100.0 AS r60,
        (t60.close / l.tpx_open - 1.0) * 100.0 AS t60,
        (dpn.adj_close / l.pe_open - 1.0) * 100.0 AS rn,
        (tn.close / l.tpx_open - 1.0) * 100.0 AS tn
    FROM locked l
    LEFT JOIN cal c5 ON c5.idx = l.entry_idx + 5
    LEFT JOIN daily_prices dp5 ON dp5.code = l.code AND dp5.date = c5.date
    LEFT JOIN topix t5 ON t5.date = c5.date
    LEFT JOIN cal c20 ON c20.idx = l.entry_idx + 20
    LEFT JOIN daily_prices dp20 ON dp20.code = l.code AND dp20.date = c20.date
    LEFT JOIN topix t20 ON t20.date = c20.date
    LEFT JOIN cal c60 ON c60.idx = l.entry_idx + 60
    LEFT JOIN daily_prices dp60 ON dp60.code = l.code AND dp60.date = c60.date
    LEFT JOIN topix t60 ON t60.date = c60.date
    LEFT JOIN daily_prices dpn ON dpn.code = l.code AND dpn.date = l.end_date
    LEFT JOIN topix tn ON tn.date = l.end_date
),
long_alpha AS (
    SELECT '0d' AS horizon, r0 AS stock_ret, t0 AS tpx_ret, r0 - t0 AS alpha FROM returns WHERE r0 IS NOT NULL AND t0 IS NOT NULL
    UNION ALL
    SELECT '5d', r5, t5, r5 - t5 FROM returns WHERE r5 IS NOT NULL AND t5 IS NOT NULL
    UNION ALL
    SELECT '20d', r20, t20, r20 - t20 FROM returns WHERE r20 IS NOT NULL AND t20 IS NOT NULL
    UNION ALL
    SELECT '60d', r60, t60, r60 - t60 FROM returns WHERE r60 IS NOT NULL AND t60 IS NOT NULL
    UNION ALL
    SELECT 'next', rn, tn, rn - tn FROM returns WHERE rn IS NOT NULL AND tn IS NOT NULL
),
ranked AS (
    SELECT
        horizon,
        stock_ret,
        tpx_ret,
        alpha,
        ROW_NUMBER() OVER (PARTITION BY horizon ORDER BY alpha) AS rn,
        COUNT(*) OVER (PARTITION BY horizon) AS cnt
    FROM long_alpha
)
SELECT
    horizon,
    COUNT(*) AS n,
    ROUND(AVG(stock_ret), 2) AS avg_stock_pct,
    ROUND(AVG(tpx_ret), 2) AS avg_tpx_pct,
    ROUND(AVG(alpha), 2) AS avg_alpha_pct,
    ROUND(AVG(CASE WHEN rn > cnt * 0.01 AND rn <= cnt * 0.99 THEN alpha END), 2) AS trim1_avg_alpha_pct,
    ROUND(AVG(CASE WHEN rn IN ((cnt + 1) / 2, (cnt + 2) / 2) THEN alpha END), 2) AS median_alpha_pct,
    ROUND(100.0 * AVG(CASE WHEN alpha > 0 THEN 1.0 ELSE 0.0 END), 1) AS win_rate_pct
FROM ranked
GROUP BY horizon;


-- ----------------------------------------------------------------------------
-- Q2. 連続寄らず日数別・ギャップ幅別・年次推移（TOB除外）
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.end_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2016-12-26' AND '2026-12-23'
      AND NOT EXISTS (
          SELECT 1
          FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND ABS(julianday(t.announced_date) - julianday(e.disclosed_date)) <= 14
      )
),
base AS (
    SELECT
        ev.code,
        substr(ev.disclosed_date, 1, 4) AS yr,
        ce.idx - c1.idx AS locked_days,
        (dpe.adj_open / dp0.adj_close - 1.0) * 100.0 AS gap_pct,
        (dp20.adj_close / dpe.adj_open - t20.close / te.open) * 100.0 AS a20,
        (dp60.adj_close / dpe.adj_open - t60.close / te.open) * 100.0 AS a60,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS anext
    FROM ev
    JOIN cal c1 ON c1.date = ev.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN daily_prices dp1 ON dp1.code = ev.code AND dp1.date = ev.d1
    JOIN cal ce ON ce.date = (
        SELECT MIN(dp2.date)
        FROM daily_prices dp2
        WHERE dp2.code = ev.code
          AND dp2.date > ev.d1
          AND dp2.adj_open > 0
          AND NOT (
              dp2.upper_limit = 1
              AND dp2.open = dp2.high
              AND dp2.high = dp2.low
              AND dp2.low = dp2.close
          )
    )
    JOIN daily_prices dp0 ON dp0.code = ev.code AND dp0.date = c0.date AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = ev.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    LEFT JOIN cal c20 ON c20.idx = ce.idx + 20
    LEFT JOIN daily_prices dp20 ON dp20.code = ev.code AND dp20.date = c20.date
    LEFT JOIN topix t20 ON t20.date = c20.date
    LEFT JOIN cal c60 ON c60.idx = ce.idx + 60
    LEFT JOIN daily_prices dp60 ON dp60.code = ev.code AND dp60.date = c60.date
    LEFT JOIN topix t60 ON t60.date = c60.date
    LEFT JOIN daily_prices dpn ON dpn.code = ev.code AND dpn.date = ev.end_date
    LEFT JOIN topix tn ON tn.date = ev.end_date
    WHERE (
        dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close
    ) OR (
        (dp1.volume IS NULL OR dp1.volume = 0)
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
)
SELECT
    'year' AS group_type,
    yr AS bucket,
    COUNT(*) AS n,
    ROUND(AVG(a20), 2) AS avg_a20,
    ROUND(AVG(a60), 2) AS avg_a60,
    ROUND(AVG(anext), 2) AS avg_anext
FROM base
GROUP BY yr
UNION ALL
SELECT
    'locked_days' AS group_type,
    CASE WHEN locked_days = 1 THEN '1d' ELSE '2d+' END AS bucket,
    COUNT(*) AS n,
    ROUND(AVG(a20), 2),
    ROUND(AVG(a60), 2),
    ROUND(AVG(anext), 2)
FROM base
GROUP BY CASE WHEN locked_days = 1 THEN '1d' ELSE '2d+' END
UNION ALL
SELECT
    'gap_band' AS group_type,
    CASE
        WHEN gap_pct < 20 THEN '<20%'
        WHEN gap_pct < 30 THEN '20-30%'
        WHEN gap_pct < 50 THEN '30-50%'
        ELSE '50%+'
    END AS bucket,
    COUNT(*) AS n,
    ROUND(AVG(a20), 2),
    ROUND(AVG(a60), 2),
    ROUND(AVG(anext), 2)
FROM base
GROUP BY CASE
    WHEN gap_pct < 20 THEN '<20%'
    WHEN gap_pct < 30 THEN '20-30%'
    WHEN gap_pct < 50 THEN '30-50%'
    ELSE '50%+'
END;


-- ----------------------------------------------------------------------------
-- Q3. 2017〜2023年 vs 2024〜2026年 市場区分別・時価総額帯別の分解
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.end_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
      AND NOT EXISTS (
          SELECT 1
          FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND ABS(julianday(t.announced_date) - julianday(e.disclosed_date)) <= 14
      )
),
base AS (
    SELECT
        CASE WHEN ev.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS era,
        CASE
            WHEN s.market LIKE '%プライム%' OR s.market LIKE '%一部%' OR s.market LIKE '%第一部%' THEN 'プライム系'
            WHEN s.market LIKE '%グロース%' OR s.market LIKE '%マザーズ%' THEN 'グロース系'
            ELSE 'スタンダード系'
        END AS mkt_group,
        CASE
            WHEN dp0.market_cap < 1e10 THEN '100億円未満'
            WHEN dp0.market_cap < 3e10 THEN '100-300億円'
            WHEN dp0.market_cap < 1e11 THEN '300-1000億円'
            ELSE '1000億円以上'
        END AS mcap_band,
        (dpe.adj_open / dp0.adj_close - 1.0) * 100.0 AS gap_pct,
        (dp20.adj_close / dpe.adj_open - t20.close / te.open) * 100.0 AS a20,
        (dp60.adj_close / dpe.adj_open - t60.close / te.open) * 100.0 AS a60,
        (dpn.adj_close / dpe.adj_open - 1.0) * 100.0 AS rnext,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS anext
    FROM ev
    JOIN stocks s ON s.code = ev.code
    JOIN cal c1 ON c1.date = ev.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN daily_prices dp1 ON dp1.code = ev.code AND dp1.date = ev.d1
    JOIN cal ce ON ce.date = (
        SELECT MIN(dp2.date)
        FROM daily_prices dp2
        WHERE dp2.code = ev.code
          AND dp2.date > ev.d1
          AND dp2.adj_open > 0
          AND NOT (
              dp2.upper_limit = 1
              AND dp2.open = dp2.high
              AND dp2.high = dp2.low
              AND dp2.low = dp2.close
          )
    )
    JOIN daily_prices dp0 ON dp0.code = ev.code AND dp0.date = c0.date AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = ev.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    LEFT JOIN cal c20 ON c20.idx = ce.idx + 20
    LEFT JOIN daily_prices dp20 ON dp20.code = ev.code AND dp20.date = c20.date
    LEFT JOIN topix t20 ON t20.date = c20.date
    LEFT JOIN cal c60 ON c60.idx = ce.idx + 60
    LEFT JOIN daily_prices dp60 ON dp60.code = ev.code AND dp60.date = c60.date
    LEFT JOIN topix t60 ON t60.date = c60.date
    LEFT JOIN daily_prices dpn ON dpn.code = ev.code AND dpn.date = ev.end_date
    LEFT JOIN topix tn ON tn.date = ev.end_date
    WHERE (
        dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close
    ) OR (
        (dp1.volume IS NULL OR dp1.volume = 0)
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
)
SELECT
    'market' AS dim,
    mkt_group AS bucket,
    era,
    COUNT(*) AS n,
    ROUND(AVG(gap_pct), 1) AS avg_gap,
    ROUND(AVG(a20), 2) AS avg_a20,
    ROUND(AVG(a60), 2) AS avg_a60,
    ROUND(AVG(anext), 2) AS avg_anext,
    ROUND(AVG(rnext), 2) AS avg_rnext,
    ROUND(100.0 * AVG(CASE WHEN anext > 0 THEN 1.0 ELSE 0.0 END), 1) AS win_rate
FROM base
GROUP BY mkt_group, era
UNION ALL
SELECT
    'mcap' AS dim,
    mcap_band AS bucket,
    era,
    COUNT(*) AS n,
    ROUND(AVG(gap_pct), 1),
    ROUND(AVG(a20), 2),
    ROUND(AVG(a60), 2),
    ROUND(AVG(anext), 2),
    ROUND(AVG(rnext), 2),
    ROUND(100.0 * AVG(CASE WHEN anext > 0 THEN 1.0 ELSE 0.0 END), 1)
FROM base
GROUP BY mcap_band, era;


-- ----------------------------------------------------------------------------
-- Q4. 小型株・信用/貸借銘柄別のGU幅と寄り天率の推移
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev AS (
    SELECT
        e.code,
        e.disclosed_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
      AND NOT EXISTS (
          SELECT 1
          FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND ABS(julianday(t.announced_date) - julianday(e.disclosed_date)) <= 14
      )
),
base AS (
    SELECT
        CASE WHEN ev.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS era,
        CASE WHEN dp0.market_cap < 3e10 THEN '小型(300億未満)' ELSE '中大型(300億以上)' END AS size_group,
        CASE WHEN s.margin_type LIKE '%貸借%' THEN '貸借(空売可)' ELSE '信用のみ(空売不可)' END AS margin_group,
        (dpe.adj_open / dp0.adj_close - 1.0) * 100.0 AS total_gu,
        (dpe.adj_open / dp_prev.adj_close - 1.0) * 100.0 AS next_day_gu,
        (dpe.adj_close / dpe.adj_open - 1.0) * 100.0 AS intraday_ret,
        CASE WHEN dpe.adj_high <= dpe.adj_open * 1.01 AND dpe.adj_close < dpe.adj_open THEN 1.0 ELSE 0.0 END AS is_yoriten,
        CASE WHEN dpe.adj_high = dpe.adj_open THEN 1.0 ELSE 0.0 END AS is_full_yoriten,
        CASE WHEN (dpe.adj_close / dpe.adj_open - 1.0) <= -0.05 THEN 1.0 ELSE 0.0 END AS is_big_red,
        (dp5.adj_close / dpe.adj_open - t5.close / te.open) * 100.0 AS a5
    FROM ev
    JOIN stocks s ON s.code = ev.code
    JOIN cal c1 ON c1.date = ev.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN daily_prices dp1 ON dp1.code = ev.code AND dp1.date = ev.d1
    JOIN cal ce ON ce.date = (
        SELECT MIN(dp2.date)
        FROM daily_prices dp2
        WHERE dp2.code = ev.code
          AND dp2.date > ev.d1
          AND dp2.adj_open > 0
          AND NOT (
              dp2.upper_limit = 1
              AND dp2.open = dp2.high
              AND dp2.high = dp2.low
              AND dp2.low = dp2.close
          )
    )
    JOIN cal cp ON cp.idx = ce.idx - 1
    JOIN daily_prices dp0 ON dp0.code = ev.code AND dp0.date = c0.date AND dp0.adj_close > 0
    LEFT JOIN daily_prices dp_prev ON dp_prev.code = ev.code AND dp_prev.date = cp.date AND dp_prev.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = ev.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    LEFT JOIN cal c5 ON c5.idx = ce.idx + 5
    LEFT JOIN daily_prices dp5 ON dp5.code = ev.code AND dp5.date = c5.date
    LEFT JOIN topix t5 ON t5.date = c5.date
    WHERE (
        dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close
    ) OR (
        (dp1.volume IS NULL OR dp1.volume = 0)
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
)
SELECT
    size_group AS segment,
    era,
    COUNT(*) AS n,
    ROUND(AVG(total_gu), 1) AS total_gu,
    ROUND(AVG(next_day_gu), 1) AS next_day_gu,
    ROUND(AVG(intraday_ret), 2) AS intraday_ret,
    ROUND(100.0 * AVG(is_yoriten), 1) AS yoriten_pct,
    ROUND(100.0 * AVG(is_full_yoriten), 1) AS full_yoriten_pct,
    ROUND(100.0 * AVG(is_big_red), 1) AS big_red_pct,
    ROUND(AVG(a5), 2) AS avg_a5
FROM base
GROUP BY size_group, era
UNION ALL
SELECT
    margin_group AS segment,
    era,
    COUNT(*),
    ROUND(AVG(total_gu), 1),
    ROUND(AVG(next_day_gu), 1),
    ROUND(AVG(intraday_ret), 2),
    ROUND(100.0 * AVG(is_yoriten), 1),
    ROUND(100.0 * AVG(is_full_yoriten), 1),
    ROUND(100.0 * AVG(is_big_red), 1),
    ROUND(AVG(a5), 2)
FROM base
WHERE era = '2024-2026'
GROUP BY margin_group, era;


-- ----------------------------------------------------------------------------
-- Q5. 複合フィルター検証（出来高倍率あり / なし, 2024〜2026年 vs 2017〜2023年）
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.end_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
      AND NOT EXISTS (
          SELECT 1
          FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND ABS(julianday(t.announced_date) - julianday(e.disclosed_date)) <= 14
      )
),
stmt_cur AS (
    SELECT
        s.code,
        s.disclosed_date,
        MAX(s.fy_operating_profit) AS fy_op,
        MAX(s.fy_eps) AS fy_eps,
        (
            SELECT sp.fy_operating_profit
            FROM statements sp
            WHERE sp.code = s.code
              AND sp.disclosed_date < s.disclosed_date
              AND sp.fiscal_year_end = s.fiscal_year_end
              AND sp.fy_operating_profit IS NOT NULL
            ORDER BY sp.disclosed_date DESC
            LIMIT 1
        ) AS prev_fy_op
    FROM statements s
    WHERE s.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
    GROUP BY s.code, s.disclosed_date
),
feat AS (
    SELECT
        CASE WHEN ev.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS era,
        ce.idx - c1.idx AS locked_days,
        (dpe.adj_open / dp0.adj_close - 1.0) * 100.0 AS gap_pct,
        CASE WHEN sc.fy_op IS NOT NULL AND sc.prev_fy_op IS NOT NULL AND sc.fy_op > sc.prev_fy_op THEN 1 ELSE 0 END AS is_up_rev,
        CASE WHEN sc.fy_eps > 0 THEN dpe.adj_open / sc.fy_eps END AS entry_per,
        CASE
            WHEN (
                SELECT AVG(dpv.adj_volume)
                FROM daily_prices dpv
                JOIN cal cv ON cv.date = dpv.date
                WHERE dpv.code = ev.code AND cv.idx BETWEEN c0.idx - 19 AND c0.idx
            ) > 0
            THEN dpe.adj_volume / (
                SELECT AVG(dpv.adj_volume)
                FROM daily_prices dpv
                JOIN cal cv ON cv.date = dpv.date
                WHERE dpv.code = ev.code AND cv.idx BETWEEN c0.idx - 19 AND c0.idx
            )
        END AS vol_ratio,
        (dp0.adj_close / dp60p.adj_close - 1.0) * 100.0 AS pre_3m_ret,
        (dp20.adj_close / dpe.adj_open - t20.close / te.open) * 100.0 AS a20,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS anext
    FROM ev
    JOIN cal c1 ON c1.date = ev.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN cal c60p ON c60p.idx = c0.idx - 60
    LEFT JOIN daily_prices dp1 ON dp1.code = ev.code AND dp1.date = ev.d1
    JOIN cal ce ON ce.date = (
        SELECT MIN(dp2.date)
        FROM daily_prices dp2
        WHERE dp2.code = ev.code
          AND dp2.date > ev.d1
          AND dp2.adj_open > 0
          AND NOT (
              dp2.upper_limit = 1
              AND dp2.open = dp2.high
              AND dp2.high = dp2.low
              AND dp2.low = dp2.close
          )
    )
    JOIN daily_prices dp0 ON dp0.code = ev.code AND dp0.date = c0.date AND dp0.adj_close > 0
    LEFT JOIN daily_prices dp60p ON dp60p.code = ev.code AND dp60p.date = c60p.date AND dp60p.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = ev.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    LEFT JOIN cal c20 ON c20.idx = ce.idx + 20
    LEFT JOIN daily_prices dp20 ON dp20.code = ev.code AND dp20.date = c20.date
    LEFT JOIN topix t20 ON t20.date = c20.date
    LEFT JOIN daily_prices dpn ON dpn.code = ev.code AND dpn.date = ev.end_date
    LEFT JOIN topix tn ON tn.date = ev.end_date
    LEFT JOIN stmt_cur sc ON sc.code = ev.code AND sc.disclosed_date = ev.disclosed_date
    WHERE (
        dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close
    ) OR (
        (dp1.volume IS NULL OR dp1.volume = 0)
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
),
buckets AS (
    SELECT 'up_rev_and_per_lt30' AS rule, era, a20, anext FROM feat
    WHERE anext IS NOT NULL AND is_up_rev = 1 AND entry_per > 0 AND entry_per < 30
    UNION ALL
    SELECT 'up_rev_per_lt30_pre3m_ge0', era, a20, anext FROM feat
    WHERE anext IS NOT NULL AND is_up_rev = 1 AND entry_per > 0 AND entry_per < 30 AND pre_3m_ret >= 0
    UNION ALL
    SELECT 'up_rev_per_lt30_vol_lt30', era, a20, anext FROM feat
    WHERE anext IS NOT NULL AND is_up_rev = 1 AND entry_per > 0 AND entry_per < 30 AND vol_ratio < 30
    UNION ALL
    SELECT 'full_4_filters', era, a20, anext FROM feat
    WHERE anext IS NOT NULL AND is_up_rev = 1 AND entry_per > 0 AND entry_per < 30 AND vol_ratio < 30 AND pre_3m_ret >= 0
),
ranked AS (
    SELECT
        rule,
        era,
        a20,
        anext,
        ROW_NUMBER() OVER (PARTITION BY rule, era ORDER BY anext) AS rn,
        COUNT(*) OVER (PARTITION BY rule, era) AS cnt
    FROM buckets
)
SELECT
    rule,
    era,
    COUNT(*) AS n,
    ROUND(AVG(a20), 2) AS avg_a20,
    ROUND(AVG(anext), 2) AS avg_anext,
    ROUND(AVG(CASE WHEN rn IN ((cnt + 1) / 2, (cnt + 2) / 2) THEN anext END), 2) AS med_anext,
    ROUND(100.0 * AVG(CASE WHEN anext > 0 THEN 1.0 ELSE 0.0 END), 1) AS win_rate
FROM ranked
GROUP BY rule, era
ORDER BY rule, era;


-- ----------------------------------------------------------------------------
-- Q6. 決算Q別（1Q / 2Q / 3Q / FY）、2Q/3Q上方修正有無、FY来期営業利益予想別
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.end_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
      AND NOT EXISTS (
          SELECT 1
          FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND ABS(julianday(t.announced_date) - julianday(e.disclosed_date)) <= 14
      )
),
stmt_q AS (
    SELECT
        s.code,
        s.disclosed_date,
        MAX(s.type_of_period) AS q_type,
        MAX(s.operating_profit) AS actual_op,
        MAX(s.fy_operating_profit) AS fy_op,
        MAX(CAST(json_extract(s.raw_json, '$.NxFOP') AS REAL)) AS nx_fop,
        (
            SELECT sp.fy_operating_profit
            FROM statements sp
            WHERE sp.code = s.code
              AND sp.disclosed_date < s.disclosed_date
              AND sp.fiscal_year_end = s.fiscal_year_end
              AND sp.fy_operating_profit IS NOT NULL
            ORDER BY sp.disclosed_date DESC
            LIMIT 1
        ) AS prev_fy_op
    FROM statements s
    WHERE s.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
      AND s.type_of_period IN ('1Q', '2Q', '3Q', 'FY')
    GROUP BY s.code, s.disclosed_date
),
base AS (
    SELECT
        CASE WHEN ev.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS era,
        sq.q_type,
        CASE WHEN sq.fy_op IS NOT NULL AND sq.prev_fy_op IS NOT NULL AND sq.fy_op > sq.prev_fy_op THEN 1 ELSE 0 END AS is_up_rev,
        CASE
            WHEN sq.q_type != 'FY' THEN NULL
            WHEN sq.nx_fop IS NULL THEN '来期予想非開示'
            WHEN sq.actual_op IS NULL OR sq.actual_op <= 0 THEN '前期赤字・黒字転換系'
            WHEN (sq.nx_fop / sq.actual_op - 1.0) >= 0.40 THEN '来期大幅増益(+40%以上)'
            WHEN (sq.nx_fop / sq.actual_op - 1.0) >= 0.15 THEN '来期増益(+15〜40%)'
            ELSE 'その他(+15%未満)'
        END AS fy_guide_band,
        (dpe.adj_open / dp0.adj_close - 1.0) * 100.0 AS gap_pct,
        (dp20.adj_close / dpe.adj_open - t20.close / te.open) * 100.0 AS a20,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS anext
    FROM ev
    JOIN stmt_q sq ON sq.code = ev.code AND sq.disclosed_date = ev.disclosed_date
    JOIN cal c1 ON c1.date = ev.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN daily_prices dp1 ON dp1.code = ev.code AND dp1.date = ev.d1
    JOIN cal ce ON ce.date = (
        SELECT MIN(dp2.date)
        FROM daily_prices dp2
        WHERE dp2.code = ev.code
          AND dp2.date > ev.d1
          AND dp2.adj_open > 0
          AND NOT (
              dp2.upper_limit = 1
              AND dp2.open = dp2.high
              AND dp2.high = dp2.low
              AND dp2.low = dp2.close
          )
    )
    JOIN daily_prices dp0 ON dp0.code = ev.code AND dp0.date = c0.date AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = ev.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    LEFT JOIN cal c20 ON c20.idx = ce.idx + 20
    LEFT JOIN daily_prices dp20 ON dp20.code = ev.code AND dp20.date = c20.date
    LEFT JOIN topix t20 ON t20.date = c20.date
    LEFT JOIN daily_prices dpn ON dpn.code = ev.code AND dpn.date = ev.end_date
    LEFT JOIN topix tn ON tn.date = ev.end_date
    WHERE (
        dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close
    ) OR (
        (dp1.volume IS NULL OR dp1.volume = 0)
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
),
labeled AS (
    SELECT 'quarter' AS dim, q_type AS bucket, era, gap_pct, a20, anext FROM base WHERE anext IS NOT NULL
    UNION ALL
    SELECT 'q_x_rev', q_type || '_rev_' || is_up_rev, era, gap_pct, a20, anext FROM base
    WHERE anext IS NOT NULL AND q_type IN ('2Q', '3Q')
    UNION ALL
    SELECT 'fy_guidance', fy_guide_band, era, gap_pct, a20, anext FROM base
    WHERE anext IS NOT NULL AND q_type = 'FY'
),
ranked AS (
    SELECT
        dim,
        bucket,
        era,
        gap_pct,
        a20,
        anext,
        ROW_NUMBER() OVER (PARTITION BY dim, bucket, era ORDER BY anext) AS rn,
        COUNT(*) OVER (PARTITION BY dim, bucket, era) AS cnt
    FROM labeled
)
SELECT
    dim,
    bucket,
    era,
    COUNT(*) AS n,
    ROUND(AVG(gap_pct), 1) AS avg_gap,
    ROUND(AVG(a20), 2) AS avg_a20,
    ROUND(AVG(anext), 2) AS avg_anext,
    ROUND(AVG(CASE WHEN rn IN ((cnt + 1) / 2, (cnt + 2) / 2) THEN anext END), 2) AS med_anext,
    ROUND(100.0 * AVG(CASE WHEN anext > 0 THEN 1.0 ELSE 0.0 END), 1) AS win_rate
FROM ranked
GROUP BY dim, bucket, era
ORDER BY dim, bucket, era;
