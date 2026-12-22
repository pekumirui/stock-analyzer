import json
import time
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import stock_classes
from .adjust import readjust
from .jquants import JQuantsClient
from .period_fixes import (
    apply_period_fix,
    apply_value_fix,
    default_dropped_disclosures,
    default_period_fixes,
    warn_period_candidates,
)
from .price_gap import is_short, prior_counts
from ..db import is_sqlite_lock, run_sqlite_write, upsert
from ..models import MarginAlert, MarginBalance, Stock, DailyPrice, Topix, Statement
from ..xbrl.statements import (
    META_COLUMNS as STATEMENT_META_COLUMNS, NUMERIC_COLUMNS as STATEMENT_NUMERIC_COLUMNS, SOURCE_JQUANTS, SOURCE_XBRL,
    is_xbrl_raw,
)


def _d(s):
    if not s:
        return None
    s = str(s).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _f(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s in ("", "-", "－"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def master_rows(raw: list[dict]) -> list[dict]:
    return [
        {"code": r["Code"], "name": r.get("CoName"),
         "sector17": r.get("S17Nm"), "sector33": r.get("S33Nm"),
         "market": r.get("MktNm"), "scale_category": r.get("ScaleCat"),
         "margin_type": r.get("MrgnNm"),
         "product_category": str(r.get("ProdCat") or "").strip() or None}
        for r in raw
    ]


def ingest_master(db: Session, jq: JQuantsClient, day: str | None = None):
    raw = jq.equities_master(date=day)
    rows = master_rows(raw)
    upsert(db, Stock, rows)
    stock_classes.record(db, stock_classes.listing_day(raw), rows)
    return len(rows)


def _flag(v) -> int | None:
    return None if v in (None, "") else int(str(v) == "1")


def _price_row(q: dict) -> dict | None:
    if q.get("C") is None and q.get("AdjC") is None:
        return None
    return {
        "code": q["Code"], "date": _d(q["Date"]),
        "open": _f(q.get("O")), "high": _f(q.get("H")),
        "low": _f(q.get("L")), "close": _f(q.get("C")),
        "volume": _f(q.get("Vo")), "turnover": _f(q.get("Va")),
        "adj_factor": _f(q.get("AdjFactor")) or 1.0,
        "adj_open": _f(q.get("AdjO")), "adj_high": _f(q.get("AdjH")),
        "adj_low": _f(q.get("AdjL")), "adj_close": _f(q.get("AdjC")),
        "adj_volume": _f(q.get("AdjVo")),
        "market_cap": _f(q.get("MktCap")),
        "upper_limit": _flag(q.get("UL")), "lower_limit": _flag(q.get("LL")),
        "ex_rt": None if q.get("ExRT") in (None, "") else str(q["ExRT"]),
    }


def ingest_prices_for_date(
    db: Session, jq: JQuantsClient, day: str, *, commit: bool = True,
) -> int:
    return len(_ingest_day(db, jq, day, commit=commit))


def _ingest_day(db: Session, jq: JQuantsClient, day: str, *, commit: bool = True) -> list[dict]:
    rows = _day_rows(jq, day)
    upsert(db, DailyPrice, rows, commit=commit)
    return rows


def _day_rows(jq: JQuantsClient, day: str) -> list[dict]:
    return [r for r in (_price_row(q) for q in jq.bars_daily(date=day)) if r]


def refresh_adjusted(db: Session, rows: list[dict]) -> list[str]:
    codes = sorted({r["code"] for r in rows if r["adj_factor"] not in (None, 1.0)})
    readjust(db, codes)
    return codes


def ingest_prices_for_code(db: Session, jq: JQuantsClient, code: str,
                           from_: str | None = None, to: str | None = None) -> int:
    rows = [r for r in (_price_row(q) for q in jq.bars_daily(code=code, from_=from_, to=to)) if r]
    upsert(db, DailyPrice, rows)
    return len(rows)


def ingest_topix(db: Session, jq: JQuantsClient, from_: str | None = None, to: str | None = None) -> int:
    rows = [
        {"date": _d(t["Date"]), "open": _f(t.get("O")), "high": _f(t.get("H")),
         "low": _f(t.get("L")), "close": _f(t.get("C"))}
        for t in jq.topix(from_=from_, to=to)
    ]
    rows = [r for r in rows if r["date"]]
    upsert(db, Topix, rows)
    return len(rows)


def _statement_row(s: dict, fixes: dict[str, date] | None = None) -> dict:
    doc = s.get("DocType", "") or ""
    row = {
        "disclosure_no": str(s["DiscNo"]),
        "code": s["Code"],
        "disclosed_date": _d(s.get("DiscDate")),
        "disclosed_time": s.get("DiscTime"),
        "type_of_period": s.get("CurPerType"),
        "type_of_document": doc,
        "period_start": _d(s.get("CurPerSt")),
        "period_end": _d(s.get("CurPerEn")),
        "fiscal_year_start": _d(s.get("CurFYSt")),
        "fiscal_year_end": _d(s.get("CurFYEn")),
        "net_sales": _f(s.get("Sales")),
        "operating_profit": _f(s.get("OP")),
        "ordinary_profit": _f(s.get("OdP")),
        "profit": _f(s.get("NP")),
        "eps": _f(s.get("EPS")),
        "f2_net_sales": _f(s.get("FSales2Q")),
        "f2_operating_profit": _f(s.get("FOP2Q")),
        "f2_ordinary_profit": _f(s.get("FOdP2Q")),
        "f2_profit": _f(s.get("FNP2Q")),
        "f2_eps": _f(s.get("FEPS2Q")),
        "fy_net_sales": _f(s.get("FSales")),
        "fy_operating_profit": _f(s.get("FOP")),
        "fy_ordinary_profit": _f(s.get("FOdP")),
        "fy_profit": _f(s.get("FNP")),
        "fy_eps": _f(s.get("FEPS")),
        "is_revision": ("Revision" in doc or "Forecast" in doc)
                       and "FinancialStatements" not in doc,
        "raw_json": json.dumps(s, ensure_ascii=False),
    }
    return apply_value_fix(apply_period_fix(row, default_period_fixes() if fixes is None else fixes))


def upsert_statements(db: Session, rows: list[dict], *, commit: bool = True) -> None:
    dropped = default_dropped_disclosures()
    rows = [{**r, "source": SOURCE_JQUANTS} for r in rows if r["disclosed_date"] and r["disclosure_no"] not in dropped]
    nos = [r["disclosure_no"] for r in rows]
    xbrl = {}
    for i in range(0, len(nos), 500):
        xbrl.update({s.disclosure_no: s for s in db.query(Statement).filter(
            Statement.disclosure_no.in_(nos[i:i + 500]), Statement.source == SOURCE_XBRL)})
    plain = []
    for r in rows:
        s = xbrl.get(r["disclosure_no"])
        if s is None:
            plain.append(r)
            continue
        s.raw_json = r["raw_json"]
        for col in STATEMENT_META_COLUMNS:
            setattr(s, col, r[col])
        for col in STATEMENT_NUMERIC_COLUMNS:
            if getattr(s, col) is None and r[col] is not None:
                setattr(s, col, r[col])
    upsert(db, Statement, plain, commit=False)
    if commit:
        db.commit()


def _jquants_seen(db: Session, nos: list[str]) -> set[str]:
    out: set[str] = set()
    for i in range(0, len(nos), 500):
        out.update(no for no, raw in db.query(Statement.disclosure_no, Statement.raw_json).filter(
            Statement.disclosure_no.in_(nos[i:i + 500])) if raw and not is_xbrl_raw(raw))
    return out


def ingest_statements_for_date(
    db: Session, jq: JQuantsClient, day: str, *, commit: bool = True, warn: bool = False,
) -> int:
    pairs = [(s, _statement_row(s)) for s in jq.fins_summary(date=day)]
    dropped = default_dropped_disclosures()
    pairs = [(s, r) for s, r in pairs if r["disclosed_date"] and r["disclosure_no"] not in dropped]
    rows = [r for _, r in pairs]
    known = _jquants_seen(db, [r["disclosure_no"] for r in rows]) if warn else set()
    upsert_statements(db, rows, commit=commit)
    if warn:
        warn_period_candidates(db, [(r, _d(s.get("NxtFYSt"))) for s, r in pairs
                                    if r["disclosure_no"] not in known])
    return len(rows)


def ingest_statements_for_code(db: Session, jq: JQuantsClient, code: str) -> int:
    dropped = default_dropped_disclosures()
    rows = [_statement_row(s) for s in jq.fins_summary(code=code)]
    rows = [r for r in rows if r["disclosed_date"] and r["disclosure_no"] not in dropped]
    upsert_statements(db, rows)
    return len(rows)


_ALERT_FLAGS = {
    "restricted": "Restricted", "daily_publication": "DailyPublication", "monitoring": "Monitoring",
    "restricted_by_jsf": "RestrictedByJSF", "precaution_by_jsf": "PrecautionByJSF",
    "unclear_or_sec_on_alert": "UnclearOrSecOnAlert",
}
_ALERT_NUMBERS = {
    "short_out": "ShrtOut", "short_out_chg": "ShrtOutChg", "short_out_ratio": "ShrtOutRatio",
    "long_out": "LongOut", "long_out_chg": "LongOutChg", "long_out_ratio": "LongOutRatio", "sl_ratio": "SLRatio",
    "short_neg_out": "ShrtNegOut", "short_neg_out_chg": "ShrtNegOutChg",
    "short_std_out": "ShrtStdOut", "short_std_out_chg": "ShrtStdOutChg",
    "long_neg_out": "LongNegOut", "long_neg_out_chg": "LongNegOutChg",
    "long_std_out": "LongStdOut", "long_std_out_chg": "LongStdOutChg",
}
_BALANCE_NUMBERS = {
    "short_vol": "ShrtVol", "long_vol": "LongVol", "short_neg_vol": "ShrtNegVol", "long_neg_vol": "LongNegVol",
    "short_std_vol": "ShrtStdVol", "long_std_vol": "LongStdVol",
    "short_val": "ShrtVal", "long_val": "LongVal", "short_neg_val": "ShrtNegVal", "long_neg_val": "LongNegVal",
    "short_std_val": "ShrtStdVal", "long_std_val": "LongStdVal",
}
DAILY_BALANCES_FROM = date(2026, 9, 25)


def _margin_alert_row(r: dict) -> dict:
    return {
        "code": r["Code"], "app_date": _d(r["AppDate"]), "pub_date": _d(r["PubDate"]),
        "reg_class": r["TSEMrgnRegCls"],
        **{col: _flag(r["PubReason"][key]) for col, key in _ALERT_FLAGS.items()},
        **{col: _f(r[key]) for col, key in _ALERT_NUMBERS.items()},
    }


def _margin_balance_row(r: dict) -> dict:
    return {
        "code": r["Code"], "date": _d(r["Date"]), "pub_date": _d(r["PubDate"]), "iss_type": r["IssType"],
        **{col: _f(r[key]) for col, key in _BALANCE_NUMBERS.items()},
    }


def _save_margin(db: Session, alerts: list[dict], balances: list[dict]) -> tuple[int, int]:
    def save() -> None:
        upsert(db, MarginAlert, [_margin_alert_row(r) for r in alerts], commit=False)
        upsert(db, MarginBalance, [_margin_balance_row(r) for r in balances], commit=False)

    run_sqlite_write(db, save)
    return len(alerts), len(balances)


def ingest_margin_published(db: Session, jq: JQuantsClient, day: str) -> tuple[int, int]:
    return _save_margin(db, jq.margin_alert(day), jq.margin_interest(published_date=day))


def _balance_days(days: list[str]) -> set[str]:
    weekly = {_d(d).isocalendar()[:2]: d for d in days if _d(d) < DAILY_BALANCES_FROM}
    return {*weekly.values(), *(d for d in days if _d(d) >= DAILY_BALANCES_FROM)}


def _backfill_margin(db: Session, jq: JQuantsClient, days: list[str], progress_every: int = 100) -> None:
    alerts_done = {d.isoformat() for (d,) in db.query(MarginAlert.pub_date).distinct()}
    balances_done = {d.isoformat() for (d,) in db.query(MarginBalance.date).distinct()}
    balance_days = _balance_days(sorted(days)) - balances_done
    todo = [d for d in sorted(days) if d not in alerts_done or d in balance_days]
    print(f"信用規制と信用残高: 未取得 {len(todo)}日分")
    for i, d in enumerate(todo, 1):
        n_a, n_b = _save_margin(db, jq.margin_alert(d) if d not in alerts_done else [],
                                jq.margin_interest(date=d) if d in balance_days else [])
        if i % progress_every == 0 or i == len(todo):
            print(f"  [{i}/{len(todo)}] {d}  信用規制{n_a} 信用残高{n_b}", flush=True)


def run_margin_backfill(db: Session, years: int) -> None:
    today = date.today()
    with JQuantsClient() as jq:
        days = jq.trading_days((today - timedelta(days=int(365.25 * years))).isoformat(), today.isoformat())
        _backfill_margin(db, jq, days)


def _prev_trading_day(db: Session, day: str) -> date | None:
    return db.query(func.max(DailyPrice.date)).filter(DailyPrice.date < _d(day)).scalar()


DAILY_LOCK_ATTEMPTS = 10
DAILY_LOCK_SLEEP_S = 5.0
DAILY_LOCK_SLEEP_CAP_S = 60.0


def _run_daily_once(db: Session, day: str) -> int:
    prev = _prev_trading_day(db, day)
    db.commit()
    with JQuantsClient() as jq:
        n_m = ingest_master(db, jq)
        px_rows = _ingest_day(db, jq, day)
        n_p = len(px_rows)
        adjusted = refresh_adjusted(db, px_rows)
        n_t = ingest_topix(db, jq, from_=day, to=day)
        n_s = ingest_statements_for_date(db, jq, day, warn=True)
        n_late = 0
        if prev is not None:
            before = db.query(func.count()).filter(Statement.disclosed_date == prev).scalar()
            ingest_statements_for_date(db, jq, prev.isoformat(), warn=True)
            n_late = db.query(func.count()).filter(Statement.disclosed_date == prev).scalar() - before
            ingest_margin_published(db, jq, prev.isoformat())
        n_a, n_b = ingest_margin_published(db, jq, day)
    late = f" / {prev}の追加決算{n_late}" if prev is not None else ""
    adj = f" / 権利落ちで調整後を計算し直し {','.join(adjusted)}" if adjusted else ""
    print(f"{day}: 銘柄{n_m} / 株価{n_p} / TOPIX{n_t} / 決算{n_s}{late}{adj} / 信用規制{n_a} / 信用残高{n_b}")
    return n_p + n_t + n_s + n_late


def _run_prices_once(db: Session, day: str) -> int:
    counts = prior_counts(db, _d(day))
    db.commit()
    with JQuantsClient() as jq:
        rows = _day_rows(jq, day)
        if not rows or is_short(len(rows), counts):
            print(f"{day}: 株価{len(rows)} で揃っていないので入れない")
            return 0
        n_t = ingest_topix(db, jq, from_=day, to=day)
        if not n_t:
            print(f"{day}: TOPIX がまだ無いので株価{len(rows)} を入れない")
            return 0
        upsert(db, DailyPrice, rows)
        adjusted = refresh_adjusted(db, rows)
    adj = f" / 権利落ちで調整後を計算し直し {','.join(adjusted)}" if adjusted else ""
    print(f"{day}: 株価{len(rows)} / TOPIX{n_t}{adj}")
    return len(rows) + n_t


def run_daily(
    db: Session, day: str | None = None, *, prices_only: bool = False,
    attempts: int = DAILY_LOCK_ATTEMPTS, sleep=time.sleep,
    lock_sleep_s: float = DAILY_LOCK_SLEEP_S, lock_sleep_cap_s: float = DAILY_LOCK_SLEEP_CAP_S,
) -> int:
    day = day or date.today().strftime("%Y-%m-%d")
    once = _run_prices_once if prices_only else _run_daily_once
    delay = lock_sleep_s
    for attempt in range(1, attempts + 1):
        try:
            return once(db, day)
        except OperationalError as exc:
            db.rollback()
            if not is_sqlite_lock(exc) or attempt >= attempts:
                raise
            print(
                f"run_daily locked (attempt {attempt}/{attempts}); retry in {delay:g}s",
                flush=True,
            )
            sleep(delay)
            delay = min(delay * 2, lock_sleep_cap_s)
    raise RuntimeError("run_daily attempts exhausted")


class BackfillError(RuntimeError):
    def __init__(self, code: str, message: str, *, failed_day: str | None = None) -> None:
        self.code = code
        self.failed_day = failed_day
        super().__init__(message)


def run_backfill(db: Session, years: int = 5, progress_every: int = 20) -> None:
    start_d = date.today() - timedelta(days=int(365.25 * years))
    start = start_d.strftime("%Y-%m-%d")
    today = date.today().strftime("%Y-%m-%d")

    with JQuantsClient() as jq:
        print("銘柄マスタを取得中...")
        ingest_master(db, jq)

        print("TOPIXを取得中...")
        n = ingest_topix(db, jq, from_=start, to=today)
        print(f"  TOPIX {n}件")

        print("取引カレンダーを取得中...")
        try:
            days = jq.trading_days(start, today)
        except RuntimeError as exc:
            raise BackfillError(
                "CALENDAR_EMPTY" if "CALENDAR_EMPTY" in str(exc) else "BACKFILL_INCOMPLETE",
                str(exc),
            ) from exc
        if not days:
            raise BackfillError(
                "BACKFILL_INCOMPLETE",
                "CALENDAR_EMPTY: trading day list is empty",
            )
        print(f"  営業日 {len(days)}日分を取得します (推定 {len(days) * 2 / 60:.0f}分)")

        done = {d for (d,) in db.query(DailyPrice.date).distinct().all()}
        todo = [d for d in days if _d(d) not in done]
        print(f"  未取得: {len(todo)}日分")

        for i, d in enumerate(todo, 1):
            try:
                n_p = ingest_prices_for_date(db, jq, d, commit=False)
                n_s = ingest_statements_for_date(db, jq, d, commit=False)
                db.commit()
            except Exception as exc:
                db.rollback()
                raise BackfillError(
                    "BACKFILL_INCOMPLETE",
                    f"{d} の取込に失敗しました: {exc}",
                    failed_day=d,
                ) from exc
            if i % progress_every == 0 or i == len(todo):
                pct = i / len(todo) * 100
                print(f"  [{i}/{len(todo)} {pct:.0f}%] {d}  株価{n_p} 決算{n_s}")
        _backfill_margin(db, jq, days)
    print("バックフィル完了")


def run_refetch_prices(db: Session, progress_every: int = 20) -> int:
    days = [d for (d,) in db.query(DailyPrice.date)
            .filter(DailyPrice.upper_limit.is_(None), DailyPrice.lower_limit.is_(None))
            .distinct().order_by(DailyPrice.date).all()]
    print(f"取り直す日 {len(days)}日分 (推定 {len(days) / 60:.0f}分)")
    failed = []
    with JQuantsClient() as jq:
        for i, d in enumerate(days, 1):
            try:
                n = ingest_prices_for_date(db, jq, d.isoformat())
            except Exception as exc:
                db.rollback()
                print(f"fail refetch {d}: {exc}")
                failed.append(d)
                continue
            if i % progress_every == 0 or i == len(days):
                print(f"  [{i}/{len(days)} {i / len(days) * 100:.0f}%] {d}  株価{n}")
    print(f"取り直し完了 failed={len(failed)}")
    return len(failed)
