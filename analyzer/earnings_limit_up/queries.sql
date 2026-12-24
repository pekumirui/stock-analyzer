-- ============================================================================
-- 決算後の寄らずストップ高・初寄り買い 厳密 PIT 再検証用 SQL 集
-- （SQLite / KabuKPI MCP db_query 用）
-- 対象期間: 2017-01-01 〜 2026-12-23
-- 修正点（PR #2445 レビュー反映）:
--   1. earnings_events.base_date を使わず、disclosed_date/time と topix から d1/d0 を算出
--   2. is_first = 1（初回のみ）と completed = 1（右側打ち切り除外）を明示
--   3. edinet_tender_offers の tob_pit（エントリー日以前14日以内）と tob_pm14（前後14日）を比較
--   4. daily_prices.market_cap は百万円単位（<10000 等）で判定
--   5. stock_class_intervals から d0 時点の as-of 市場区分・信用区分を 1 件取得
--   6. statements は (code, disclosed_date) ごとに ROW_NUMBER() で 1 件特定
--   7. 分割整合 PIT PER: ((dp_en.adj_open / dp0.adj_close) * dp0.close) / s.fy_eps
--   8. CR1 クラスタ頑健標準誤差（disclosed_date / entry_date / code）、ex_max、trim1、median を算出
-- ============================================================================


-- ----------------------------------------------------------------------------
-- Q1. 感度分析・保有期間別（a0 / a5 / a20 / a60 / anext / aclose）と CR1 クラスタ SE
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev_raw AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.disclosed_time,
        e.is_first,
        e.end_date,
        e.next_disclosed_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30:00')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
),
ev_dedup AS (
    SELECT
        code,
        disclosed_date,
        is_first,
        end_date,
        next_disclosed_date,
        d1,
        ROW_NUMBER() OVER (
            PARTITION BY code, disclosed_date
            ORDER BY is_first DESC, disclosed_time ASC
        ) AS rn
    FROM ev_raw
),
ev_idx AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.is_first,
        e.end_date,
        e.next_disclosed_date,
        e.d1,
        c1.idx AS d1_idx,
        c0.date AS d0
    FROM ev_dedup e
    JOIN cal c1 ON c1.date = e.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    WHERE e.rn = 1
),
entries AS (
    SELECT
        e.*,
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
        CASE WHEN en.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS period,
        en.code,
        en.disclosed_date,
        en.entry_date,
        en.is_first,
        CASE WHEN en.next_disclosed_date IS NOT NULL AND en.end_date >= en.entry_date THEN 1 ELSE 0 END AS completed,
        CASE WHEN EXISTS (
            SELECT 1 FROM edinet_tender_offers t
            WHERE t.target_code = en.code
              AND t.announced_date <= en.entry_date
              AND julianday(en.disclosed_date) - julianday(t.announced_date) BETWEEN -14 AND 14
        ) THEN 1 ELSE 0 END AS tob_pit,
        CASE WHEN EXISTS (
            SELECT 1 FROM edinet_tender_offers t
            WHERE t.target_code = en.code
              AND ABS(julianday(t.announced_date) - julianday(en.disclosed_date)) <= 14
        ) THEN 1 ELSE 0 END AS tob_pm14,
        (dpe.adj_close / dpe.adj_open - te.close / te.open) * 100.0 AS a0,
        (dp5.adj_close / dpe.adj_open - t5.close / te.open) * 100.0 AS a5,
        (dp20.adj_close / dpe.adj_open - t20.close / te.open) * 100.0 AS a20,
        (dp60.adj_close / dpe.adj_open - t60.close / te.open) * 100.0 AS a60,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS anext,
        (dpn.adj_close / dpe.adj_close - tn.close / te.close) * 100.0 AS aclose
    FROM entries en
    JOIN cal ce ON ce.date = en.entry_date
    LEFT JOIN daily_prices dp0 ON dp0.code = en.code AND dp0.date = en.d0 AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = en.code AND dpe.date = en.entry_date AND dpe.adj_open > 0
    JOIN topix te ON te.date = en.entry_date AND te.open > 0
    LEFT JOIN cal c5 ON c5.idx = ce.idx + 5
    LEFT JOIN daily_prices dp5 ON dp5.code = en.code AND dp5.date = c5.date
    LEFT JOIN topix t5 ON t5.date = c5.date
    LEFT JOIN cal c20 ON c20.idx = ce.idx + 20
    LEFT JOIN daily_prices dp20 ON dp20.code = en.code AND dp20.date = c20.date
    LEFT JOIN topix t20 ON t20.date = c20.date
    LEFT JOIN cal c60 ON c60.idx = ce.idx + 60
    LEFT JOIN daily_prices dp60 ON dp60.code = en.code AND dp60.date = c60.date
    LEFT JOIN topix t60 ON t60.date = c60.date
    LEFT JOIN daily_prices dpn ON dpn.code = en.code AND dpn.date = en.end_date
    LEFT JOIN topix tn ON tn.date = en.end_date
    WHERE (
        en.d1_ul = 1 AND en.d1_o = en.d1_h AND en.d1_h = en.d1_l AND en.d1_l = en.d1_c
    ) OR (
        (en.d1_v IS NULL OR en.d1_v = 0)
        AND dp0.adj_close > 0
        AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14
    )
),
specs AS (
    SELECT period, '1_all_anext' AS spec, disclosed_date, entry_date, code, anext AS y FROM locked WHERE anext IS NOT NULL
    UNION ALL
    SELECT period, '2_first_anext', disclosed_date, entry_date, code, anext FROM locked WHERE is_first = 1 AND anext IS NOT NULL
    UNION ALL
    SELECT period, '3_first_comp_anext', disclosed_date, entry_date, code, anext FROM locked WHERE is_first = 1 AND completed = 1 AND anext IS NOT NULL
    UNION ALL
    SELECT period, '4_pit_anext', disclosed_date, entry_date, code, anext FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pit = 0 AND anext IS NOT NULL
    UNION ALL
    SELECT period, '5_pm14_anext', disclosed_date, entry_date, code, anext FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pm14 = 0 AND anext IS NOT NULL
    UNION ALL
    SELECT period, '6_pit_aclose', disclosed_date, entry_date, code, aclose FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pit = 0 AND aclose IS NOT NULL
    UNION ALL
    SELECT period, '7_pit_a0', disclosed_date, entry_date, code, a0 FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pit = 0 AND a0 IS NOT NULL
    UNION ALL
    SELECT period, '8_pit_a5', disclosed_date, entry_date, code, a5 FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pit = 0 AND a5 IS NOT NULL
    UNION ALL
    SELECT period, '9_pit_a20', disclosed_date, entry_date, code, a20 FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pit = 0 AND a20 IS NOT NULL
    UNION ALL
    SELECT period, '10_pit_a60', disclosed_date, entry_date, code, a60 FROM locked WHERE is_first = 1 AND completed = 1 AND tob_pit = 0 AND a60 IS NOT NULL
),
ranked AS (
    SELECT
        period,
        spec,
        disclosed_date,
        entry_date,
        code,
        y,
        AVG(y) OVER (PARTITION BY period, spec) AS mu,
        COUNT(*) OVER (PARTITION BY period, spec) AS n,
        ROW_NUMBER() OVER (PARTITION BY period, spec ORDER BY y) AS rn
    FROM specs
),
base_agg AS (
    SELECT
        period,
        spec,
        MAX(n) AS n,
        AVG(y) AS mean,
        AVG(CASE WHEN rn IN ((n + 1) / 2, (n + 2) / 2) THEN y END) AS median,
        AVG(CASE WHEN rn > n * 0.01 AND rn <= n * 0.99 THEN y END) AS trim1,
        AVG(CASE WHEN rn < n THEN y END) AS ex_max,
        MAX(y) AS max_y,
        SUM(CASE WHEN y > 0 THEN 1 ELSE 0 END) AS win_n,
        SQRT(SUM((y - mu) * (y - mu)) / (MAX(n) - 1)) AS sd
    FROM ranked
    GROUP BY period, spec
),
cl_d AS (
    SELECT period, spec, COUNT(*) AS g_d,
           SQRT((CAST(COUNT(*) AS REAL) / (COUNT(*) - 1)) * SUM(s * s) / (MAX(n) * MAX(n))) AS se_cl_d
    FROM (
        SELECT period, spec, disclosed_date, MAX(n) AS n, SUM(y - mu) AS s
        FROM ranked GROUP BY period, spec, disclosed_date
    )
    GROUP BY period, spec
),
cl_e AS (
    SELECT period, spec, COUNT(*) AS g_e,
           SQRT((CAST(COUNT(*) AS REAL) / (COUNT(*) - 1)) * SUM(s * s) / (MAX(n) * MAX(n))) AS se_cl_e
    FROM (
        SELECT period, spec, entry_date, MAX(n) AS n, SUM(y - mu) AS s
        FROM ranked GROUP BY period, spec, entry_date
    )
    GROUP BY period, spec
),
cl_c AS (
    SELECT period, spec, COUNT(*) AS g_c,
           SQRT((CAST(COUNT(*) AS REAL) / (COUNT(*) - 1)) * SUM(s * s) / (MAX(n) * MAX(n))) AS se_cl_c
    FROM (
        SELECT period, spec, code, MAX(n) AS n, SUM(y - mu) AS s
        FROM ranked GROUP BY period, spec, code
    )
    GROUP BY period, spec
)
SELECT
    b.period,
    b.spec,
    b.n,
    ROUND(b.mean, 3) AS mean,
    ROUND(b.median, 3) AS median,
    ROUND(b.trim1, 3) AS trim1,
    ROUND(b.ex_max, 3) AS ex_max,
    ROUND(b.max_y, 2) AS max_y,
    b.win_n,
    ROUND(b.sd, 3) AS sd,
    ROUND(b.sd / SQRT(b.n), 3) AS se_iid,
    d.g_d,
    ROUND(d.se_cl_d, 3) AS se_cl_d,
    e.g_e,
    ROUND(e.se_cl_e, 3) AS se_cl_e,
    c.g_c,
    ROUND(c.se_cl_c, 3) AS se_cl_c
FROM base_agg b
JOIN cl_d d ON d.period = b.period AND d.spec = b.spec
JOIN cl_e e ON e.period = b.period AND e.spec = b.spec
JOIN cl_c c ON c.period = b.period AND c.spec = b.spec
ORDER BY b.spec, b.period;


-- ----------------------------------------------------------------------------
-- Q2. 修正済み時価総額（百万円）および as-of stock_class_intervals（市場・信用区分）
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev_raw AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.disclosed_time,
        e.is_first,
        e.end_date,
        e.next_disclosed_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30:00')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
),
ev_dedup AS (
    SELECT
        code, disclosed_date, is_first, end_date, next_disclosed_date, d1,
        ROW_NUMBER() OVER (PARTITION BY code, disclosed_date ORDER BY is_first DESC, disclosed_time ASC) AS rn
    FROM ev_raw
),
pit AS (
    SELECT
        CASE WHEN e.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS period,
        e.code,
        e.disclosed_date,
        CASE
            WHEN dp0.market_cap IS NULL THEN '5_NULL'
            WHEN dp0.market_cap < 10000 THEN '1_<100億'
            WHEN dp0.market_cap < 30000 THEN '2_100-300億'
            WHEN dp0.market_cap < 100000 THEN '3_300-1000億'
            ELSE '4_>=1000億'
        END AS mcap_grp,
        COALESCE((
            SELECT CASE
                WHEN sci.market LIKE '%プライム%' OR sci.market LIKE '%一部%' THEN '1_プライム/一部'
                WHEN sci.market LIKE '%グロース%' OR sci.market LIKE '%マザーズ%' OR sci.market LIKE '%JQG%' THEN '3_グロース/マザーズ/JQG'
                ELSE '2_スタンダード/二部/JQS'
            END
            FROM stock_class_intervals sci
            WHERE sci.code = e.code AND c0.date BETWEEN sci.valid_from AND sci.valid_to
            ORDER BY sci.valid_from DESC, sci.valid_to ASC
            LIMIT 1
        ), '4_不明') AS mkt_grp,
        COALESCE((
            SELECT CASE
                WHEN sci.margin_type LIKE '%貸借%' THEN '貸借'
                WHEN sci.margin_type LIKE '%信用%' THEN '信用'
                ELSE 'その他'
            END
            FROM stock_class_intervals sci
            WHERE sci.code = e.code AND c0.date BETWEEN sci.valid_from AND sci.valid_to
            ORDER BY sci.valid_from DESC, sci.valid_to ASC
            LIMIT 1
        ), 'その他') AS mgn_grp,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS y
    FROM ev_dedup e
    JOIN cal c1 ON c1.date = e.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN daily_prices dp1 ON dp1.code = e.code AND dp1.date = e.d1
    JOIN cal ce ON ce.date = (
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
    )
    JOIN daily_prices dp0 ON dp0.code = e.code AND dp0.date = c0.date AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = e.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    JOIN daily_prices dpn ON dpn.code = e.code AND dpn.date = e.end_date
    JOIN topix tn ON tn.date = e.end_date
    WHERE e.rn = 1
      AND e.is_first = 1
      AND e.next_disclosed_date IS NOT NULL
      AND e.end_date >= ce.date
      AND NOT EXISTS (
          SELECT 1 FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND t.announced_date <= ce.date
            AND julianday(e.disclosed_date) - julianday(t.announced_date) BETWEEN -14 AND 14
      )
      AND (
          (dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close)
          OR ((dp1.volume IS NULL OR dp1.volume = 0) AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14)
      )
),
unioned AS (
    SELECT 'mcap' AS dim, mcap_grp AS grp, period, disclosed_date, y FROM pit
    UNION ALL
    SELECT 'mkt', mkt_grp, period, disclosed_date, y FROM pit
    UNION ALL
    SELECT 'mgn', mgn_grp, period, disclosed_date, y FROM pit
),
ranked AS (
    SELECT
        dim, grp, period, disclosed_date, y,
        AVG(y) OVER (PARTITION BY dim, grp, period) AS mu,
        COUNT(*) OVER (PARTITION BY dim, grp, period) AS n,
        ROW_NUMBER() OVER (PARTITION BY dim, grp, period ORDER BY y) AS rn
    FROM unioned
),
base_agg AS (
    SELECT
        dim, grp, period,
        MAX(n) AS n,
        AVG(y) AS mean,
        AVG(CASE WHEN rn IN ((n + 1) / 2, (n + 2) / 2) THEN y END) AS median,
        SUM(CASE WHEN y > 0 THEN 1 ELSE 0 END) AS win_n,
        CASE WHEN MAX(n) > 1 THEN SQRT(SUM((y - mu) * (y - mu)) / (MAX(n) - 1)) END AS sd
    FROM ranked
    GROUP BY dim, grp, period
),
cl_d AS (
    SELECT dim, grp, period, COUNT(*) AS g_d,
           CASE WHEN COUNT(*) > 1
                THEN SQRT((CAST(COUNT(*) AS REAL) / (COUNT(*) - 1)) * SUM(s * s) / (MAX(n) * MAX(n)))
           END AS se_cl_d
    FROM (
        SELECT dim, grp, period, disclosed_date, MAX(n) AS n, SUM(y - mu) AS s
        FROM ranked GROUP BY dim, grp, period, disclosed_date
    )
    GROUP BY dim, grp, period
)
SELECT
    b.dim, b.grp, b.period, b.n,
    ROUND(b.mean, 3) AS mean,
    ROUND(b.median, 3) AS median,
    b.win_n,
    ROUND(b.sd / SQRT(b.n), 3) AS se_iid,
    d.g_d,
    ROUND(d.se_cl_d, 3) AS se_cl_d
FROM base_agg b
JOIN cl_d d ON d.dim = b.dim AND d.grp = b.grp AND d.period = b.period
ORDER BY b.dim, b.grp, b.period;


-- ----------------------------------------------------------------------------
-- Q3. 事前指定 5 ルール（補集合比較）＋ 分割整合 per_pit vs per_adj ＋ CR1 クラスタ SE
-- ----------------------------------------------------------------------------
WITH cal AS (
    SELECT date, ROW_NUMBER() OVER (ORDER BY date) AS idx
    FROM topix
),
ev_raw AS (
    SELECT
        e.code,
        e.disclosed_date,
        e.disclosed_time,
        e.is_first,
        e.end_date,
        e.next_disclosed_date,
        CASE
            WHEN (e.disclosed_date < '2024-11-05' AND e.disclosed_time < '15:00:00')
              OR (e.disclosed_date >= '2024-11-05' AND e.disclosed_time < '15:30:00')
            THEN (SELECT MIN(c.date) FROM cal c WHERE c.date >= e.disclosed_date)
            ELSE (SELECT MIN(c.date) FROM cal c WHERE c.date > e.disclosed_date)
        END AS d1
    FROM earnings_events e
    WHERE e.disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
),
ev_dedup AS (
    SELECT
        code, disclosed_date, is_first, end_date, next_disclosed_date, d1,
        ROW_NUMBER() OVER (PARTITION BY code, disclosed_date ORDER BY is_first DESC, disclosed_time ASC) AS rn
    FROM ev_raw
),
stmt_one AS (
    SELECT
        code,
        disclosed_date,
        type_of_period,
        fiscal_year_end,
        operating_profit,
        fy_operating_profit,
        fy_eps,
        CAST(json_extract(raw_json, '$.NxFOP') AS REAL) AS nx_fop,
        ROW_NUMBER() OVER (
            PARTITION BY code, disclosed_date
            ORDER BY
                CASE WHEN is_revision = 0 THEN 0 ELSE 1 END,
                CASE WHEN fy_eps IS NOT NULL THEN 0 ELSE 1 END,
                disclosure_no DESC
        ) AS rn
    FROM statements
    WHERE disclosed_date BETWEEN '2017-01-01' AND '2026-12-23'
),
stmt_rev AS (
    SELECT
        s.*,
        (
            SELECT sp.fy_operating_profit
            FROM statements sp
            WHERE sp.code = s.code
              AND sp.disclosed_date < s.disclosed_date
              AND sp.fiscal_year_end = s.fiscal_year_end
              AND sp.fy_operating_profit IS NOT NULL
            ORDER BY sp.disclosed_date DESC, sp.disclosure_no DESC
            LIMIT 1
        ) AS prev_fy_op
    FROM stmt_one s
    WHERE s.rn = 1
),
pit AS (
    SELECT
        CASE WHEN e.disclosed_date < '2024-01-01' THEN '2017-2023' ELSE '2024-2026' END AS period,
        e.code,
        e.disclosed_date,
        ce.date AS entry_date,
        sr.type_of_period AS q_type,
        CASE
            WHEN sr.fy_operating_profit IS NOT NULL AND sr.prev_fy_op IS NOT NULL AND sr.fy_operating_profit > sr.prev_fy_op THEN 'up'
            WHEN sr.fy_operating_profit IS NOT NULL AND sr.prev_fy_op IS NOT NULL THEN 'flat_or_down'
            ELSE 'unknown'
        END AS rev_status,
        CASE WHEN sr.fy_eps > 0 THEN ((dpe.adj_open / dp0.adj_close) * dp0.close) / sr.fy_eps END AS per_pit,
        CASE WHEN sr.fy_eps > 0 THEN dpe.adj_open / sr.fy_eps END AS per_adj,
        CASE WHEN sr.type_of_period = 'FY' AND sr.nx_fop IS NOT NULL AND (sr.operating_profit IS NULL OR sr.operating_profit <= 0) THEN 1 ELSE 0 END AS is_fy_prior_loss,
        (dpn.adj_close / dpe.adj_open - tn.close / te.open) * 100.0 AS y
    FROM ev_dedup e
    JOIN cal c1 ON c1.date = e.d1
    JOIN cal c0 ON c0.idx = c1.idx - 1
    LEFT JOIN daily_prices dp1 ON dp1.code = e.code AND dp1.date = e.d1
    JOIN cal ce ON ce.date = (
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
    )
    JOIN daily_prices dp0 ON dp0.code = e.code AND dp0.date = c0.date AND dp0.adj_close > 0
    JOIN daily_prices dpe ON dpe.code = e.code AND dpe.date = ce.date AND dpe.adj_open > 0
    JOIN topix te ON te.date = ce.date AND te.open > 0
    JOIN daily_prices dpn ON dpn.code = e.code AND dpn.date = e.end_date
    JOIN topix tn ON tn.date = e.end_date
    LEFT JOIN stmt_rev sr ON sr.code = e.code AND sr.disclosed_date = e.disclosed_date
    WHERE e.rn = 1
      AND e.is_first = 1
      AND e.next_disclosed_date IS NOT NULL
      AND e.end_date >= ce.date
      AND NOT EXISTS (
          SELECT 1 FROM edinet_tender_offers t
          WHERE t.target_code = e.code
            AND t.announced_date <= ce.date
            AND julianday(e.disclosed_date) - julianday(t.announced_date) BETWEEN -14 AND 14
      )
      AND (
          (dp1.upper_limit = 1 AND dp1.open = dp1.high AND dp1.high = dp1.low AND dp1.low = dp1.close)
          OR ((dp1.volume IS NULL OR dp1.volume = 0) AND (dpe.adj_open / dp0.adj_close - 1.0) >= 0.14)
      )
),
rules AS (
    SELECT 'R1_up_x_per_pit<30' AS rule, period, CASE WHEN rev_status = 'up' AND per_pit > 0 AND per_pit < 30 THEN 1 ELSE 0 END AS grp, disclosed_date, entry_date, code, y FROM pit
    UNION ALL
    SELECT 'R1b_up_x_per_adj<30', period, CASE WHEN rev_status = 'up' AND per_adj > 0 AND per_adj < 30 THEN 1 ELSE 0 END, disclosed_date, entry_date, code, y FROM pit
    UNION ALL
    SELECT 'R2_2Q_x_up', period, CASE WHEN q_type = '2Q' AND rev_status = 'up' THEN 1 ELSE 0 END, disclosed_date, entry_date, code, y FROM pit
    UNION ALL
    SELECT 'R2_within2Q_up', period, CASE WHEN rev_status = 'up' THEN 1 ELSE 0 END, disclosed_date, entry_date, code, y FROM pit WHERE q_type = '2Q'
    UNION ALL
    SELECT 'R3_3Q_x_flat_down', period, CASE WHEN q_type = '3Q' AND rev_status = 'flat_or_down' THEN 1 ELSE 0 END, disclosed_date, entry_date, code, y FROM pit
    UNION ALL
    SELECT 'R3_within3Q_flat_down', period, CASE WHEN rev_status = 'flat_or_down' THEN 1 ELSE 0 END, disclosed_date, entry_date, code, y FROM pit WHERE q_type = '3Q'
    UNION ALL
    SELECT 'R4_up_all', period, CASE WHEN rev_status = 'up' THEN 1 ELSE 0 END, disclosed_date, entry_date, code, y FROM pit
    UNION ALL
    SELECT 'R5_FY_prior_loss', period, is_fy_prior_loss, disclosed_date, entry_date, code, y FROM pit
),
ranked AS (
    SELECT
        rule, period, grp, disclosed_date, entry_date, code, y,
        AVG(y) OVER (PARTITION BY rule, period, grp) AS mu,
        COUNT(*) OVER (PARTITION BY rule, period, grp) AS n,
        ROW_NUMBER() OVER (PARTITION BY rule, period, grp ORDER BY y) AS rn
    FROM rules
),
base_agg AS (
    SELECT
        rule, period, grp,
        MAX(n) AS n,
        AVG(y) AS mean,
        AVG(CASE WHEN rn IN ((n + 1) / 2, (n + 2) / 2) THEN y END) AS median,
        AVG(CASE WHEN rn > n * 0.01 AND rn <= n * 0.99 THEN y END) AS trim1,
        AVG(CASE WHEN rn < n THEN y END) AS ex_max,
        MAX(y) AS max_y,
        SUM(CASE WHEN y > 0 THEN 1 ELSE 0 END) AS win_n,
        SQRT(SUM((y - mu) * (y - mu)) / (MAX(n) - 1)) AS sd
    FROM ranked
    GROUP BY rule, period, grp
),
cl_d AS (
    SELECT rule, period, grp, COUNT(*) AS g_d,
           SQRT((CAST(COUNT(*) AS REAL) / (COUNT(*) - 1)) * SUM(s * s) / (MAX(n) * MAX(n))) AS se_cl_d
    FROM (
        SELECT rule, period, grp, disclosed_date, MAX(n) AS n, SUM(y - mu) AS s
        FROM ranked GROUP BY rule, period, grp, disclosed_date
    )
    GROUP BY rule, period, grp
)
SELECT
    b.rule, b.period, b.grp, b.n,
    ROUND(b.mean, 3) AS mean,
    ROUND(b.median, 3) AS median,
    ROUND(b.trim1, 3) AS trim1,
    ROUND(b.ex_max, 3) AS ex_max,
    ROUND(b.max_y, 2) AS max_y,
    b.win_n,
    ROUND(b.sd, 3) AS sd,
    ROUND(b.sd / SQRT(b.n), 3) AS se_iid,
    d.g_d,
    ROUND(d.se_cl_d, 3) AS se_cl_d
FROM base_agg b
JOIN cl_d d ON d.rule = b.rule AND d.period = b.period AND d.grp = b.grp
ORDER BY b.rule, b.period, b.grp DESC;
