from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from ..db import run_sqlite_write, upsert
from ..models import Base, IndexBar, MarginAlert, MarginBalance, SectorShortSelling, ShortPosition
from .jquants import JQuantsClient
from .jquants_names import INDEX_NAMES, SECTOR33_NAMES
from .wire import _d, _f, _flag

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


def _index_bar_row(r: dict) -> dict:
    return {"code": r["Code"], "date": _d(r["Date"]), "name": INDEX_NAMES.get(r["Code"]),
            "open": _f(r["O"]), "high": _f(r["H"]), "low": _f(r["L"]), "close": _f(r["C"])}


def _sector_short_row(r: dict) -> dict:
    return {"date": _d(r["Date"]), "s33": r["S33"], "sector33": SECTOR33_NAMES.get(r["S33"]),
            "sell_ex_short_value": _f(r["SellExShortVa"]),
            "short_restricted_value": _f(r["ShrtWithResVa"]), "short_unrestricted_value": _f(r["ShrtNoResVa"])}


def _text(v: str | None) -> str | None:
    s = (v or "").strip()
    return None if s in ("", "-") else s


def _short_position_row(r: dict) -> dict:
    return {"code": r["Code"], "disc_date": _d(r["DiscDate"]), "calc_date": _d(r["CalcDate"]),
            "seller": _text(r["SSName"]), "client": _text(r["DICName"]), "fund": _text(r["FundName"]),
            "ratio": _f(r["ShrtPosToSO"]), "shares": _f(r["ShrtPosShares"]), "units": _f(r["ShrtPosUnits"]),
            "prev_calc_date": _d(r["PrevRptDate"]), "prev_ratio": _f(r["PrevRptRatio"]), "notes": _text(r["Notes"])}


def _every_day(days: list[str]) -> set[str]:
    return set(days)


def _balance_days(days: list[str]) -> set[str]:
    weekly = {_d(d).isocalendar()[:2]: d for d in days if _d(d) < DAILY_BALANCES_FROM}
    return {*weekly.values(), *(d for d in days if _d(d) >= DAILY_BALANCES_FROM)}


@dataclass(frozen=True)
class Feed:
    label: str
    model: type[Base]
    key: str
    fetch: Callable[[JQuantsClient, str], list[dict]]
    row: Callable[[dict], dict]
    published: Callable[[JQuantsClient, str], list[dict]] | None = None
    days: Callable[[list[str]], set[str]] = _every_day
    numbered: bool = False


FEEDS = (
    Feed("信用規制", MarginAlert, "pub_date", lambda jq, d: jq.margin_alert(d), _margin_alert_row),
    Feed("信用残高", MarginBalance, "date", lambda jq, d: jq.margin_interest(date=d), _margin_balance_row,
         published=lambda jq, d: jq.margin_interest(published_date=d), days=_balance_days),
    Feed("指数", IndexBar, "date", lambda jq, d: jq.index_bars(d), _index_bar_row),
    Feed("業種別空売り", SectorShortSelling, "date", lambda jq, d: jq.short_ratio(d), _sector_short_row),
    Feed("空売り残高", ShortPosition, "disc_date", lambda jq, d: jq.short_sale_report(d), _short_position_row,
         numbered=True),
)


def _save(db: Session, feed: Feed, raw: list[dict]) -> int:
    rows = [feed.row(r) for r in raw]
    if not rows:
        return 0
    if feed.numbered:
        rows = [{**r, "seq": i} for i, r in enumerate(rows, 1)]

    def write() -> None:
        if feed.numbered:
            key = getattr(feed.model, feed.key)
            db.query(feed.model).filter(key.in_({r[feed.key] for r in rows})).delete(synchronize_session=False)
        upsert(db, feed.model, rows, commit=False)

    run_sqlite_write(db, write)
    return len(rows)


def ingest_day(db: Session, jq: JQuantsClient, day: str) -> str:
    return " / ".join(f"{f.label}{_save(db, f, (f.published or f.fetch)(jq, day))}" for f in FEEDS)


def backfill(db: Session, jq: JQuantsClient, days: list[str], progress_every: int = 100) -> None:
    for feed in FEEDS:
        done = {d.isoformat() for (d,) in db.query(getattr(feed.model, feed.key)).distinct()}
        todo = sorted(feed.days(sorted(days)) - done)
        print(f"{feed.label}: 未取得 {len(todo)}日分", flush=True)
        for i, d in enumerate(todo, 1):
            n = _save(db, feed, feed.fetch(jq, d))
            if i % progress_every == 0 or i == len(todo):
                print(f"  [{i}/{len(todo)}] {d}  {feed.label}{n}", flush=True)


def run_backfill(db: Session, years: int) -> None:
    today = date.today()
    with JQuantsClient() as jq:
        backfill(db, jq, jq.trading_days((today - timedelta(days=int(365.25 * years))).isoformat(), today.isoformat()))
