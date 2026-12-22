from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from .adjust import RIGHTS_ISSUE

COLUMNS = ["code", "ts", "open", "high", "low", "close", "volume"]
PERIOD = "7d"
SPLIT_RATIO = 1.2


def yahoo_symbol(code: str) -> str:
    if code[4:] != "0":
        raise ValueError(f"普通株の 5 桁コードではない: {code}")
    return f"{code[:4]}.T"


def day_path(root: Path, d: date) -> Path:
    return Path(root) / f"{d:%Y}" / f"{d.isoformat()}.parquet"


def fetch(code: str, ticker: Callable | None = None) -> pd.DataFrame:
    import yfinance as yf
    from yfinance.exceptions import YFPricesMissingError

    ticker = ticker or yf.Ticker
    try:
        df = ticker(yahoo_symbol(code)).history(
            period=PERIOD, interval="1m", auto_adjust=False, actions=False, raise_errors=True)
    except YFPricesMissingError:
        return pd.DataFrame(columns=COLUMNS)
    except KeyError as e:
        if e.args == ("tradingPeriods",):
            return pd.DataFrame(columns=COLUMNS)
        raise
    return normalize(code, df)


def normalize(code: str, df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)
    out = df.reset_index().rename(columns=str.lower).rename(columns={"datetime": "ts"})
    out.insert(0, "code", code)
    out["ts"] = pd.to_datetime(out["ts"]).dt.tz_convert("Asia/Tokyo")
    out["volume"] = out["volume"].fillna(0).astype("int64")
    return out[COLUMNS]


def split_days(bars: pd.DataFrame) -> dict[date, pd.DataFrame]:
    if bars.empty:
        return {}
    return {d: g for d, g in bars.groupby(bars["ts"].dt.date)}


def read_day(root: Path, d: date, codes: Iterable[str] | None = None) -> pd.DataFrame:
    path = day_path(root, d)
    if not path.is_file():
        return pd.DataFrame(columns=COLUMNS)
    filters = [("code", "in", list(codes))] if codes is not None else None
    return pd.read_parquet(path, filters=filters)


def first_trades(root: Path, wanted: dict[tuple[str, date], str]
                 ) -> dict[tuple[str, date], tuple[str, float] | None]:
    days: dict[date, set[str]] = {}
    for code, d in wanted:
        days.setdefault(d, set()).add(code)
    out: dict[tuple[str, date], tuple[str, float] | None] = {}
    for d, codes in sorted(days.items()):
        bars = read_day(root, d, codes)
        if bars.empty:
            continue
        bars = bars.assign(hm=bars["ts"].dt.strftime("%H:%M")).sort_values(["code", "ts"])
        for code, g in bars.groupby("code"):
            hit = g[(g["volume"] > 0) & (g["hm"] >= wanted[(code, d)])]
            out[(code, d)] = (hit["hm"].iloc[0], float(hit["open"].iloc[0])) if len(hit) else None
    return out


def write_day(root: Path, d: date, new: pd.DataFrame) -> int:
    path = day_path(root, d)
    old = read_day(root, d)
    add = new[~new["code"].isin(set(old["code"]))]
    if add.empty:
        return 0
    out = pd.concat([old, add], ignore_index=True) if not old.empty else add
    out = out.sort_values(["code", "ts"]).reset_index(drop=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    out.to_parquet(tmp, index=False, compression="zstd")
    tmp.replace(path)
    return int(add["code"].nunique())


def daily_context(db: Session, since: date) -> tuple[date | None, pd.DataFrame]:
    asof = db.execute(text("SELECT MAX(date) FROM daily_prices")).scalar()
    rows = db.execute(
        text("SELECT code, date, high, adj_factor FROM daily_prices WHERE date >= :d"),
        {"d": since.isoformat()}).all()
    daily = pd.DataFrame(rows, columns=["code", "date", "high", "adj_factor"])
    daily["date"] = pd.to_datetime(daily["date"]).dt.date
    return (date.fromisoformat(str(asof)) if asof else None), daily


def writable(code: str, d: date, latest: date, asof: date | None, bars: pd.DataFrame,
             daily: pd.DataFrame) -> bool:
    if d == latest:
        return True
    if asof is None or asof < latest:
        return False
    mine = daily[daily["code"] == code]
    after = mine[(mine["date"] > d) & (mine["date"] <= latest)]
    if (after["adj_factor"].fillna(1.0) != 1.0).any():
        return False
    day = mine[mine["date"] == d]
    if day.empty or not day["high"].iloc[0]:
        return False
    ratio = float(bars["high"].max()) / float(day["high"].iloc[0])
    return 1 / SPLIT_RATIO <= ratio <= SPLIT_RATIO


def collect(codes: list[str], fetcher: Callable[[str], pd.DataFrame], *, sleep: float = 0.5,
            rate_limit_waits: tuple[float, ...] = (60.0, 300.0),
            log: Callable[[str], None] = print) -> tuple[dict[str, pd.DataFrame], dict[str, int]]:
    from yfinance.exceptions import YFRateLimitError

    got: dict[str, pd.DataFrame] = {}
    stats = {"ok": 0, "empty": 0, "failed": 0, "rate_limited": 0}
    for i, code in enumerate(codes):
        for wait in (*rate_limit_waits, None):
            try:
                df = fetcher(code)
                break
            except YFRateLimitError:
                stats["rate_limited"] += 1
                if wait is None:
                    log(f"rate limit で打ち切り {i}/{len(codes)}（残りは次の回）")
                    stats["failed"] += len(codes) - i
                    return got, stats
                log(f"rate limit {code} {wait:.0f}s 待つ")
                time.sleep(wait)
            except Exception as e:
                log(f"fail {code}: {type(e).__name__}: {str(e)[:120]}")
                stats["failed"] += 1
                df = None
                break
        if df is not None:
            if df.empty:
                stats["empty"] += 1
            else:
                got[code] = df
                stats["ok"] += 1
        if (i + 1) % 500 == 0:
            log(f"[{i + 1}/{len(codes)}] ok={stats['ok']} empty={stats['empty']} failed={stats['failed']}")
        if sleep:
            time.sleep(sleep)
    return got, stats


def store(root: Path, got: dict[str, pd.DataFrame], asof: date | None,
          daily: pd.DataFrame) -> dict[str, int]:
    per_day: dict[date, list[pd.DataFrame]] = {}
    skipped = 0
    by_code = {code: split_days(bars) for code, bars in got.items()}
    if not by_code:
        return {"days": 0, "added": 0, "skipped": 0}
    latest = max(max(days) for days in by_code.values())
    for code, days in by_code.items():
        for d, g in days.items():
            if writable(code, d, latest, asof, g, daily):
                per_day.setdefault(d, []).append(g)
            else:
                skipped += 1
    added = 0
    for d in sorted(per_day):
        added += write_day(root, d, pd.concat(per_day[d], ignore_index=True))
    return {"days": len(per_day), "added": added, "skipped": skipped}


def adjust(db: Session, bars: pd.DataFrame) -> pd.DataFrame:
    if bars.empty:
        return bars
    rows = db.execute(
        text("SELECT code, date, adj_factor, ex_rt FROM daily_prices "
             "WHERE code IN :codes AND adj_factor IS NOT NULL AND adj_factor != 1")
        .bindparams(bindparam("codes", expanding=True)),
        {"codes": sorted(set(bars["code"]))}).all()
    out = bars.copy()
    day = out["ts"].dt.date
    price = pd.Series(1.0, index=out.index)
    vol = pd.Series(1.0, index=out.index)
    for code, d, factor, ex_rt in rows:
        d = date.fromisoformat(str(d))
        hit = (out["code"] == code) & (day < d)
        price[hit] *= factor
        if ex_rt != RIGHTS_ISSUE:
            vol[hit] *= factor
    for c in ("open", "high", "low", "close"):
        out[c] = out[c] * price
    out["volume"] = out["volume"] / vol
    return out


def load(root: Path, code: str, start: date, end: date, db: Session | None = None) -> pd.DataFrame:
    days = sorted(p for p in Path(root).glob("*/*.parquet")
                  if start.isoformat() <= p.stem <= end.isoformat())
    parts = [pd.read_parquet(p, filters=[("code", "==", code)]) for p in days]
    parts = [p for p in parts if not p.empty]
    if not parts:
        return pd.DataFrame(columns=COLUMNS)
    bars = pd.concat(parts, ignore_index=True).sort_values("ts").reset_index(drop=True)
    return adjust(db, bars) if db is not None else bars
