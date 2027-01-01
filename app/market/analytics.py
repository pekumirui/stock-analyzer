from bisect import bisect_right
from collections import defaultdict
from itertools import groupby
from datetime import date, datetime, timedelta
from math import log
from types import SimpleNamespace

import pandas as pd
import numpy as np
from sqlalchemy import func, select, text, tuple_
from sqlalchemy.orm import Session, defer

from ..config import STAGE_PARAMS as P, EARNINGS_PARAMS as EP, RS_PRODUCT_CATEGORIES, SPAN_52W_DAYS
from ..models import DailyPrice, Topix, Indicator, Statement, EarningsEvent, Stock, XbrlFiling
from ..db import WRITE_CHUNK_SIZE, upsert
from .forecast_range import CURRENT_KEYS, NEXT_KEYS, bounds_of, half_keys, parse_raw
from .wire import _f
from .intraday import first_trades
from .price_limit import at_limit
from .stock_classes import relisted_days
from .withdrawals import Withdrawn, withdrawn_items
from ..xbrl.fs_chart import SHORT_YEAR_GAP_DAYS
from ..xbrl.gross_profit import attach_gross_profit
from ..xbrl.normalize import MappingBook, actuals_of_period, mapping_book
from ..share_paths import share_path
from ..point_in_time import visible


def rs_universe_codes(db: Session) -> set[str] | None:
    has = db.query(Stock.code).filter(Stock.product_category.isnot(None)).limit(1).first()
    if has is None:
        return None
    return {c for (c,) in db.query(Stock.code).filter(
        Stock.product_category.in_(RS_PRODUCT_CATEGORIES)).all()}


PRICE_COLUMNS = ("adj_close", "close", "adj_volume", "volume", "adj_high", "high", "adj_low", "low")
INDICATOR_CODES_PER_CHUNK = 10
EVENT_CODES_PER_CHUNK = 500
UNRANKED = 0


def price_frame(db: Session, codes: list[str] | None = None) -> pd.DataFrame:
    sql = f"SELECT code, CAST(julianday(date) - 1721424.5 AS INTEGER), {', '.join(PRICE_COLUMNS)} FROM daily_prices"
    if codes is not None:
        sql += f" WHERE code IN ({', '.join('?' * len(codes))})"
    cur = db.connection().exec_driver_sql(sql + " ORDER BY code, date", tuple(codes or ()))
    names: dict[str, str] = {}
    days: dict[int, date] = {}
    parts = []
    while rows := cur.fetchmany(20_000):
        cols = list(zip(*rows))
        part = {"code": [names.setdefault(x, x) for x in cols[0]],
                "date": [days.get(x) or days.setdefault(x, date.fromordinal(x)) for x in cols[1]]}
        for name, col in zip(PRICE_COLUMNS, cols[2:]):
            part[name] = np.array(col, dtype=float)
        parts.append(pd.DataFrame(part))
        del rows, cols, part
    if not parts:
        return pd.DataFrame(columns=["code", "date", "adj_close", "close", "adj_volume", "volume",
                                     "adj_high", "adj_low"])
    df = pd.concat(parts, ignore_index=True)
    del parts
    df["adj_close"] = df["adj_close"].fillna(df["close"])
    df["volume"] = df["adj_volume"].fillna(df["volume"])
    df["adj_high"] = df["adj_high"].fillna(df["high"])
    df["adj_low"] = df["adj_low"].fillna(df["low"])
    df = df.drop(columns=["high", "low"])
    return df.dropna(subset=["adj_close"])


def indicator_codes(db: Session) -> list[str]:
    priced = sorted(c for (c,) in db.query(DailyPrice.code).distinct().all())
    universe = rs_universe_codes(db)
    return priced if universe is None else [c for c in priced if c in universe]


def _rs_raw(close: np.ndarray) -> np.ndarray:
    r = {}
    with np.errstate(divide="ignore", invalid="ignore"):
        for n in (63, 126, 189, 252):
            r[n] = np.full(len(close), np.nan)
            r[n][n:] = close[n:] / close[:-n] - 1
    return (r[63] * 0.4 + r[126] * 0.2 + r[189] * 0.2 + r[252] * 0.2) * 100


def _rs_raw_by_listing(ordinals: np.ndarray, close: np.ndarray, relisted: list[date]) -> np.ndarray:
    starts = np.searchsorted(ordinals, [d.toordinal() for d in relisted])
    return np.concatenate([_rs_raw(part) for part in np.split(close, starts)])


def _rank_by_day(day: np.ndarray, value: np.ndarray) -> np.ndarray:
    out = np.full(len(day), UNRANKED, dtype=np.uint8)
    for d in np.unique(day):
        idx = np.flatnonzero(day == d)
        pct = pd.Series(value[idx]).rank(pct=True, method="average").to_numpy()
        out[idx] = np.nan_to_num(np.ceil(pct * 99).clip(1, 99), nan=UNRANKED)
    return out


RankTable = tuple[dict[str, tuple[int, int]], np.ndarray, np.ndarray]


_PRICED = "(adj_close IS NOT NULL OR close IS NOT NULL)"


def _ranked_since(db: Session, chunks: list[list[str]], ranked_rows: int) -> int | None:
    since = None
    for chunk in chunks:
        first = db.connection().exec_driver_sql(
            "SELECT min(CAST(julianday(COALESCE("
            f"(SELECT date FROM daily_prices p WHERE p.code = u.code AND {_PRICED} ORDER BY date DESC LIMIT 1 OFFSET ?),"
            f" (SELECT min(date) FROM daily_prices p WHERE p.code = u.code AND {_PRICED}))) - 1721424.5 AS INTEGER))"
            f" FROM (SELECT DISTINCT code FROM daily_prices WHERE code IN ({', '.join('?' * len(chunk))})) u",
            (ranked_rows - 1, *chunk)).scalar()
        if first is not None:
            since = first if since is None else min(since, first)
    return since


def _rs_ranks(db: Session, chunks: list[list[str]], ranked_rows: int,
              relisted: dict[str, list[date]]) -> tuple[RankTable, list[date]]:
    since = _ranked_since(db, chunks, ranked_rows)
    if since is None:
        return ({}, np.empty(0, np.int32), np.empty(0, np.uint8)), []
    since_day = date.fromordinal(since).isoformat()
    total = sum(db.connection().exec_driver_sql(
        f"SELECT count(*) FROM daily_prices WHERE code IN ({', '.join('?' * len(chunk))})"
        f" AND {_PRICED} AND date >= ?", (*chunk, since_day)).scalar() for chunk in chunks)
    day, raw = np.empty(total, np.int32), np.empty(total)
    spans, at, seen = {}, 0, set()
    for chunk in chunks:
        rows_of = db.connection().exec_driver_sql(
            "SELECT code, CAST(julianday(date) - 1721424.5 AS INTEGER), adj_close, close FROM daily_prices"
            f" WHERE code IN ({', '.join('?' * len(chunk))})"
            f" AND {_PRICED} ORDER BY code, date", tuple(chunk))
        for code, rows in groupby(rows_of, key=lambda r: r[0]):
            _, d, adj_close, close = zip(*rows)
            ordinals = np.array(d, dtype=np.int32)
            seen.update(d)
            adj_close = np.array(adj_close, dtype=float)
            ranked = ordinals >= since
            n = int(ranked.sum())
            day[at:at + n] = ordinals[ranked]
            filled = np.where(np.isnan(adj_close), np.array(close, dtype=float), adj_close)
            raw[at:at + n] = _rs_raw_by_listing(ordinals, filled, relisted.get(code, []))[ranked]
            if n:
                spans[code] = (at, at + n)
            at += n
    return (spans, day, _rank_by_day(day, raw)), [date.fromordinal(d) for d in sorted(seen)]


def compute_indicators(
    db: Session,
    keep_days: int = 400,
    chunk_size: int = WRITE_CHUNK_SIZE,
    codes_per_chunk: int = INDICATOR_CODES_PER_CHUNK,
):
    codes = indicator_codes(db)
    if not codes:
        return
    chunks = [codes[i:i + codes_per_chunk] for i in range(0, len(codes), codes_per_chunk)]
    relisted = relisted_days(db)
    ranks, dates = _rs_ranks(db, chunks, keep_days + P["stage3_lookback"], relisted)
    if not dates:
        return
    cutoff = dates[-keep_days] if len(dates) > keep_days else dates[0]
    for chunk in chunks:
        df = price_frame(db, chunk)
        if df.empty:
            out = pd.DataFrame(columns=["code", "date", *_IND_VALUE_COLS])
        else:
            df["rs_rank"] = _rank_column(df, ranks)
            out = _indicator_rows(df, _listing_no(df, relisted))
            out = out[out["date"] >= cutoff].reset_index(drop=True)
        del df
        sync_indicators(db, out, chunk_size=chunk_size, codes=chunk)
    del ranks
    _drop_indicator_codes(db, set(codes), chunk_size)


def _drop_indicator_codes(db: Session, keep: set[str], chunk_size: int) -> None:
    stale = sorted({c for (c,) in db.query(Indicator.code).distinct().all()} - keep)
    for i in range(0, len(stale), 500):
        db.query(Indicator).filter(Indicator.code.in_(stale[i:i + 500])) \
            .delete(synchronize_session=False)
        db.commit()


def _rank_column(df: pd.DataFrame, ranks: RankTable) -> np.ndarray:
    spans, rank_days, rank_values = ranks
    out = np.full(len(df), np.nan)
    days = np.fromiter((x.toordinal() for x in df["date"]), dtype=np.int32, count=len(df))
    codes = df["code"].to_numpy()
    bounds = np.r_[0, np.flatnonzero(codes[1:] != codes[:-1]) + 1, len(df)]
    for lo, hi in zip(bounds[:-1], bounds[1:]):
        span = spans.get(codes[lo])
        if span is None:
            continue
        have = rank_days[span[0]:span[1]]
        pos = np.searchsorted(have, days[lo:hi])
        ok = pos < len(have)
        ok[ok] = have[pos[ok]] == days[lo:hi][ok]
        out[lo:hi][ok] = rank_values[span[0]:span[1]][pos[ok]]
    out[out == UNRANKED] = np.nan
    return out


def _listing_no(df: pd.DataFrame, relisted: dict[str, list[date]]) -> pd.Series:
    starts = df["code"] != df["code"].shift()
    for code in set(relisted) & set(df["code"].unique()):
        rows = df[df["code"] == code]
        for day in relisted[code]:
            starts[rows.index[rows["date"] >= day][:1]] = True
    return starts.cumsum()


def _indicator_rows(df: pd.DataFrame, listing: pd.Series) -> pd.DataFrame:
    g = df.groupby(listing, group_keys=False)
    df["ma50"] = g["adj_close"].transform(lambda s: s.rolling(50).mean())
    df["ma150"] = g["adj_close"].transform(lambda s: s.rolling(150).mean())
    df["ma200"] = g["adj_close"].transform(lambda s: s.rolling(200).mean())
    df["ma200_slope_1m"] = g["ma200"].transform(lambda s: s / s.shift(21) - 1)
    span_52w = df[["code", "adj_high", "adj_low"]].set_index(pd.DatetimeIndex(df["date"])) \
        .groupby("code").rolling(f"{SPAN_52W_DAYS + 1}D")
    df["high_52w"] = span_52w["adj_high"].max().to_numpy()
    df["low_52w"] = span_52w["adj_low"].min().to_numpy()
    df["avg_volume_50"] = g["volume"].transform(lambda s: s.rolling(50).mean())
    df["rs_raw"] = g["adj_close"].transform(lambda s: _rs_raw(s.to_numpy()))

    in_band = ((df["adj_close"] >= df["ma200"] * (1 - P["stage1_band"])) &
               (df["adj_close"] <= df["ma200"] * (1 + P["stage1_band"]))).astype(float)
    df["band_ratio"] = in_band.groupby(listing).transform(
        lambda s: s.rolling(P["stage1_band_days"]).mean())

    c = df["adj_close"]

    def per_code(s: pd.Series, f) -> pd.Series:
        return s.groupby(listing).transform(f)

    up = (g["ma200"].diff() > 0).astype(float)
    ma200_rising = per_code(up, lambda s: s.rolling(P["ma200_up_days"]).min()) == 1
    stage2 = (
        (c > df["ma150"]) & (c > df["ma200"]) &
        (df["ma150"] > df["ma200"]) &
        ma200_rising &
        (df["ma50"] > df["ma150"]) & (df["ma50"] > df["ma200"]) &
        (c > df["ma50"]) &
        (c >= df["low_52w"] * P["low52_margin"]) &
        (c >= df["high_52w"] * P["high52_margin"]) &
        (df["rs_rank"] >= P["rs_min_stage2"])
    )
    stage4 = (
        (c < df["ma200"]) &
        (df["ma200_slope_1m"] < P["ma200_down_th"]) &
        (c <= df["low_52w"] * P["stage4_near_low"])
    )

    lb = P["stage3_lookback"]
    recent_s2 = per_code(stage2.astype(float), lambda s: s.rolling(lb, min_periods=1).max()) == 1
    slope = df["ma200_slope_1m"]
    slope_peak = per_code(slope, lambda s: s.rolling(lb, min_periods=1).max())
    stalled = (slope.abs() < P["ma200_flat_th"]) | \
        ((slope > 0) & (slope <= slope_peak * P["stage3_slope_decay"]))
    prev_c = g["adj_close"].shift(1)
    tr = pd.concat([df["adj_high"], prev_c], axis=1).max(axis=1) - \
        pd.concat([df["adj_low"], prev_c], axis=1).min(axis=1)
    n_atr = P["stage3_atr_days"]
    atr_pct = per_code(tr, lambda s: s.rolling(n_atr).mean()) / c
    wider = atr_pct > per_code(atr_pct, lambda s: s.shift(n_atr))
    heavy_down = ((c < prev_c) &
                  (df["volume"] >= g["avg_volume_50"].shift(1) * P["stage3_vol_mult"])).astype(float)
    heavy_down = per_code(heavy_down, lambda s: s.rolling(P["stage3_vol_days"], min_periods=1).max()) == 1
    stage3 = recent_s2 & stalled & (wider | heavy_down)
    del up, prev_c, tr, atr_pct, slope_peak

    stage1 = (
        (slope.abs() < P["ma200_flat_th"]) &
        (df["band_ratio"] >= P["stage1_band_ratio"])
    )
    df["stage"] = np.select([stage2, stage4, stage3, stage1], [2, 4, 3, 1], default=np.nan)

    cols = ["code", "date", "adj_close", "ma50", "ma150", "ma200", "ma200_slope_1m",
            "high_52w", "low_52w", "rs_raw", "rs_rank", "stage", "avg_volume_50"]
    return df[cols].rename(columns={"adj_close": "close"})


_IND_VALUE_COLS = ["close", "ma50", "ma150", "ma200", "ma200_slope_1m", "high_52w", "low_52w",
                   "rs_raw", "rs_rank", "stage", "avg_volume_50"]


def sync_indicators(db: Session, out: pd.DataFrame, chunk_size: int = WRITE_CHUNK_SIZE,
                    codes: list[str] | None = None) -> None:
    db.commit()
    sql = f"SELECT code, date, {', '.join(_IND_VALUE_COLS)} FROM indicators"
    if codes is not None:
        sql += f" WHERE code IN ({', '.join('?' * len(codes))})"
    cur = pd.DataFrame(
        db.connection().exec_driver_sql(sql, tuple(codes or ())).fetchall(),
        columns=["code", "date", *_IND_VALUE_COLS],
    )
    db.commit()
    new = out.assign(_key=out["date"].map(date.isoformat)).set_index(["code", "_key"])
    cur = cur.set_index(["code", "date"]).astype(float)
    cur.index = cur.index.set_names(["code", "_key"])

    gone = cur.index.difference(new.index)
    old = cur.reindex(new.index)
    a = new[_IND_VALUE_COLS].astype(float).to_numpy()
    b = old.to_numpy()
    same = (a == b) | (np.isnan(a) & np.isnan(b))
    exists = new.index.isin(cur.index)
    changed = new[~(exists & same.all(axis=1))].reset_index().drop(columns="_key")
    del cur, old, a, b, same

    delete = text("DELETE FROM indicators WHERE code = :code AND date = :date")
    keys = [{"code": c, "date": d} for c, d in gone]
    for i in range(0, len(keys), chunk_size):
        db.execute(delete, keys[i:i + chunk_size])
        db.commit()
    for i in range(0, len(changed), chunk_size):
        rows = changed.iloc[i:i + chunk_size].replace({np.nan: None}).to_dict("records")
        for r in rows:
            r["rs_rank"] = int(r["rs_rank"]) if r["rs_rank"] is not None else None
            r["stage"] = int(r["stage"]) if r["stage"] is not None else None
        upsert(db, Indicator, rows, commit=True)


def no_open_days(db: Session) -> set[tuple[str, date]]:
    one_price = db.connection().exec_driver_sql(
        "SELECT code, CAST(julianday(date) - 1721424.5 AS INTEGER), close, adj_factor, upper_limit, lower_limit"
        " FROM daily_prices WHERE open = high AND high = low AND low = close")
    by_ordinal: dict[int, date] = {}
    out, cand = set(), []
    for code, ordinal, close, factor, ul, ll in one_price:
        d = by_ordinal.get(ordinal) or by_ordinal.setdefault(ordinal, date.fromordinal(ordinal))
        if ul is not None or ll is not None:
            if ul or ll:
                out.add((code, d))
        else:
            cand.append((code, d, close, factor))
    need_prev = [(c, d) for c, d, _, _ in cand]
    prev: dict[tuple[str, date], float] = {}
    for code in {c for c, _ in need_prev}:
        days = sorted(d for c, d in need_prev if c == code)
        rows = (db.query(DailyPrice.date, DailyPrice.close)
                .filter(DailyPrice.code == code, DailyPrice.date < days[-1],
                        DailyPrice.date >= days[0] - timedelta(days=30))
                .order_by(DailyPrice.date).all())
        ds = [r[0] for r in rows]
        for d in days:
            i = int(np.searchsorted(ds, d)) - 1
            if i >= 0:
                prev[(code, d)] = rows[i][1]
    for code, d, close, factor in cand:
        p = prev.get((code, d))
        if at_limit(p * (factor or 1.0) if p else None, close):
            out.add((code, d))
    return out


def is_after_close(ddate: date, dtime: str | None) -> bool:
    close = EP["market_close"] if ddate >= date.fromisoformat(EP["market_close_since"]) \
        else EP["market_close_old"]
    return (dtime or "16:00")[:5] >= close


def reacts_next_day(ddate: date, dtime: str | None) -> bool:
    return is_after_close(ddate, dtime) or (dtime or "")[:5] >= EP["closing_auction"]


def limit_up_closes(db: Session, keys: set[tuple[str, date]],
                    prev_close: dict[tuple[str, date], float]) -> set[tuple[str, date]]:
    out = set()
    keys = sorted(keys)
    for i in range(0, len(keys), 500):
        rows = (db.query(DailyPrice.code, DailyPrice.date, DailyPrice.high, DailyPrice.close,
                         DailyPrice.adj_factor, DailyPrice.upper_limit)
                .filter(tuple_(DailyPrice.code, DailyPrice.date).in_(keys[i:i + 500])).all())
        for code, d, high, close, factor, ul in rows:
            if close is None or close != high:
                continue
            if ul is not None:
                hit = bool(ul)
            else:
                p = prev_close.get((code, d))
                hit = p is not None and close > p * (factor or 1.0) \
                    and at_limit(p * (factor or 1.0), close)
            if hit:
                out.add((code, d))
    return out


def first_disclosures(stmts) -> dict[tuple[str, date], str]:
    first: dict[tuple, tuple[date, str]] = {}
    for code, d, t, fye, period, revision in stmts:
        if revision or d is None:
            continue
        key, cur = (code, fye, period), (d, t or "")
        if key not in first or cur < first[key]:
            first[key] = cur
    out: dict[tuple[str, date], str] = {}
    for (code, _, _), (d, t) in first.items():
        out[(code, d)] = min(out.get((code, d), t), t)
    return out


def bar_target(hm: str) -> str:
    if EP["morning_close"] <= hm <= EP["afternoon_open"]:
        return EP["afternoon_open"]
    return f"{datetime.strptime(hm, '%H:%M') + timedelta(minutes=1):%H:%M}"


def price_arrays(db: Session, codes: list[str]) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    rows_of = db.connection().exec_driver_sql(
        "SELECT code, CAST(julianday(date) - 1721424.5 AS INTEGER), adj_open, open, adj_close, close"
        f" FROM daily_prices WHERE code IN ({', '.join('?' * len(codes))}) AND {_PRICED} ORDER BY code, date",
        tuple(codes))
    days: dict[int, date] = {}
    out = {}
    for code, rows in groupby(rows_of, key=lambda r: r[0]):
        _, ordinals, adj_open, open_, adj_close, close = zip(*rows)
        adj_open, open_ = np.array(adj_open, dtype=float), np.array(open_, dtype=float)
        adj_close, close = np.array(adj_close, dtype=float), np.array(close, dtype=float)
        dates = np.array([days.get(x) or days.setdefault(x, date.fromordinal(x)) for x in ordinals], dtype=object)
        out[code] = (dates, np.where(np.isnan(adj_open), open_, adj_open),
                     np.where(np.isnan(adj_close), close, adj_close), close)
    return out


def _statement_keys(db: Session, codes: list[str]) \
        -> list[tuple[str, date | None, str | None, str | None, str | None, bool]]:
    dates: dict[str, date] = {}
    texts: dict[str, str] = {}
    out = []
    for code, disclosed, at, fye, period, revision in db.connection().exec_driver_sql(
            "SELECT code, disclosed_date, disclosed_time, fiscal_year_end, type_of_period, is_revision FROM statements"
            f" WHERE code IN ({', '.join('?' * len(codes))})", tuple(codes)):
        d = (dates.get(disclosed) or dates.setdefault(disclosed, date.fromisoformat(disclosed))) if disclosed else None
        out.append((texts.setdefault(code, code), d, at and texts.setdefault(at, at),
                    fye and texts.setdefault(fye, fye), period and texts.setdefault(period, period), bool(revision)))
    return out


def compute_earnings_events(db: Session, codes_per_chunk: int = EVENT_CODES_PER_CHUNK):
    tp = pd.DataFrame(db.query(Topix.date, Topix.open, Topix.close).all(),
                      columns=["date", "topen", "tclose"]).sort_values("date")
    if tp.empty:
        return
    tclose = dict(zip(tp["date"], tp["tclose"]))
    topen = dict(zip(tp["date"], tp["topen"]))
    stuck = no_open_days(db)
    codes = sorted(c for (c,) in db.connection().exec_driver_sql("SELECT DISTINCT code FROM statements"))
    for i in range(0, len(codes), codes_per_chunk):
        chunk = codes[i:i + codes_per_chunk]
        stmts, firsts, next_first = _disclosures(db, chunk)
        rows = _event_rows(db, stmts, price_arrays(db, chunk), firsts, next_first, stuck, tclose, topen)
        for j in range(0, len(rows), WRITE_CHUNK_SIZE):
            upsert(db, EarningsEvent, rows[j:j + WRITE_CHUNK_SIZE], commit=True)


def _disclosures(db: Session, codes: list[str]) -> tuple[list[tuple[str, date, str | None]],
                                                          dict[tuple[str, date], str],
                                                          dict[tuple[str, date], date | None]]:
    stmts = _statement_keys(db, codes)
    firsts = first_disclosures(stmts)
    times: dict[tuple[str, date], str | None] = {}
    for code, d, t, *_ in stmts:
        k = (code, d)
        times[k] = firsts[k] if k in firsts else min((x for x in (times.get(k), t) if x), default=None)
    stmts = [(code, d, t) for (code, d), t in times.items()]
    first_days: dict[str, list[date]] = {}
    for code, d in sorted(firsts):
        first_days.setdefault(code, []).append(d)
    next_first = {}
    for code, d, _ in stmts:
        days = first_days.get(code, [])
        k = bisect_right(days, d)
        next_first[(code, d)] = days[k] if k < len(days) else None
    return stmts, firsts, next_first


def _event_rows(db: Session, stmts: list[tuple[str, date, str | None]],
                px_by_code: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
                firsts: dict[tuple[str, date], str], next_first: dict[tuple[str, date], date | None],
                stuck: set[tuple[str, date]], tclose: dict, topen: dict) -> list[dict]:
    intraday, prev_close, hms = set(), {}, {}
    for code, ddate, dtime in stmts:
        arr = px_by_code.get(code)
        if arr is None or is_after_close(ddate, dtime):
            continue
        i = int(np.searchsorted(arr[0], ddate))
        if i < len(arr[0]) and arr[0][i] == ddate:
            intraday.add((code, ddate))
            hms[(code, ddate)] = dtime[:5]
            if i > 0:
                prev_close[(code, ddate)] = arr[3][i - 1]
    first_bars = first_trades(share_path("intraday") / "1m", {k: bar_target(hm) for k, hm in hms.items()})
    late, minute = set(), {}
    for key, bar in first_bars.items():
        code, ddate = key
        dates, _, adj_closes, raw_closes = px_by_code[code]
        i = int(np.searchsorted(dates, ddate))
        prev = adj_closes[i - 1] * raw_closes[i] / adj_closes[i] if i > 0 else None
        if hms[key] >= EP["closing_auction"]:
            late.add(key)
        elif hms[key] <= EP["market_open"]:
            intraday.discard(key)
        elif bar and not at_limit(prev, bar[1]):
            minute[key] = (bar[0], bar[1] * adj_closes[i] / raw_closes[i])
    intraday -= late | minute.keys()
    capped = limit_up_closes(db, intraday, prev_close)

    horizon = {"1d": 1, "5d": 5, "20d": 20, "60d": 60}
    rows = []
    for code, ddate, dtime in stmts:
        arr = px_by_code.get(code)
        if arr is None:
            continue
        dates, opens, closes, _ = arr
        key = (code, ddate)
        after = is_after_close(ddate, dtime) or key in late
        i0 = int(np.searchsorted(dates, ddate, side="right" if after else "left"))
        if key in minute:
            hm, base = minute[key]
            tbase = (topen.get(ddate) or tclose.get(ddate)) if hm < EP["afternoon_open"] else tclose.get(ddate)
            first = i0
        else:
            at_close = key in intraday and key not in stuck and key not in capped
            if not at_close:
                if key in intraday:
                    i0 += 1
                while i0 < len(dates) and (code, dates[i0]) in stuck:
                    i0 += 1
            if i0 >= len(dates):
                continue
            if at_close:
                base, tbase, first = closes[i0], tclose.get(dates[i0]), i0 + 1
            else:
                base, tbase, first = opens[i0], topen.get(dates[i0]) or tclose.get(dates[i0]), i0
        base_date = dates[i0]
        if not base or np.isnan(base) or not tbase:
            continue
        rec = {"code": code, "disclosed_date": ddate, "base_date": base_date, "base_price": base,
               "is_first": (code, ddate) in firsts, "disclosed_time": dtime or None}
        for label, n in horizon.items():
            j = first + n - 1
            if j < len(dates):
                r = closes[j] / base - 1
                tr = (tclose.get(dates[j], tbase) / tbase - 1)
                rec[f"return_{label}"] = round(r * 100, 2)
                rec[f"alpha_{label}"] = round((r - tr) * 100, 2)
            else:
                rec[f"return_{label}"] = None
                rec[f"alpha_{label}"] = None
        r = closes[-1] / base - 1
        tr = tclose.get(dates[-1], tbase) / tbase - 1
        rec["return_to_date"] = round(r * 100, 2)
        rec["alpha_to_date"] = round((r - tr) * 100, 2)
        nxt = next_first.get((code, ddate))
        j = int(np.searchsorted(dates, nxt)) - 1 if nxt else len(dates) - 1
        rec["next_disclosed_date"] = nxt
        rec["end_date"] = rec["return_to_next"] = rec["alpha_to_next"] = None
        if j >= i0:
            r = closes[j] / base - 1
            tr = tclose.get(dates[j], tbase) / tbase - 1
            rec["end_date"] = dates[j]
            rec["return_to_next"] = round(r * 100, 2)
            rec["alpha_to_next"] = round((r - tr) * 100, 2)
        rows.append(rec)
    return rows


def indicators_current(db: Session) -> bool:
    last_px = db.query(func.max(DailyPrice.date)).scalar()
    last_ind = db.query(func.max(Indicator.date)).scalar()
    return last_px is None or (last_ind is not None and last_ind >= last_px)


METRIC_KEYS = ("net_sales", "gross_profit", "operating_profit", "ordinary_profit", "profit", "eps")
FORECAST_KEYS = tuple(k for k in METRIC_KEYS if k != "gross_profit")
PL_KEYS = ("net_sales", "operating_profit", "ordinary_profit", "profit")

ORDER = {"1Q": 1, "2Q": 2, "3Q": 3, "4Q": 4, "FY": 4}
PERIODS_OF = {1: ("1Q",), 2: ("2Q",), 3: ("3Q",), 4: ("FY", "4Q")}

SIGNED = {"net_sales": False, "gross_profit": True, "operating_profit": True, "ordinary_profit": True,
          "profit": True, "eps": True}


def _scale_eps(values: dict, scale: float) -> dict:
    if scale != 1.0 and values.get("eps") is not None:
        values["eps"] = round(values["eps"] * scale, 4)
    return values


def metrics(s: Statement) -> dict[str, float | None]:
    restated = getattr(s, "restated", None)
    values = dict(restated) if restated else {k: getattr(s, k, None) for k in METRIC_KEYS}
    return _scale_eps(values, getattr(s, "eps_scale", 1.0))


def forecast_values(s: Statement, prefix: str) -> dict[str, float | None]:
    return _scale_eps({k: getattr(s, prefix + k, None) for k in METRIC_KEYS}, getattr(s, "fc_eps_scale", 1.0))


def forecast_bounds(s, keys: dict[str, str]) -> dict[str, list[float]]:
    out = bounds_of(s, keys)
    if "eps" in out:
        scale = getattr(s, "fc_eps_scale", 1.0)
        out["eps"] = [_scale_eps({"eps": v}, scale)["eps"] for v in out["eps"]]
    return out


def _with_bounds(row: dict, s, keys: dict[str, str], name: str = "bounds") -> dict:
    bounds = forecast_bounds(s, keys)
    return {**row, name: bounds} if bounds else row


def split_factors(db: Session, codes, since: date, upto: date) -> dict[str, list[tuple[date, float]]]:
    out: dict[str, list[tuple[date, float]]] = {}
    q = (select(DailyPrice.code, DailyPrice.date, DailyPrice.adj_factor)
         .where(DailyPrice.code.in_(codes), DailyPrice.date > since, DailyPrice.date <= upto,
                DailyPrice.adj_factor.isnot(None), DailyPrice.adj_factor != 1.0)
         .order_by(DailyPrice.code, DailyPrice.date))
    for code, d, f in db.execute(q):
        out.setdefault(code, []).append((d, f))
    return out


def _shares(profit: float | None, eps: float | None) -> float | None:
    return profit / eps if profit and eps and profit / eps > 0 else None


def _forecast_shares(s) -> float | None:
    for prefix in ("fy_", "f2_"):
        n = _shares(getattr(s, prefix + "profit", None), getattr(s, prefix + "eps", None))
        if n:
            return n
    r = parse_raw(s)
    return _shares(_f(r.get(NEXT_KEYS["profit"])), _f(r.get(NEXT_KEYS["eps"])))


def share_basis_days(stmts, splits: list[tuple[date, float]]) -> dict[str, date]:
    first: dict[tuple, tuple[date, float]] = {}
    out = {}
    for s in sorted(stmts, key=disclosure_order):
        out[s.disclosure_no] = s.disclosed_date
        shares = _shares(s.profit, s.eps)
        if not is_actual(s) or shares is None:
            continue
        day, before = first.setdefault((s.fiscal_year_end, s.type_of_period), (s.disclosed_date, shares))
        f = _split_between(splits, day, s.disclosed_date)
        if f != 1.0 and abs(log(shares / before)) < abs(log(shares * f / before)):
            out[s.disclosure_no] = day
    return out


def align_eps(stmts, splits: list[tuple[date, float]], upto: date) -> None:
    basis = share_basis_days(stmts, splits) if splits else {}
    for s in stmts:
        f = _split_between(splits, basis.get(s.disclosure_no, s.disclosed_date), upto)
        s.eps_scale = s.fc_eps_scale = f
        if f == 1.0:
            continue
        act, fc = _shares(s.profit, s.eps), _forecast_shares(s)
        if act and fc and abs(log(fc * f / act)) < abs(log(fc / act)):
            s.fc_eps_scale = 1.0


def shift_year(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:
        return d.replace(year=d.year + n, day=28)


def is_actual(s: Statement) -> bool:
    return "FinancialStatements" in (s.type_of_document or "")


QUARTER_FLASH_PERIODS = ("1Q", "3Q")


def is_quarter_flash_revision(s) -> bool:
    return (getattr(s, "type_of_document", None) == "EarnForecastRevision"
            and getattr(s, "type_of_period", None) in QUARTER_FLASH_PERIODS)


def statement_history(db: Session, code: str, upto: date, days: int,
                      with_raw_json: bool = False, as_of: datetime | None = None) -> list[Statement]:
    since = upto - timedelta(days=days)
    query = db.query(Statement) if with_raw_json else db.query(Statement).options(defer(Statement.raw_json))
    hist = [s for s in (query
                        .filter(Statement.code == code,
                                Statement.disclosed_date <= upto,
                                Statement.disclosed_date >= since)
                        .order_by(Statement.disclosed_date, Statement.disclosure_no).all())
            if visible(as_of, s.disclosed_date, s.disclosed_time)]
    align_eps(hist, split_factors(db, [code], since, upto).get(code, []), upto)
    return hist


def _disc_key(s: Statement) -> tuple:
    return (s.disclosed_date, s.disclosure_no or "")


def report_kind(s) -> tuple:
    return s.type_of_period, s.type_of_document


def forecast_move(cur: float | None, prev: float | None) -> dict | None:
    if cur is None or not prev:
        return None
    diff = (cur - prev) / abs(prev)
    if abs(diff) < EP["revision_noise_th"]:
        return None
    return {"direction": "up" if diff > 0 else "down", "pct": round(diff * 100, 1)}


def forecast_revision(hist: list[Statement], stmt: Statement,
                      withdrawn: Withdrawn = withdrawn_items) -> dict | None:
    cur = stmt.fy_operating_profit
    if cur is None or stmt.fiscal_year_end is None or is_quarter_flash_revision(stmt):
        return None
    key = _disc_key(stmt)
    prev = None
    stated: dict[tuple, float] = {}
    latest_quarter = 0
    for s in sorted(hist, key=_disc_key):
        if _disc_key(s) >= key:
            break
        if s.fiscal_year_end != stmt.fiscal_year_end or is_quarter_flash_revision(s):
            continue
        if s.disclosed_date == stmt.disclosed_date and getattr(s, "is_revision", False):
            continue
        if is_actual(s):
            quarter = ORDER.get(s.type_of_period or "", 0)
            if quarter < latest_quarter:
                continue
            latest_quarter = quarter
        if "operating_profit" in withdrawn(s):
            prev = None
        elif is_actual(s) and report_kind(s) in stated:
            if s.fy_operating_profit not in (None, stated[report_kind(s)]):
                prev = s.fy_operating_profit
        elif s.fy_operating_profit is not None:
            prev = s.fy_operating_profit
        elif is_actual(s):
            prev = None
        if is_actual(s) and s.fy_operating_profit is not None:
            stated[report_kind(s)] = s.fy_operating_profit
    if is_actual(stmt) and (stated.get(report_kind(stmt)) == cur
                            or ORDER.get(stmt.type_of_period or "", 0) < latest_quarter):
        return None
    return forecast_move(cur, prev)


def disclosure_state(hist: list[Statement], stmt: Statement) -> str:
    key = (stmt.disclosed_date, stmt.disclosure_no)
    cands = [s for s in hist
             if s.fiscal_year_end == stmt.fiscal_year_end
             and s.type_of_period == stmt.type_of_period
             and is_actual(s) and (s.disclosed_date, s.disclosure_no) < key]
    if not cands:
        return "first"
    prev = max(cands, key=lambda s: (s.disclosed_date, s.disclosure_no))
    same = all(getattr(prev, k) == getattr(stmt, k) for k in PL_KEYS)
    return "duplicate" if same else "restated"


CARRIED_KEYS = ("net_sales", "operating_profit", "ordinary_profit", "profit", "eps")
SAME_YEN = 1_000_000
SAME_EPS = 0.01


class CarriedStatement:
    def __init__(self, base: Statement, values: dict):
        self.__dict__.update(_base=base, _values=values)

    def __getattr__(self, name: str):
        values = self.__dict__["_values"]
        return values[name] if name in values else getattr(self.__dict__["_base"], name)


def disclosure_order(s) -> tuple:
    return (s.disclosed_date, s.disclosed_time or "", s.disclosure_no or "")


def report_order(s) -> tuple:
    return (s.period_end or date.min, s.fiscal_year_end or date.min, ORDER.get(s.type_of_period or "", 0),
            disclosure_order(s))


def _same_value(key: str, a: float, b: float) -> bool:
    return abs(a - b) < (SAME_EPS if key == "eps" else SAME_YEN)


def carried_values(rows) -> tuple[dict, float]:
    carried: dict = {}
    scale = 1.0
    for s in sorted(rows, key=disclosure_order):
        own = {k: getattr(s, k, None) for k in CARRIED_KEYS}
        own_scale = getattr(s, "eps_scale", 1.0)
        same = all(
            carried.get(k) is None
            or _same_value(k, v * (own_scale if k == "eps" else 1.0), carried[k] * (scale if k == "eps" else 1.0))
            for k, v in own.items() if v is not None
        )
        if own["eps"] is not None or not same:
            scale = own_scale
        carried = {k: v if v is not None else carried.get(k) if same else None for k, v in own.items()}
    return carried, scale


def carried_fill(best, same_period) -> dict:
    carried, scale = carried_values(same_period)
    filled = {k: v for k, v in carried.items() if v is not None and getattr(best, k, None) is None}
    if "eps" in filled:
        filled["eps_scale"] = scale
    return filled


def current_statement(hist: list[Statement], stmt: Statement):
    from .forecasts import correction_overrides

    upto = disclosure_order(stmt)
    others = [s for s in hist if s.disclosure_no != stmt.disclosure_no]
    same_period = [s for s in others if disclosure_order(s) <= upto
                   and s.fiscal_year_end == stmt.fiscal_year_end and report_kind(s) == report_kind(stmt)]
    if not same_period:
        return stmt
    values = {**carried_fill(stmt, [*same_period, stmt]), **correction_overrides([*others, stmt], stmt)}
    return CarriedStatement(stmt, values) if values else stmt


def find_statement(hist: list[Statement], fy_end: date | None, period: str | None,
                   tol_days: int) -> Statement | None:
    if fy_end is None or not period:
        return None
    periods = PERIODS_OF.get(ORDER.get(period, 0), (period,))
    cands = [s for s in hist
             if s.fiscal_year_end is not None and s.type_of_period in periods
             and abs((s.fiscal_year_end - fy_end).days) <= tol_days
             and any(getattr(s, k) is not None for k in METRIC_KEYS)]
    if not cands:
        return None
    cands = [s for s in cands if not s.is_revision] or cands
    nearest = min(abs((s.fiscal_year_end - fy_end).days) for s in cands)
    best = max((s for s in cands if abs((s.fiscal_year_end - fy_end).days) == nearest), key=disclosure_order)
    same_period = [s for s in cands
                   if s.fiscal_year_end == best.fiscal_year_end and s.type_of_period == best.type_of_period
                   and s.type_of_document == best.type_of_document]
    filled = carried_fill(best, same_period)
    first = min((s for s in cands if s.fiscal_year_end == best.fiscal_year_end and s.type_of_period == best.type_of_period),
                key=disclosure_order)
    if first is not best:
        filled.update(disclosed_date=first.disclosed_date, disclosed_time=first.disclosed_time)
    return CarriedStatement(best, filled) if filled else best


def growth_cell(cur: float | None, prev: float | None, signed: bool = True) -> dict:
    if cur is None or prev is None:
        return {"pct": None, "state": "na"}
    if prev > 0:
        pct = round((cur / prev - 1) * 100, 1)
        if signed and cur <= 0:
            return {"pct": pct, "state": "turn_loss"}
        return {"pct": pct, "state": "up" if pct >= 0 else "down"}
    if not signed:
        return {"pct": None, "state": "na"}
    return {"pct": None, "state": "turn_profit" if cur > 0 else "loss"}


def growth_map(cur: dict | None, prev: dict | None) -> dict | None:
    if not cur or not prev:
        return None
    return {k: growth_cell(cur.get(k), prev.get(k), SIGNED[k]) for k in METRIC_KEYS}


def prev_quarter(fy_end: date | None, period: str | None) -> tuple[date, str] | None:
    n = ORDER.get(period or "")
    if not n or fy_end is None:
        return None
    if n == 1:
        return (shift_year(fy_end, -1), "FY")
    return (fy_end, PERIODS_OF[n - 1][0])


SHORT_YEAR_QUARTERS = ("2Q", "1Q")


def _quarter_apart(prev: Statement | None, s: Statement) -> bool:
    return (prev is not None and prev.period_end is not None and s.period_end is not None
            and SHORT_YEAR_GAP_DAYS[0] <= (s.period_end - prev.period_end).days <= SHORT_YEAR_GAP_DAYS[1])


def _adjoining_statement(hist: list[Statement], s: Statement, period: str) -> Statement | None:
    if s.period_start is None:
        return None
    first = ORDER.get(s.type_of_period or "") == 1
    ends = {q.fiscal_year_end for q in hist
            if q.fiscal_year_end is not None and q.type_of_period == period and is_actual(q)
            and _quarter_apart(q, s)
            and (q.period_end == s.period_start - timedelta(days=1) if first else q.period_start == s.period_start)}
    return next((q for q in (find_statement(hist, end, period, 0) for end in sorted(ends)) if q is not None), None)


def previous_statement(hist: list[Statement], s: Statement, tol_days: int) -> Statement | None:
    pq = prev_quarter(s.fiscal_year_end, s.type_of_period)
    if pq is None:
        return None
    prev = find_statement(hist, pq[0], pq[1], tol_days) or _adjoining_statement(hist, s, pq[1])
    if prev is not None or ORDER.get(s.type_of_period or "") != 4:
        return prev
    prev = next((q for q in (find_statement(hist, s.fiscal_year_end, p, tol_days) for p in SHORT_YEAR_QUARTERS)
                 if q is not None), None)
    return prev if _quarter_apart(prev, s) else None


def single_from(hist: list[Statement], stmt: Statement | None, tol_days: int) -> dict | None:
    if stmt is None:
        return None
    if ORDER.get(stmt.type_of_period or "") == 1:
        return metrics(stmt)
    prev = previous_statement(hist, stmt, tol_days)
    if prev is None or prev.period_start != stmt.period_start:
        return None
    if standard_switched(prev, stmt):
        return dict.fromkeys(METRIC_KEYS)
    cm, pm = metrics(stmt), metrics(prev)
    return {k: (cm[k] - pm[k]) if cm[k] is not None and pm[k] is not None else None
            for k in METRIC_KEYS}


def single_metrics(hist: list[Statement], fy_end: date | None, period: str | None,
                   tol_days: int) -> dict | None:
    return single_from(hist, find_statement(hist, fy_end, period, tol_days), tol_days)


SAME_SPAN_TOL_DAYS = 15


def cumulative_span(s: Statement) -> tuple[date, date] | None:
    return (s.period_start, s.period_end) if s.period_start and s.period_end else None


def single_span(hist: list[Statement], s: Statement, tol_days: int) -> tuple[date, date] | None:
    if ORDER.get(s.type_of_period or "") == 1:
        return cumulative_span(s)
    prev = previous_statement(hist, s, tol_days)
    return (prev.period_end, s.period_end) if prev is not None and prev.period_end and s.period_end else None


def spans_differ(cur: tuple[date, date] | None, prev: tuple[date, date] | None) -> bool:
    return (cur is not None and prev is not None
            and any(abs((shift_year(c, -1) - p).days) > SAME_SPAN_TOL_DAYS for c, p in zip(cur, prev)))


def same_period_last_year(s: Statement, ly: Statement | None) -> Statement | None:
    return None if ly is None or spans_differ(cumulative_span(s), cumulative_span(ly)) else ly


def last_year_statement(hist: list[Statement], s: Statement, tol_days: int) -> Statement | None:
    by_year_end = find_statement(hist, shift_year(s.fiscal_year_end, -1), s.type_of_period, tol_days)
    span = cumulative_span(s)
    if span is None or same_period_last_year(s, by_year_end) is not None:
        return by_year_end
    ends = {q.fiscal_year_end for q in hist
            if q.fiscal_year_end is not None and is_actual(q)
            and ORDER.get(q.type_of_period or "") == ORDER.get(s.type_of_period or "")
            and cumulative_span(q) is not None and not spans_differ(span, cumulative_span(q))}
    by_span = [same_period_last_year(s, find_statement(hist, end, s.type_of_period, 0)) for end in sorted(ends)]
    return next((q for q in by_span if q is not None), by_year_end)


def single_last_year(hist: list[Statement], s: Statement, ly: Statement | None, tol_days: int) -> dict | None:
    if ly is None or spans_differ(single_span(hist, s, tol_days), single_span(hist, ly, tol_days)):
        return None
    return single_from(hist, ly, tol_days)


def irregular_years(years: list[tuple[date, date]]) -> list[tuple[date, date]]:
    spans = sorted({end: start for start, end in years}.items())
    days = [(end - start).days for end, start in spans]

    def neighbours(i: int) -> list[int]:
        return [j for j in (i - 1, i + 1) if 0 <= j < len(days)]

    def alone(i: int) -> bool:
        near = neighbours(i)
        return bool(near) and all(abs(days[i] - days[j]) > SAME_SPAN_TOL_DAYS for j in near)

    return [(start, end) for i, (end, start) in enumerate(spans)
            if alone(i) and (len(neighbours(i)) == 2 or not alone(neighbours(i)[0]))]


def company_irregular_years(db: Session, code: str, as_of: datetime | None = None) -> list[tuple[date, date]]:
    q = (db.query(Statement.fiscal_year_start, Statement.fiscal_year_end,
                  Statement.disclosed_date, Statement.disclosed_time)
         .filter(Statement.code == code, Statement.type_of_document.contains("FinancialStatements"),
                 Statement.fiscal_year_start.isnot(None), Statement.fiscal_year_end.isnot(None)))
    if as_of is not None:
        q = q.filter(Statement.disclosed_date <= as_of.date())
    rows = q.order_by(Statement.disclosed_date, Statement.disclosure_no).all()
    return irregular_years([(start, end) for start, end, day, clock in rows if visible(as_of, day, clock)])


STANDARD_OF_DOCUMENT = (("_IFRS", "IFRS"), ("_US", "USGAAP"), ("_JP", "JPGAAP"), ("_REIT", "JPGAAP"))
FOREIGN_DOCUMENT = "_Foreign"
FOREIGN_UNKNOWN = "FOREIGN"


def accounting_standard(s: Statement) -> str | None:
    filed = getattr(s, "xbrl_standard", None)
    if filed:
        return filed
    doc = s.type_of_document or ""
    if doc.endswith(FOREIGN_DOCUMENT):
        return FOREIGN_UNKNOWN
    return next((std for suffix, std in STANDARD_OF_DOCUMENT if doc.endswith(suffix)), None)


def standard_switched(prev: Statement, s: Statement) -> bool:
    before, after = accounting_standard(prev), accounting_standard(s)
    return None not in (before, after) and before != after


def is_consolidated(s: Statement) -> bool:
    return "NonConsolidated" not in (s.type_of_document or "")


def attach_standards(db: Session, stmts, as_of: datetime | None = None) -> None:
    targets = [s for s in stmts if s.period_end and "FinancialStatements" in (s.type_of_document or "")]
    if not targets:
        return
    codes = sorted({s.code for s in targets})
    foreign = sorted({s.code for s in targets if s.type_of_document.endswith(FOREIGN_DOCUMENT)})
    ends = sorted({s.period_end.isoformat() for s in targets})
    nos = sorted({s.disclosure_no for s in targets if s.disclosure_no})
    marks = lambda n: ", ".join("?" * n) or "NULL"
    rows = db.connection().exec_driver_sql(
        "SELECT code, disclosure_no, fiscal_year_end, accounting_standard, submitted_at FROM xbrl_filings"
        f" WHERE code IN ({marks(len(codes))}) AND parse_status = 'parsed'"
        " AND accounting_standard IS NOT NULL AND fiscal_year_end IS NOT NULL"
        f" AND (code IN ({marks(len(foreign))}) OR fiscal_year_end IN ({marks(len(ends))})"
        f" OR disclosure_no IN ({marks(len(nos))}))"
        " ORDER BY submitted_at DESC", (*codes, *foreign, *ends, *nos))
    filings = defaultdict(list)
    by_doc = defaultdict(list)
    by_end = defaultdict(list)
    day_of: dict[str, date] = {}
    for code, no, fye, standard, submitted_at in rows:
        if not visible(as_of, submitted_at):
            continue
        f = (no, day_of.get(fye) or day_of.setdefault(fye, date.fromisoformat(fye)), standard)
        filings[code].append(f)
        by_doc[(code, f[0])].append(f)
        by_end[(code, f[1])].append(f)
    for s in targets:
        if s.type_of_document.endswith(FOREIGN_DOCUMENT):
            own = filings[s.code]
        else:
            own = by_doc.get((s.code, s.disclosure_no)) or by_end.get((s.code, s.period_end))
        if own:
            s.xbrl_standard = min(own, key=lambda f: (f[0] != s.disclosure_no, abs((f[1] - s.period_end).days)))[2]


RESTATED_ITEMS = {"net_sales": "net_sales", "gross_profit": "gross_profit", "operating_income": "operating_profit",
                  "ordinary_income": "ordinary_profit", "net_income": "profit", "eps_basic": "eps"}
RESTATING_DOC_TYPES = ("annual", "semiannual", "quarterly")
RESTATING_SOURCES = ("edinet", "tdnet", "tdnet_pdf")
NAMED_STANDARDS = frozenset({"JPGAAP", "IFRS", "USGAAP"})


def _restated_from(db: Session, f: XbrlFiling, s: Statement, book: MappingBook) -> dict[str, float | None] | None:
    consolidated = "NonConsolidated" not in (s.type_of_document or "")
    found = {RESTATED_ITEMS[code]: float(value) for code, basis, value in
             actuals_of_period(db, f, s.period_start or s.fiscal_year_start, s.period_end, book)
             if code in RESTATED_ITEMS and basis == consolidated}
    if not any(found.get(k) is not None for k in PL_KEYS):
        return None
    return {k: found.get(k) for k in METRIC_KEYS}


def _split_between(splits: list[tuple[date, float]], after: date, upto: date) -> float:
    f = 1.0
    for d, a in splits:
        if after < d <= upto:
            f *= a
    return f


def attach_restated(db: Session, stmts, upto: date, as_of: datetime | None = None) -> None:
    targets = [s for s in stmts if s.period_end and s.disclosed_date and is_actual(s)
               and accounting_standard(s) in NAMED_STANDARDS]
    if not targets:
        return
    since = min(s.disclosed_date for s in targets)
    filings = defaultdict(list)
    for f in db.execute(
            select(XbrlFiling.id, XbrlFiling.code, XbrlFiling.source, XbrlFiling.submitted_at,
                   XbrlFiling.fiscal_year_end, XbrlFiling.accounting_standard)
            .where(XbrlFiling.code.in_({s.code for s in targets}), XbrlFiling.parse_status == "parsed",
                   XbrlFiling.doc_type.in_(RESTATING_DOC_TYPES), XbrlFiling.source.in_(RESTATING_SOURCES),
                   XbrlFiling.accounting_standard.isnot(None), XbrlFiling.fiscal_year_end.isnot(None),
                   XbrlFiling.submitted_at >= datetime.combine(since - timedelta(days=1), datetime.min.time()),
                   XbrlFiling.submitted_at < datetime.combine(upto + timedelta(days=2), datetime.min.time()))
            .order_by(XbrlFiling.submitted_at.desc(), XbrlFiling.id.desc())):
        filings[f.code].append(f)
    later = {}
    for s in targets:
        standard = accounting_standard(s)
        next_end = shift_year(s.period_end, 1)
        later[s.disclosure_no] = [f for f in filings[s.code] if f.accounting_standard != standard
                                  and s.disclosed_date <= f.submitted_at.date() <= upto
                                  and visible(as_of, f.submitted_at)
                                  and abs((f.fiscal_year_end - next_end).days) <= SAME_SPAN_TOL_DAYS]
    if not any(later.values()):
        return
    splits = split_factors(db, sorted({s.code for s in targets}), since, upto)
    basis = {}
    for code, factors in splits.items():
        basis.update(share_basis_days([s for s in targets if s.code == code], factors))
    book = mapping_book(db)
    for s in targets:
        for f in sorted(later[s.disclosure_no], key=lambda f: (f.submitted_at, -RESTATING_SOURCES.index(f.source)),
                        reverse=True):
            values = _restated_from(db, db.get(XbrlFiling, f.id), s, book)
            if values is None:
                continue
            if values["eps"] is not None:
                values["eps"] /= _split_between(splits.get(s.code, []), basis.get(s.disclosure_no, s.disclosed_date),
                                                f.submitted_at.date())
            s.restated = values
            s.xbrl_standard = f.accounting_standard
            break


_LIST_HISTORY_COLUMNS = tuple(
    c for c in Statement.__table__.columns if c.key not in ("raw_json", "source", "withdrawn_forecasts", "forecast_ranges"))


def _attach_history(db: Session, hist_by_code: dict[str, list], splits: dict[str, list[tuple[date, float]]],
                    day: date) -> None:
    stmts = [s for hist in hist_by_code.values() for s in hist]
    attach_gross_profit(db, stmts)
    attach_standards(db, stmts)
    attach_restated(db, stmts, day)
    for code, hist in hist_by_code.items():
        align_eps(hist, splits.get(code, []), day)


def history_rows(db: Session, columns, *where) -> dict[str, list]:
    hist_by_code: dict[str, list] = defaultdict(list)
    for row in db.execute(select(*columns).where(*where)
                          .order_by(Statement.code, Statement.disclosed_date, Statement.disclosure_no)):
        hist_by_code[row.code].append(SimpleNamespace(**row._asdict()))
    return hist_by_code


def prefetch_list_history(db: Session, codes, day: date) -> dict[str, list]:
    since = day - timedelta(days=EP["list_history_days"])
    hist_by_code = history_rows(db, _LIST_HISTORY_COLUMNS, Statement.code.in_(codes),
                                 Statement.disclosed_date <= day, Statement.disclosed_date >= since)
    _attach_history(db, hist_by_code, split_factors(db, codes, since, day), day)
    return hist_by_code


def prefetch_full_history(db: Session, codes, day: date, splits: dict[str, list[tuple[date, float]]]) -> dict[str, list]:
    hist_by_code = history_rows(db, Statement.__table__.columns, Statement.code.in_(codes),
                                 Statement.disclosed_date <= day)
    _attach_history(db, hist_by_code, splits, day)
    return hist_by_code


def restating_doc_ids(db: Session, source: str) -> set[str]:
    rows = db.execute(
        select(XbrlFiling.code, XbrlFiling.source, XbrlFiling.doc_id, XbrlFiling.fiscal_year_end,
               XbrlFiling.accounting_standard)
        .where(XbrlFiling.parse_status == "parsed", XbrlFiling.doc_type.in_(RESTATING_DOC_TYPES),
               XbrlFiling.source.in_(RESTATING_SOURCES), XbrlFiling.accounting_standard.isnot(None),
               XbrlFiling.fiscal_year_end.isnot(None))
    ).all()
    periods = defaultdict(set)
    for code, _source, _doc, end, standard in rows:
        periods[code].add((end, standard))
    return {doc for code, src, doc, end, standard in rows if src == source
            and any(other != standard and abs((end - shift_year(earlier, 1)).days) <= SAME_SPAN_TOL_DAYS
                    for earlier, other in periods[code])}


def qoq_map(hist: list[Statement], stmt: Statement, tol_days: int) -> dict | None:
    cur = single_from(hist, stmt, tol_days)
    if cur is None or prev_quarter(stmt.fiscal_year_end, stmt.type_of_period) is None:
        return None
    return growth_map(cur, single_from(hist, previous_statement(hist, stmt, tol_days), tol_days))


def period_label(fy_end: date | None, period: str | None = None, quarterly: bool = False) -> str:
    if fy_end is None:
        return "–"
    base = f"FY{fy_end.year % 100:02d}.{fy_end.month}"
    if not period:
        return base
    if ORDER.get(period) == 4:
        return f"{base}_4Q" if quarterly else base
    return f"{base}_{period}"


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def calendar_span(fy_end: date | None, period: str | None) -> tuple[date, date] | None:
    n = ORDER.get(period or "")
    if not n or fy_end is None:
        return None
    start_month = fy_end.month % 12 + 1
    start_year = fy_end.year - 1 if start_month > fy_end.month else fy_end.year
    raw = start_month + (n - 1) * 3
    q_year = start_year + (raw - 1) // 12
    q_month = (raw - 1) % 12 + 1
    end_raw = q_month + 2
    end_year = q_year + (end_raw - 1) // 12
    end_month = (end_raw - 1) % 12 + 1
    return date(q_year, q_month, 1), _month_end(end_year, end_month)


def calendar_label(fy_end: date | None, period: str | None = None,
                   quarterly: bool = False) -> str:
    if fy_end is None:
        return "–"
    n = ORDER.get(period or "")
    if not quarterly:
        return f"{fy_end.year % 100:02d}.{fy_end.month}"
    if not n:
        return f"{fy_end.year % 100:02d}.{fy_end.month:02d}"
    span = calendar_span(fy_end, period)
    if span is None:
        return period_label(fy_end, period, quarterly)
    _, b = span
    return f"{b.year % 100:02d}.{b.month:02d}"


def _row(fy_end: date | None, period: str | None, kind: str,
         values: dict, growth: dict | None, quarterly: bool = False,
         disclosed: date | None = None, of: Statement | None = None, odd: frozenset[date] = frozenset()) -> dict:
    end = of.period_end if quarterly and of is not None else None
    return {"label": period_label(fy_end, period, quarterly),
            "range": f"{end.year % 100:02d}.{end.month:02d}" if end else calendar_label(fy_end, period, quarterly),
            "kind": kind,
            "fiscal_year_end": fy_end.isoformat() if fy_end else None,
            "period": period,
            "disclosed_date": disclosed.isoformat() if disclosed else None,
            "accounting_standard": accounting_standard(of) if of is not None else None,
            "irregular": of is not None and of.fiscal_year_end in odd,
            **({"consolidated": is_consolidated(of) if of is not None else None} if quarterly else {}),
            "values": values, "growth": growth}


def next_year_end(raw: dict, fiscal_year_end: date | None) -> date | None:
    try:
        return date.fromisoformat(raw.get("NxtFYEn") or "")
    except ValueError:
        return shift_year(fiscal_year_end, 1) if fiscal_year_end else None


def next_year_forecast(stmt: Statement) -> tuple[date | None, dict, dict]:
    raw = parse_raw(stmt)
    fy_end = next_year_end(raw, stmt.fiscal_year_end)
    scale = getattr(stmt, "fc_eps_scale", 1.0)
    half = _scale_eps({k: _f(raw.get(v)) for k, v in half_keys(NEXT_KEYS).items()}, scale)
    full = _scale_eps({k: _f(raw.get(v)) for k, v in NEXT_KEYS.items()}, scale)
    return fy_end, half, full


def cumulative_rows(hist: list[Statement], stmt: Statement, years: int, tol_days: int,
                    odd: frozenset[date] = frozenset()) -> list[dict]:
    fy_end, period = stmt.fiscal_year_end, stmt.type_of_period
    if fy_end is None:
        return []
    rows = []
    for back in range(years - 1, 0, -1):
        s = find_statement(hist, shift_year(fy_end, -back), period, tol_days)
        if s is None:
            continue
        ly = same_period_last_year(s, last_year_statement(hist, s, tol_days))
        rows.append(_row(s.fiscal_year_end, period, "actual", metrics(s),
                         growth_map(metrics(s), metrics(ly) if ly else None),
                         disclosed=s.disclosed_date, of=s, odd=odd))
    prev_fy_end = shift_year(fy_end, -1)
    ly = same_period_last_year(stmt, last_year_statement(hist, stmt, tol_days))
    rows.append(_row(fy_end, period, "actual_current", metrics(stmt),
                     growth_map(metrics(stmt), metrics(ly) if ly else None),
                     disclosed=stmt.disclosed_date, of=stmt, odd=odd))

    if period in ("FY", "4Q"):
        nx_end, f2, fyf = next_year_forecast(stmt)
        if any(v is not None for v in f2.values()):
            h1 = find_statement(hist, fy_end, "2Q", tol_days)
            rows.append(_with_bounds(_row(nx_end, None, "forecast_h", f2,
                                          growth_map(f2, metrics(h1) if h1 else None),
                                          disclosed=stmt.disclosed_date), stmt, half_keys(NEXT_KEYS)))
        if any(v is not None for v in fyf.values()):
            rows.append(_with_bounds(_row(nx_end, None, "forecast_fy", fyf, growth_map(fyf, metrics(stmt)),
                                          disclosed=stmt.disclosed_date), stmt, NEXT_KEYS))
        return rows

    prev_fy = find_statement(hist, prev_fy_end, "FY", tol_days)
    f2 = forecast_values(stmt, "f2_")
    if any(v is not None for v in f2.values()):
        ly2 = find_statement(hist, prev_fy_end, "2Q", tol_days)
        rows.append(_with_bounds(_row(fy_end, None, "forecast_h", f2,
                                      growth_map(f2, metrics(ly2) if ly2 else None),
                                      disclosed=stmt.disclosed_date), stmt, half_keys(CURRENT_KEYS)))
    fyf = forecast_values(stmt, "fy_")
    if any(v is not None for v in fyf.values()):
        rows.append(_with_bounds(_row(fy_end, None, "forecast_fy", fyf,
                                      growth_map(fyf, metrics(prev_fy) if prev_fy else None),
                                      disclosed=stmt.disclosed_date), stmt, CURRENT_KEYS))
    if prev_fy is not None:
        rows.append(_row(prev_fy.fiscal_year_end, None, "actual_fy_prev", metrics(prev_fy), None,
                         disclosed=prev_fy.disclosed_date, of=prev_fy, odd=odd))
    return rows


MID_PERIODS = ("1Q", "2Q", "3Q")


def progress_map(cum: dict | None, base: dict | None) -> dict | None:
    if cum is None or base is None:
        return None
    out = {}
    for k in FORECAST_KEYS:
        c, b = cum.get(k), base.get(k)
        out[k] = round(c / b * 100, 1) if c is not None and b and b > 0 else None
    return out


def progress_rows(hist: list[Statement], stmt: Statement, years: int, tol_days: int) -> list[dict]:
    fy_end, period = stmt.fiscal_year_end, stmt.type_of_period
    if fy_end is None or period not in MID_PERIODS:
        return []
    rows = []
    for back in range(years - 1, 0, -1):
        s = find_statement(hist, shift_year(fy_end, -back), period, tol_days)
        if s is None:
            continue
        fy = find_statement(hist, s.fiscal_year_end, "FY", tol_days)
        base = metrics(fy) if fy else None
        row = _row(s.fiscal_year_end, period, "actual", metrics(s), None,
                   disclosed=s.disclosed_date)
        rows.append({**row, "base": base, "progress": progress_map(metrics(s), base)})
    fyf = forecast_values(stmt, "fy_")
    row = _row(fy_end, period, "actual_current", metrics(stmt), None,
               disclosed=stmt.disclosed_date)
    rows.append(_with_bounds({**row, "base": fyf, "progress": progress_map(metrics(stmt), fyf)},
                             stmt, CURRENT_KEYS, "base_bounds"))
    return rows


def half_plan_rows(hist: list[Statement], stmt: Statement, withdrawn: Withdrawn = withdrawn_items) -> list[dict]:
    if stmt.type_of_period != "2Q" or stmt.fiscal_year_end is None:
        return []
    plans: list[tuple[Statement, dict, dict] | None] = []
    for s in sorted(hist, key=_disc_key):
        if s.disclosed_date >= stmt.disclosed_date:
            break
        if is_actual(s) and s.type_of_period in PERIODS_OF[4]:
            fy_end, values, _ = next_year_forecast(s)
            keys = half_keys(NEXT_KEYS)
        else:
            fy_end, values, keys = s.fiscal_year_end, forecast_values(s, "f2_"), half_keys(CURRENT_KEYS)
        if fy_end != stmt.fiscal_year_end:
            continue
        values = {k: values.get(k) for k in FORECAST_KEYS}
        if any(v is not None for v in values.values()):
            plans.append((s, values, keys))
        elif withdrawn(s):
            plans.append(None)
    stated = [p for p in plans if p is not None]
    if not stated:
        return []
    shown = [("initial", stated[0])]
    if plans[-1] is not None and any(plans[-1][1][k] != stated[0][1][k] for k in PL_KEYS):
        shown.append(("latest", plans[-1]))
    actual = metrics(stmt)
    return [_with_bounds({"kind": kind, "disclosed_date": s.disclosed_date.isoformat(),
                          "values": values,
                          "achieved": progress_map(actual, values)}, s, keys)
            for kind, (s, values, keys) in shown]


def _months_before(later: date, earlier: date) -> int:
    return (later.year - earlier.year) * 12 + later.month - earlier.month


def _quarter_end(s: Statement) -> date | None:
    if s.period_end:
        return s.period_end
    span = calendar_span(s.fiscal_year_end, s.type_of_period)
    return span[1] if span else None


def quarters_up_to(hist: list[Statement], stmt: Statement, n: int, tol_days: int) -> list[tuple[str, Statement]]:
    last = _quarter_end(stmt)
    if not stmt.fiscal_year_end or last is None:
        return []
    keys = {(q.fiscal_year_end, ORDER[q.type_of_period]) for q in hist
            if is_actual(q) and ORDER.get(q.type_of_period or "") and q.fiscal_year_end and _quarter_end(q)
            and 0 < _months_before(last, _quarter_end(q)) < 3 * n}
    out = [(stmt.type_of_period, stmt)]
    for fy_end, order in keys:
        period = PERIODS_OF[order][0]
        s = find_statement(hist, fy_end, period, tol_days)
        if s is not None and _quarter_end(s) and _quarter_end(s) < last and all(s is not o for _, o in out):
            out.append((period, s))
    return sorted(out, key=lambda ps: _quarter_end(ps[1]), reverse=True)


def quarterly_rows(hist: list[Statement], stmt: Statement, n: int, tol_days: int,
                   odd: frozenset[date] = frozenset()) -> list[dict]:
    rows = []
    for period, s in quarters_up_to(hist, stmt, n, tol_days):
        cur = single_from(hist, s, tol_days)
        if cur is not None:
            ly = single_last_year(hist, s, last_year_statement(hist, s, tol_days), tol_days)
            rows.append(_row(s.fiscal_year_end, period, "single", cur, growth_map(cur, ly),
                             quarterly=True, disclosed=s.disclosed_date, of=s, odd=odd))
    rows.reverse()
    return rows


def half_forecast_status(stmt: Statement, cum: list[dict]) -> str | None:
    period = stmt.type_of_period
    if period not in ("1Q", "FY", "4Q"):
        return None
    if any(r["kind"] == "forecast_h" for r in cum):
        return "given"
    raw = parse_raw(stmt)
    keys = half_keys(NEXT_KEYS if period in ("FY", "4Q") else CURRENT_KEYS).values()
    if not any(k in raw for k in keys):
        return "unknown"
    return "fy_only" if any(r["kind"] == "forecast_fy" for r in cum) else "none"


def earnings_detail(db: Session, stmt: Statement, as_of: datetime | None = None, full: bool = False,
                    upto: date | None = None) -> dict:
    tol = EP["fy_match_tol_days"]
    upto = upto or stmt.disclosed_date
    years = EP["all_history_years"] if full else EP["cum_history_years"]
    quarters = 4 * years if full else EP["single_history_quarters"]
    hist = statement_history(db, stmt.code, upto, 366 * (years + 1), as_of=as_of)
    attach_gross_profit(db, hist if stmt in hist else [*hist, stmt], as_of=as_of)
    attach_standards(db, hist if stmt in hist else [*hist, stmt], as_of=as_of)
    attach_restated(db, hist if stmt in hist else [*hist, stmt], upto, as_of=as_of)
    stmt = current_statement(hist, stmt)
    odd = frozenset(end for _, end in company_irregular_years(db, stmt.code, as_of=as_of))
    cum = cumulative_rows(hist, stmt, years, tol, odd)
    qtr = quarterly_rows(hist, stmt, quarters, tol, odd)
    past = sum(r["kind"] == "actual" for r in cum)
    recent = cum[max(0, past - EP["cum_history_years"] + 1):] + qtr[-EP["single_history_quarters"]:]
    return {
        "progress": progress_rows(hist, stmt, years, tol),
        "label": period_label(stmt.fiscal_year_end, stmt.type_of_period),
        "cumulative": cum,
        "half_plan": half_plan_rows(hist, stmt),
        "quarterly": qtr,
        "notes": {
            "no_ordinary": all(r["values"].get("ordinary_profit") is None for r in recent),
            "single_unavailable": not qtr,
            "half_forecast": half_forecast_status(stmt, cum),
        },
    }


def quarter_summary(db: Session, stmt: Statement, hist: list[Statement] | None = None) -> dict:
    tol = EP["fy_match_tol_days"]
    if hist is None:
        hist = statement_history(db, stmt.code, stmt.disclosed_date, EP["list_history_days"])
        attach_gross_profit(db, hist if stmt in hist else [*hist, stmt])
        attach_standards(db, hist if stmt in hist else [*hist, stmt])
        attach_restated(db, hist if stmt in hist else [*hist, stmt], stmt.disclosed_date)
    stmt = current_statement(hist, stmt)

    cum = metrics(stmt)
    single = single_from(hist, stmt, tol)

    yoy = yoy_single = None
    fyf = forecast_values(stmt, "fy_")
    progress = None
    if stmt.type_of_period in MID_PERIODS:
        progress = {"cur": progress_map(cum, fyf), "prev": None}
    if stmt.fiscal_year_end:
        found = last_year_statement(hist, stmt, tol)
        yoy_single = growth_map(single, single_last_year(hist, stmt, found, tol))
        ly = same_period_last_year(stmt, found)
        if ly is not None:
            yoy = growth_map(cum, metrics(ly))
            if progress is not None and abs((shift_year(stmt.fiscal_year_end, -1) - ly.fiscal_year_end).days) <= tol:
                ly_fy = find_statement(hist, ly.fiscal_year_end, "FY", tol)
                progress["prev"] = progress_map(metrics(ly), metrics(ly_fy) if ly_fy else None)

    rev = forecast_revision(hist, stmt)
    return {
        "forecast_revision": rev,
        "revision_pct": None if rev is None else rev["pct"],
        "cumulative": cum,
        "single": single,
        "yoy": yoy,
        "yoy_single": yoy_single,
        "qoq": qoq_map(hist, stmt, tol),
        "forecast_h": forecast_values(stmt, "f2_"),
        "forecast_fy": fyf,
        "progress": progress,
        "revised_up": bool(rev and rev["direction"] == "up"),
        "is_revision_doc": bool(stmt.is_revision),
    }
