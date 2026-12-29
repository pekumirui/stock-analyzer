import os
from collections.abc import MutableMapping
from pathlib import Path

from app.share_paths import share_path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
ISSUER_ALIASES_PATH = CONFIG_DIR / "monthly" / "issuer_aliases.json"
ISSUER_METRICS_PATH = CONFIG_DIR / "monthly" / "issuer_metrics.json"
MONTHLY_VOCAB_PATH = CONFIG_DIR / "monthly" / "monthly_vocab.json"
MONTHLY_ROW_ORDER_PATH = CONFIG_DIR / "monthly" / "monthly_row_order.json"
IR_MONTHLY_PATH = CONFIG_DIR / "monthly" / "ir_monthly.json"
COMPANY_EXCEL_PATH = CONFIG_DIR / "market" / "company_excel.json"
LITERATURE_VENUES_PATH = CONFIG_DIR / "literature" / "venues.json"
SUPPLY_CHAIN_PATH = CONFIG_DIR / "supply" / "supply_chain.json"
SUPPLY_COMPANIES_PATH = CONFIG_DIR / "supply" / "supply_companies.json"
MATERIAL_STATS_PATH = CONFIG_DIR / "supply" / "material_stats.json"
LARGE_HOLDING_DATE_FIXES_PATH = CONFIG_DIR / "large_holding_date_fixes.json"
BUYBACK_VALUE_FIXES_PATH = CONFIG_DIR / "buyback_value_fixes.json"
PDF_OTHER_STANDARD_PATH = CONFIG_DIR / "xbrl" / "pdf_other_standard.json"
PDF_STANDARD_FIXES_PATH = CONFIG_DIR / "xbrl" / "pdf_standard_fixes.json"
XBRL_ROW_PLACE_FIXES_PATH = CONFIG_DIR / "xbrl" / "row_place_fixes.json"
XBRL_REVENUE_TAG_FIXES_PATH = CONFIG_DIR / "xbrl" / "revenue_tag_fixes.json"
XBRL_PDF_ROW_FIXES_PATH = CONFIG_DIR / "xbrl" / "pdf_row_fixes.json"
XBRL_SEGMENT_LABEL_FIXES_PATH = CONFIG_DIR / "xbrl" / "segment_label_fixes.json"
XBRL_PDF_SEGMENT_READINGS_PATH = CONFIG_DIR / "xbrl" / "pdf_segment_readings.json"
XBRL_PDF_SEGMENT_LABEL_FIXES_PATH = CONFIG_DIR / "xbrl" / "pdf_segment_label_fixes.json"
XBRL_ZIP_MANIFEST_ONLY_PATH = CONFIG_DIR / "xbrl" / "zip_manifest_only.json"
XBRL_STANDARD_LABELS_PATH = CONFIG_DIR / "xbrl" / "standard_labels.json"
XBRL_BS_SUMMARY_PATH = CONFIG_DIR / "xbrl" / "bs_summary.yaml"
XBRL_BS_SUMMARY_ALIASES_PATH = CONFIG_DIR / "xbrl" / "bs_summary_aliases.json"
XBRL_PL_SUMMARY_PATH = CONFIG_DIR / "xbrl" / "pl_summary.yaml"
XBRL_PL_SUMMARY_ALIASES_PATH = CONFIG_DIR / "xbrl" / "pl_summary_aliases.json"
XBRL_CF_SUMMARY_PATH = CONFIG_DIR / "xbrl" / "cf_summary.yaml"
STATEMENT_PERIOD_FIXES_PATH = CONFIG_DIR / "market" / "statement_period_fixes.json"
STATEMENT_RAW_FIXES_PATH = CONFIG_DIR / "market" / "statement_raw_fixes.json"
FORECAST_WITHDRAWALS_PATH = CONFIG_DIR / "market" / "forecast_withdrawals.json"
FRED_SERIES_PATH = CONFIG_DIR / "macro" / "fred_series.json"
JMTBA_SERIES_PATH = CONFIG_DIR / "macro" / "jmtba_series.json"
BOJ_SERIES_PATH = CONFIG_DIR / "macro" / "boj_series.json"


def apply_dotenv(text: str, environ: MutableMapping[str, str]) -> None:
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[7:].strip()
        if "=" not in s:
            continue
        key, _, val = s.partition("=")
        key = key.strip()
        if not key or not key.isidentifier():
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        environ.setdefault(key, val)


def load_dotenv(path: Path | None = None, environ: MutableMapping[str, str] | None = None) -> None:
    dest = os.environ if environ is None else environ
    src = BASE_DIR / ".env" if path is None else path
    try:
        text = src.read_text(encoding="utf-8")
    except OSError:
        return
    apply_dotenv(text, dest)


load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'stock.db'}")

PUBLIC_SITE_NAME = os.getenv("PUBLIC_SITE_NAME", "株KPI")
PUBLIC_ORIGIN = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
WIKI_URL = "https://stock-analyzer-wiki.pages.dev"
GZIP_MINIMUM_SIZE = 1024

CF_ACCESS_TEAM_DOMAIN = os.getenv("CF_ACCESS_TEAM_DOMAIN", "").strip().removeprefix("https://").rstrip("/")
CF_ACCESS_AUD = os.getenv("CF_ACCESS_AUD", "").strip()

XBRL_DEST = os.getenv("XBRL_DEST", str(share_path("xbrl")))
XBRL_CACHE_DIR = os.getenv("XBRL_CACHE_DIR", str(BASE_DIR / "data" / "xbrl_taxonomy"))
XBRL_TEXT_MAX_CHARS = int(os.getenv("XBRL_TEXT_MAX_CHARS", "1000"))
XBRL_PARSE_WORKERS = int(os.getenv("XBRL_PARSE_WORKERS", "2"))
XBRL_DOCUMENTS_FILL_LIMIT = int(os.getenv("XBRL_DOCUMENTS_FILL_LIMIT", "3000"))
XBRL_TAXONOMY_DOWNLOAD = os.getenv("XBRL_TAXONOMY_DOWNLOAD", "1") != "0"
XBRL_XSD_TIMEOUT = float(os.getenv("XBRL_XSD_TIMEOUT", "60"))

JQUANTS_API_KEY = os.getenv("JQUANTS_API_KEY", "")
JQUANTS_BASE = os.getenv("JQUANTS_BASE", "https://api.jquants.com/v2")

FRANKFURTER_BASE = os.getenv("FRANKFURTER_BASE", "https://api.frankfurter.dev/v1")
FX_SERIES_START = os.getenv("FX_SERIES_START", "1999-01-04")
FX_CHUNK_DAYS = int(os.getenv("FX_CHUNK_DAYS", "366"))

FRED_API_KEY = os.getenv("FRED_API_KEY", "")
FRED_BASE = os.getenv("FRED_BASE", "https://api.stlouisfed.org/fred")
JSF_LENDING_FEES_URL = "https://www.taisyaku.jp/data/shina.csv"
JSF_LENDING_STOPS_URL = "https://www.taisyaku.jp/data/seigenichiran.csv"
JMTBA_INDEX_URL = "https://www.jmtba.or.jp/statistics/"
BOJ_BASE = os.getenv("BOJ_BASE", "https://www.stat-search.boj.or.jp/api/v1")

IRBANK_API_KEY = os.getenv("IRBANK_API_KEY", "")
IRBANK_API_BASE = os.getenv("IRBANK_API_BASE", "https://api.irbank.net/v1")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

OPENALEX_API_KEY = os.getenv("OPENALEX_API_KEY", "")

LOGMI_EMAIL = os.getenv("LOGMI_EMAIL", "")
LOGMI_PASSWORD = os.getenv("LOGMI_PASSWORD", "")

ESTAT_APP_ID = os.getenv("ESTAT_APP_ID", "")
ESTAT_BASE = os.getenv("ESTAT_BASE", "https://api.e-stat.go.jp/rest/3.0/app/json")
METI_SEIDOU_URL = os.getenv(
    "METI_SEIDOU_URL", "https://www.meti.go.jp/statistics/tyo/seidou/result/ichiran/08_seidou.html")
METI_SEKIYU_KAKUHO_URL = os.getenv("METI_SEKIYU_KAKUHO_URL", "https://www.meti.go.jp/statistics/tyo/sekiyuka/index.html")
METI_SEKIYU_SOKUHO_URL = os.getenv("METI_SEKIYU_SOKUHO_URL", "https://www.meti.go.jp/statistics/tyo/sekiyuso/result.html")
METI_USER_AGENT = "Mozilla/5.0 (compatible; stock-analyzer; +https://kabukpi.com/)"
METI_FAIL_PAGE_DAYS = int(os.getenv("METI_FAIL_PAGE_DAYS", "3"))

RATE_LIMIT_PER_MIN = int(os.getenv("JQUANTS_RATE_LIMIT", "120"))
RATE_LIMIT_FINS_PER_MIN = 60
EARNINGS_DATE_LOOKBACK_DAYS = 5 * 365 - 7

RS_PRODUCT_CATEGORIES = ("011",)
STOCK_PRODUCT_CATEGORIES = ("011", "021")
EARNINGS_EXCLUDE_PRODUCT_CATEGORIES = ("013", "022")

MONTHLY_NEW_DAYS = 3

SPAN_52W_DAYS = 364

STAGE_PARAMS = {
    "rs_min_stage2": 70,
    "ma200_up_days": 21,
    "stage3_lookback": 120,
    "stage3_slope_decay": 0.5,
    "stage3_atr_days": 20,
    "stage3_vol_mult": 1.5,
    "stage3_vol_days": 20,
    "low52_margin": 1.30,
    "high52_margin": 0.75,
    "ma200_flat_th": 0.005,
    "ma200_down_th": -0.005,
    "stage1_band": 0.08,
    "stage1_band_days": 60,
    "stage1_band_ratio": 0.7,
    "stage4_near_low": 1.10,
}

EARNINGS_PARAMS = {
    "market_close": "15:30",
    "market_close_old": "15:00",
    "market_close_since": "2024-11-05",
    "market_open": "09:00",
    "morning_close": "11:30",
    "afternoon_open": "12:30",
    "closing_auction": "15:25",
    "list_history_days": 800,
    "cum_history_years": 5,
    "single_history_quarters": 12,
    "all_history_years": 11,
    "fy_match_tol_days": 45,
    "revision_noise_th": 0.001,
    "revision_history_years": 4,
    "revision_source": "jquants",
}
