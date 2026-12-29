# 設定と定数

環境変数と主な定数を、コードから AST で読んで並べる。作り直しは `python -m tools.settings.render`。既定値はソースの式のまま出す。

## 環境変数

既定値が空の変数は `.env.example` に載せる（`tests/nonfunctional/test_env_example.py`）。

| 名前 | 既定値 | 読む場所 |
|---|---|---|
| `ANALYST_MCP_PORT` | `"8011"` | `mcp/analyst_mcp.py` |
| `ANTHROPIC_API_KEY` | `""` | `app/config.py` |
| `BOJ_BASE` | `"https://www.stat-search.boj.or.jp/api/v1"` | `app/config.py` |
| `CF_ACCESS_AUD` | `""` | `app/config.py` |
| `CF_ACCESS_TEAM_DOMAIN` | `""` | `app/config.py` |
| `DATABASE_URL` | `""` / `f"sqlite:///{BASE_DIR / 'stock.db'}"` | `app/config.py`, `mcp/log_mcp.py` |
| `EDINET_API_KEY` | なし | `jobs/edinet/edinet_archive.py`, `jobs/edinet/edinet_buybacks.py`, `jobs/edinet/edinet_documents.py`, `jobs/edinet/edinet_large_holdings.py`, `jobs/edinet/edinet_tender_offers.py`, `jobs/edinet/edinet_xbrl.py`, `jobs/xbrl/xbrl_presentation.py` |
| `ESTAT_APP_ID` | `""` | `app/config.py` |
| `ESTAT_BASE` | `"https://api.e-stat.go.jp/rest/3.0/app/json"` | `app/config.py` |
| `FRANKFURTER_BASE` | `"https://api.frankfurter.dev/v1"` | `app/config.py` |
| `FRED_API_KEY` | `""` | `app/config.py` |
| `FRED_BASE` | `"https://api.stlouisfed.org/fred"` | `app/config.py` |
| `FX_CHUNK_DAYS` | `"366"` | `app/config.py` |
| `FX_SERIES_START` | `"1999-01-04"` | `app/config.py` |
| `GEMINI_API_KEY` | なし / `""` | `app/config.py`, `jobs/lake/tanshin_decisions.py` |
| `IRBANK_API_BASE` | `"https://api.irbank.net/v1"` | `app/config.py` |
| `IRBANK_API_KEY` | `""` | `app/config.py` |
| `JQUANTS_API_KEY` | `""` | `app/config.py` |
| `JQUANTS_BASE` | `"https://api.jquants.com/v2"` | `app/config.py` |
| `JQUANTS_RATE_LIMIT` | `"120"` | `app/config.py` |
| `LITERATURE_DB` | `""` | `app/literature/db.py` |
| `LOGMI_EMAIL` | `""` | `app/config.py` |
| `LOGMI_PASSWORD` | `""` | `app/config.py` |
| `MCP_APP_DIR` | `Path(__file__).resolve().parent.parent` | `mcp/fs_tools.py`, `mcp/log_mcp.py` |
| `MCP_APP_HTTP` | `DEFAULT_APP_HTTP` | `mcp/log_mcp.py` |
| `MCP_DATA_DIR` | `""` | `mcp/fs_tools.py` |
| `MCP_FS_MAX_BYTES` | `""` | `mcp/fs_tools.py` |
| `MCP_FS_TIMEOUT` | `""` | `mcp/fs_tools.py` |
| `MCP_HOST` | `"127.0.0.1"` | `mcp/log_mcp.py` |
| `MCP_LOG_DIR` | `""` / `DEFAULT_LOG_DIR` | `mcp/fs_tools.py`, `mcp/log_mcp.py` |
| `MCP_METRICS_HTTP` | `DEFAULT_METRICS_HTTP` | `mcp/log_mcp.py` |
| `MCP_OAUTH_DB` | `""` | `mcp/oauth.py` |
| `MCP_PORT` | `"8010"` | `mcp/log_mcp.py` |
| `MCP_TOKEN` | `""` | `mcp/log_mcp.py` |
| `METI_FAIL_PAGE_DAYS` | `"3"` | `app/config.py` |
| `METI_SEIDOU_URL` | `"https://www.meti.go.jp/statistics/tyo/seidou/result/ichiran/08_seidou.html"` | `app/config.py` |
| `METI_SEKIYU_KAKUHO_URL` | `"https://www.meti.go.jp/statistics/tyo/sekiyuka/index.html"` | `app/config.py` |
| `METI_SEKIYU_SOKUHO_URL` | `"https://www.meti.go.jp/statistics/tyo/sekiyuso/result.html"` | `app/config.py` |
| `OPENALEX_API_KEY` | `""` | `app/config.py` |
| `PAPER_MCP_PORT` | `"8012"` | `mcp/paper_mcp.py` |
| `PAPER_TRADE_DB` | `""` | `app/paper_trade/db.py` |
| `PUBLIC_ORIGIN` | `""` | `app/config.py` |
| `PUBLIC_SITE_NAME` | `"株KPI"` | `app/config.py` |
| `XBRL_CACHE_DIR` | `str(BASE_DIR / "data" / "xbrl_taxonomy")` | `app/config.py` |
| `XBRL_DEST` | `str(share_path("xbrl"))` | `app/config.py` |
| `XBRL_DOCUMENTS_FILL_LIMIT` | `"3000"` | `app/config.py` |
| `XBRL_PARSE_WORKERS` | `"2"` | `app/config.py` |
| `XBRL_TAXONOMY_DOWNLOAD` | `"1"` | `app/config.py` |
| `XBRL_TEXT_MAX_CHARS` | `"1000"` | `app/config.py` |
| `XBRL_XSD_TIMEOUT` | `"60"` | `app/config.py` |

## `app/config.py`

| 名前 | 値 |
|---|---|
| `BASE_DIR` | `Path(__file__).resolve().parent.parent` |
| `CONFIG_DIR` | `BASE_DIR / "config"` |
| `ISSUER_ALIASES_PATH` | `CONFIG_DIR / "monthly" / "issuer_aliases.json"` |
| `ISSUER_METRICS_PATH` | `CONFIG_DIR / "monthly" / "issuer_metrics.json"` |
| `MONTHLY_VOCAB_PATH` | `CONFIG_DIR / "monthly" / "monthly_vocab.json"` |
| `MONTHLY_ROW_ORDER_PATH` | `CONFIG_DIR / "monthly" / "monthly_row_order.json"` |
| `IR_MONTHLY_PATH` | `CONFIG_DIR / "monthly" / "ir_monthly.json"` |
| `COMPANY_EXCEL_PATH` | `CONFIG_DIR / "market" / "company_excel.json"` |
| `LITERATURE_VENUES_PATH` | `CONFIG_DIR / "literature" / "venues.json"` |
| `SUPPLY_CHAIN_PATH` | `CONFIG_DIR / "supply" / "supply_chain.json"` |
| `SUPPLY_COMPANIES_PATH` | `CONFIG_DIR / "supply" / "supply_companies.json"` |
| `MATERIAL_STATS_PATH` | `CONFIG_DIR / "supply" / "material_stats.json"` |
| `LARGE_HOLDING_DATE_FIXES_PATH` | `CONFIG_DIR / "large_holding_date_fixes.json"` |
| `BUYBACK_VALUE_FIXES_PATH` | `CONFIG_DIR / "buyback_value_fixes.json"` |
| `PDF_OTHER_STANDARD_PATH` | `CONFIG_DIR / "xbrl" / "pdf_other_standard.json"` |
| `PDF_STANDARD_FIXES_PATH` | `CONFIG_DIR / "xbrl" / "pdf_standard_fixes.json"` |
| `XBRL_ROW_PLACE_FIXES_PATH` | `CONFIG_DIR / "xbrl" / "row_place_fixes.json"` |
| `XBRL_REVENUE_TAG_FIXES_PATH` | `CONFIG_DIR / "xbrl" / "revenue_tag_fixes.json"` |
| `XBRL_PDF_ROW_FIXES_PATH` | `CONFIG_DIR / "xbrl" / "pdf_row_fixes.json"` |
| `XBRL_SEGMENT_LABEL_FIXES_PATH` | `CONFIG_DIR / "xbrl" / "segment_label_fixes.json"` |
| `XBRL_PDF_SEGMENT_READINGS_PATH` | `CONFIG_DIR / "xbrl" / "pdf_segment_readings.json"` |
| `XBRL_PDF_SEGMENT_LABEL_FIXES_PATH` | `CONFIG_DIR / "xbrl" / "pdf_segment_label_fixes.json"` |
| `XBRL_ZIP_MANIFEST_ONLY_PATH` | `CONFIG_DIR / "xbrl" / "zip_manifest_only.json"` |
| `XBRL_STANDARD_LABELS_PATH` | `CONFIG_DIR / "xbrl" / "standard_labels.json"` |
| `XBRL_BS_SUMMARY_PATH` | `CONFIG_DIR / "xbrl" / "bs_summary.yaml"` |
| `XBRL_BS_SUMMARY_ALIASES_PATH` | `CONFIG_DIR / "xbrl" / "bs_summary_aliases.json"` |
| `XBRL_PL_SUMMARY_PATH` | `CONFIG_DIR / "xbrl" / "pl_summary.yaml"` |
| `XBRL_PL_SUMMARY_ALIASES_PATH` | `CONFIG_DIR / "xbrl" / "pl_summary_aliases.json"` |
| `XBRL_CF_SUMMARY_PATH` | `CONFIG_DIR / "xbrl" / "cf_summary.yaml"` |
| `STATEMENT_PERIOD_FIXES_PATH` | `CONFIG_DIR / "market" / "statement_period_fixes.json"` |
| `STATEMENT_RAW_FIXES_PATH` | `CONFIG_DIR / "market" / "statement_raw_fixes.json"` |
| `FORECAST_WITHDRAWALS_PATH` | `CONFIG_DIR / "market" / "forecast_withdrawals.json"` |
| `FRED_SERIES_PATH` | `CONFIG_DIR / "macro" / "fred_series.json"` |
| `JMTBA_SERIES_PATH` | `CONFIG_DIR / "macro" / "jmtba_series.json"` |
| `BOJ_SERIES_PATH` | `CONFIG_DIR / "macro" / "boj_series.json"` |
| `DATABASE_URL` | `os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'stock.db'}")` |
| `PUBLIC_SITE_NAME` | `os.getenv("PUBLIC_SITE_NAME", "株KPI")` |
| `PUBLIC_ORIGIN` | `os.getenv("PUBLIC_ORIGIN", "").rstrip("/")` |
| `WIKI_URL` | `"https://stock-analyzer-wiki.pages.dev"` |
| `GZIP_MINIMUM_SIZE` | `1024` |
| `CF_ACCESS_TEAM_DOMAIN` | `os.getenv("CF_ACCESS_TEAM_DOMAIN", "").strip().removeprefix("https://").rstrip("/")` |
| `CF_ACCESS_AUD` | `os.getenv("CF_ACCESS_AUD", "").strip()` |
| `XBRL_DEST` | `os.getenv("XBRL_DEST", str(share_path("xbrl")))` |
| `XBRL_CACHE_DIR` | `os.getenv("XBRL_CACHE_DIR", str(BASE_DIR / "data" / "xbrl_taxonomy"))` |
| `XBRL_TEXT_MAX_CHARS` | `int(os.getenv("XBRL_TEXT_MAX_CHARS", "1000"))` |
| `XBRL_PARSE_WORKERS` | `int(os.getenv("XBRL_PARSE_WORKERS", "2"))` |
| `XBRL_DOCUMENTS_FILL_LIMIT` | `int(os.getenv("XBRL_DOCUMENTS_FILL_LIMIT", "3000"))` |
| `XBRL_TAXONOMY_DOWNLOAD` | `os.getenv("XBRL_TAXONOMY_DOWNLOAD", "1") != "0"` |
| `XBRL_XSD_TIMEOUT` | `float(os.getenv("XBRL_XSD_TIMEOUT", "60"))` |
| `JQUANTS_API_KEY` | `os.getenv("JQUANTS_API_KEY", "")` |
| `JQUANTS_BASE` | `os.getenv("JQUANTS_BASE", "https://api.jquants.com/v2")` |
| `FRANKFURTER_BASE` | `os.getenv("FRANKFURTER_BASE", "https://api.frankfurter.dev/v1")` |
| `FX_SERIES_START` | `os.getenv("FX_SERIES_START", "1999-01-04")` |
| `FX_CHUNK_DAYS` | `int(os.getenv("FX_CHUNK_DAYS", "366"))` |
| `FRED_API_KEY` | `os.getenv("FRED_API_KEY", "")` |
| `FRED_BASE` | `os.getenv("FRED_BASE", "https://api.stlouisfed.org/fred")` |
| `JSF_LENDING_FEES_URL` | `"https://www.taisyaku.jp/data/shina.csv"` |
| `JSF_LENDING_STOPS_URL` | `"https://www.taisyaku.jp/data/seigenichiran.csv"` |
| `JMTBA_INDEX_URL` | `"https://www.jmtba.or.jp/statistics/"` |
| `BOJ_BASE` | `os.getenv("BOJ_BASE", "https://www.stat-search.boj.or.jp/api/v1")` |
| `IRBANK_API_KEY` | `os.getenv("IRBANK_API_KEY", "")` |
| `IRBANK_API_BASE` | `os.getenv("IRBANK_API_BASE", "https://api.irbank.net/v1")` |
| `GEMINI_API_KEY` | `os.getenv("GEMINI_API_KEY", "")` |
| `ANTHROPIC_API_KEY` | `os.getenv("ANTHROPIC_API_KEY", "")` |
| `OPENALEX_API_KEY` | `os.getenv("OPENALEX_API_KEY", "")` |
| `LOGMI_EMAIL` | `os.getenv("LOGMI_EMAIL", "")` |
| `LOGMI_PASSWORD` | `os.getenv("LOGMI_PASSWORD", "")` |
| `ESTAT_APP_ID` | `os.getenv("ESTAT_APP_ID", "")` |
| `ESTAT_BASE` | `os.getenv("ESTAT_BASE", "https://api.e-stat.go.jp/rest/3.0/app/json")` |
| `METI_SEIDOU_URL` | `os.getenv( "METI_SEIDOU_URL", "https://www.meti.go.jp/statistics/tyo/seidou/result/ichira…` |
| `METI_SEKIYU_KAKUHO_URL` | `os.getenv("METI_SEKIYU_KAKUHO_URL", "https://www.meti.go.jp/statistics/tyo/sekiyuka/index…` |
| `METI_SEKIYU_SOKUHO_URL` | `os.getenv("METI_SEKIYU_SOKUHO_URL", "https://www.meti.go.jp/statistics/tyo/sekiyuso/resul…` |
| `METI_USER_AGENT` | `"Mozilla/5.0 (compatible; stock-analyzer; +https://kabukpi.com/)"` |
| `METI_FAIL_PAGE_DAYS` | `int(os.getenv("METI_FAIL_PAGE_DAYS", "3"))` |
| `RATE_LIMIT_PER_MIN` | `int(os.getenv("JQUANTS_RATE_LIMIT", "120"))` |
| `RATE_LIMIT_FINS_PER_MIN` | `60` |
| `EARNINGS_DATE_LOOKBACK_DAYS` | `5 * 365 - 7` |
| `RS_PRODUCT_CATEGORIES` | `("011",)` |
| `STOCK_PRODUCT_CATEGORIES` | `("011", "021")` |
| `EARNINGS_EXCLUDE_PRODUCT_CATEGORIES` | `("013", "022")` |
| `MONTHLY_NEW_DAYS` | `3` |
| `SPAN_52W_DAYS` | `364` |
| `STAGE_PARAMS` | `{ "rs_min_stage2": 70, "ma200_up_days": 21, "stage3_lookback": 120, "stage3_slope_decay":…` |
| `EARNINGS_PARAMS` | `{ "market_close": "15:30", "market_close_old": "15:00", "market_close_since": "2024-11-05…` |

## `app/db.py`

| 名前 | 値 |
|---|---|
| `LOCK_MARKERS` | `("database is locked", "database is busy")` |
| `ALREADY_EXISTS_MARKERS` | `("already exists",)` |
| `WRITE_LOCK_ATTEMPTS` | `6` |
| `WRITE_LOCK_SLEEP_S` | `0.05` |
| `WRITE_LOCK_SLEEP_CAP_S` | `2.0` |
| `SCHEMA_DDL_ATTEMPTS` | `4` |
| `WRITE_CHUNK_SIZE` | `50_000` |
| `_TABLE_NAME_RE` | `re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")` |
| `LIMIT_MOVE_REASONS_AUTHOR_COLS` | `("ai_vendor", "ai_model", "ai_version", "author_ai")` |
| `_OBSOLETE_INDEXES` | `("idx_xbrl_financials_lookup", "idx_xbrl_filings_id_cover", "idx_xbrl_filings_standard_co…` |
| `MONTHLY_LIST_VERSION` | `"monthly_list"` |
| `_MONTHLY_LIST_TABLES` | `( "monthly_tables", "monthly_elements", "monthly_values", "monthly_issuers", "stocks", )` |
| `_TRIGGER_EVENTS` | `(("INSERT", "ai"), ("UPDATE", "au"), ("DELETE", "ad"))` |

## `app/paper_trade/margin.py`

| 名前 | 値 |
|---|---|
| `BUY_INTEREST_RATE` | `Fraction("0.0280")` |
| `STOCK_LOAN_RATE` | `Fraction("0.0115")` |
| `SUBSTITUTE_RATE` | `Fraction("0.80")` |
| `MAINTENANCE_RATE` | `Fraction("0.20")` |
| `DELIVERY_MARGIN_RATE` | `Fraction("0.302")` |
| `MINIMUM_DEPOSIT` | `300_000` |
| `DUE_MONTHS` | `6` |
| `YEAR_DAYS` | `365` |
| `LEGS` | `{ ("cash", "buy"): Leg("現物買", True, 1), ("cash", "sell"): Leg("現物売", False, 1), ("margin_…` |
| `DIRECTION` | `{trade_type: leg.direction for (trade_type, _), leg in LEGS.items()}` |
| `CLOSE_SIDE` | `{trade_type: side for (trade_type, side), leg in LEGS.items() if not leg.opens}` |
| `CARRY` | `{"margin_long": ("margin_interest", BUY_INTEREST_RATE), "margin_short": ("stock_loan", ST…` |
| `STANDARD` | `Terms(Fraction("0.30"), Fraction(0))` |
| `FIRST_STAGE` | `Terms(Fraction("0.50"), Fraction("0.20"))` |
| `REGULATED` | `{ "003": FIRST_STAGE, "004": Terms(Fraction("0.70"), Fraction("0.40")), "005": Terms(Frac…` |
| `SUSPENDED` | `"006"` |
| `PRORATED` | `("entry_value", "required_margin", "required_cash", "premium")` |

## `jobs/ops/backup_db.py`

| 名前 | 値 |
|---|---|
| `_ROOT` | `Path(__file__).resolve().parents[2]` |
| `JST` | `ZoneInfo("Asia/Tokyo")` |
| `REPO_ROOT` | `Path(__file__).resolve().parents[2]` |
| `DEFAULT_DEST` | `Path("/home/stock/backups")` |
| `OFFSITE_DAILY_KEEP` | `7` |
| `OFFSITE_WEEKLY_KEEP` | `4` |
| `COMPRESSLEVEL` | `1` |
| `BUSY_TIMEOUT_MS` | `30_000` |
| `BACKUP_PAGES` | `100` |
| `BACKUP_SLEEP_S` | `0.25` |
| `COMPRESS_FREE_RATIO` | `0.75` |
| `MIN_FREE_MARGIN` | `256 * 1024 * 1024` |
| `COPY_TIMEOUT_S` | `2 * 60 * 60` |
| `CHECK_TIMEOUT_S` | `90 * 60` |
| `GZIP_TIMEOUT_S` | `60 * 60` |
| `OVERALL_TIMEOUT_S` | `6 * 60 * 60` |
| `OFFSITE_COPY_TIMEOUT_S` | `3 * 60 * 60` |
| `OFFSITE_CHECK_TIMEOUT_S` | `90 * 60` |
| `STOCK_STEM` | `"stock"` |
| `SIDE_DBS` | `( ("paper_trade", "PAPER_TRADE_DB", lambda env, root: root / "data" / "paper_trade" / "pa…` |
| `COPY_CHUNK` | `1024 * 1024` |
| `RCLONE_RETRIES` | `3` |
| `RCLONE_COPY_TIMEOUT_S` | `3600.0` |
| `RCLONE_CHECK_TIMEOUT_S` | `1800.0` |
| `RCLONE_LIST_TIMEOUT_S` | `120.0` |
| `RCLONE_PROBE_TIMEOUT_S` | `30.0` |
| `_LOCK_NAME` | `".backup_db.lock"` |
| `BACKUP_NAME_RE` | `name_re(STOCK_STEM)` |

## `jobs/ops/backup_data.py`

| 名前 | 値 |
|---|---|
| `KINDS` | `("xbrl", "monthly", "company_excel", "edinet", "briefing", "timely", "logmi", "literature…` |
| `ARCHIVE_INCLUDE` | `{"edinet": "*.zip", "briefing": "*.pdf", "timely": "*.pdf", "logmi": "*.html.gz", "litera…` |
| `MOVE_KINDS` | `frozenset({"edinet"})` |
| `MOVED_BY_JOB` | `{"briefing": "briefing_offsite"}` |
| `MOVE_MIN_AGE` | `"10m"` |
| `RCLONE_MOVE_MAX_DURATION` | `"50m"` |
| `RCLONE_LIMIT_TRANSFER_EXIT` | `8` |
| `RCLONE_LIMIT_DURATION_EXIT` | `10` |
| `CHECK_LIST_ATTEMPTS` | `3` |
| `CHECK_LIST_RETRY_SLEEP_S` | `30.0` |
| `_LIST_ERROR_MARKERS` | `( "couldn't list files", "error reading destination directory:", "error reading destinati…` |

## `jobs/ops/backup_store.py`

| 名前 | 値 |
|---|---|
| `BLOCK` | `64 * 1024` |
| `ALIGN` | `4096` |
| `_PUNCH` | `1 \| 2` |
