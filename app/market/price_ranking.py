from __future__ import annotations

import calendar
import json
from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy.orm import Session

from ..models import LimitMoveReason
from .market_index import MARKET_OF

PriceRankingKind = Literal[
    "up_1d", "up_wtd", "up_1w", "up_mtd", "up_1m", "up_ytd", "up_1y",
    "down_1d", "down_wtd", "down_1w", "down_mtd", "down_1m", "down_ytd", "down_1y",
    "stop_high", "stop_low",
    "high_52w", "low_52w", "high_ytd", "low_ytd",
]

PRICE_RANKING_KINDS: tuple[PriceRankingKind, ...] = (
    "up_1d", "up_wtd", "up_1w", "up_mtd", "up_1m", "up_ytd", "up_1y",
    "down_1d", "down_wtd", "down_1w", "down_mtd", "down_1m", "down_ytd", "down_1y",
    "stop_high", "stop_low",
    "high_52w", "low_52w", "high_ytd", "low_ytd",
)

RETURN_SPANS = ("1d", "wtd", "1w", "mtd", "1m", "ytd", "1y")
DATES_LIMIT = 250
BASE_LOOKBACK_DAYS = 30
SPAN_52W_DAYS = 364
DISCLOSURE_LOOKBACK_DAYS = 5


def _shift_months(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) + months
    y, m = divmod(total, 12)
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def return_cutoff(as_of: date, span: str) -> date:
    if span == "1d":
        return as_of - timedelta(days=1)
    if span == "wtd":
        return as_of - timedelta(days=as_of.weekday() + 1)
    if span == "1w":
        return as_of - timedelta(days=7)
    if span == "mtd":
        return date(as_of.year, as_of.month, 1) - timedelta(days=1)
    if span == "1m":
        return _shift_months(as_of, -1)
    if span == "ytd":
        return date(as_of.year - 1, 12, 31)
    if span == "1y":
        return _shift_months(as_of, -12)
    raise ValueError(span)


def trading_dates(db: Session, picked: date | None = None, limit: int = DATES_LIMIT) -> list[str]:
    conn = db.connection()
    rows = [d for (d,) in conn.exec_driver_sql(
        "SELECT DISTINCT date FROM daily_prices ORDER BY date DESC LIMIT ?", (limit,)
    )]
    if picked is not None:
        iso = picked.isoformat()
        if iso not in rows:
            exists = conn.exec_driver_sql(
                "SELECT 1 FROM daily_prices WHERE date = ? LIMIT 1", (iso,)
            ).fetchone()
            if exists:
                rows.append(iso)
                rows.sort(reverse=True)
    return rows


def resolve_trading_date(db: Session, requested: date | None) -> date | None:
    conn = db.connection()
    if requested is None:
        raw = conn.exec_driver_sql("SELECT MAX(date) FROM daily_prices").scalar()
    else:
        raw = conn.exec_driver_sql(
            "SELECT MAX(date) FROM daily_prices WHERE date <= ?", (requested.isoformat(),)
        ).scalar()
    return date.fromisoformat(raw) if raw else None


def _universe_map(db: Session, as_of: date) -> dict[str, tuple[str, str | None, str | None]]:
    conn = db.connection()
    iso = as_of.isoformat()
    has_intervals = conn.exec_driver_sql("SELECT 1 FROM stock_class_intervals LIMIT 1").fetchone() is not None
    markets = tuple(MARKET_OF)
    marks = ",".join("?" * len(markets))
    if has_intervals:
        rows = conn.exec_driver_sql(
            f"SELECT c.code, COALESCE(s.name, c.code), c.market, COALESCE(c.sector33, s.sector33) "
            f"FROM stock_class_intervals c LEFT JOIN stocks s ON s.code = c.code "
            f"WHERE c.valid_from <= ? AND ? < c.valid_to "
            f"AND c.product_category = '011' AND substr(c.code, 5, 1) = '0' AND c.market IN ({marks})",
            (iso, iso, *markets),
        ).fetchall()
        if rows:
            return {code: (name, MARKET_OF.get(mk, mk), sec) for code, name, mk, sec in rows}
    has_prod = conn.exec_driver_sql(
        "SELECT 1 FROM stocks WHERE product_category IS NOT NULL LIMIT 1"
    ).fetchone() is not None
    where = "WHERE substr(code, 5, 1) = '0'"
    if has_prod:
        where += " AND (product_category = '011' OR product_category IS NULL)"
    rows = conn.exec_driver_sql(
        f"SELECT code, COALESCE(name, code), market, sector33 FROM stocks {where}"
    ).fetchall()
    if rows:
        return {code: (name, MARKET_OF.get(mk, mk) if mk else None, sec) for code, name, mk, sec in rows}
    rows = conn.exec_driver_sql(
        "SELECT DISTINCT code FROM daily_prices WHERE date = ? AND substr(code, 5, 1) = '0'", (iso,)
    ).fetchall()
    return {code: (code, None, None) for (code,) in rows}


def latest_reasons_for_date(db: Session, as_of: date) -> dict[tuple[str, str], dict[str, Any]]:
    rows = (
        db.query(LimitMoveReason)
        .filter(LimitMoveReason.date == as_of)
        .order_by(LimitMoveReason.saved_at.desc(), LimitMoveReason.id.desc())
        .all()
    )
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (row.code, row.side)
        if key in out:
            continue
        out[key] = {
            "reason_id": row.id,
            "reason": row.reason,
            "reason_author": row.author_ai,
            "reason_saved_at": row.saved_at,
            "reason_sources": json.loads(row.sources_json),
        }
    return out


def _scaled_base(close: float | None, adj_close: float | None, base_adj: float | None) -> tuple[float | None, float | None, float | None]:
    if close is None or not adj_close or not base_adj or base_adj <= 0:
        return None, None, None
    scale = close / adj_close
    base_close = base_adj * scale
    chg = close - base_close
    chg_pct = (adj_close / base_adj - 1.0) * 100.0
    return round(base_close, 1), round(chg, 1), round(chg_pct, 2)


def _query_with_cutoff(conn, as_of: date, cutoff: date, extra_where: str = "") -> list[tuple]:
    iso = as_of.isoformat()
    cut = cutoff.isoformat()
    floor = (cutoff - timedelta(days=BASE_LOOKBACK_DAYS)).isoformat()
    return conn.exec_driver_sql(
        f"SELECT p.code, p.close, p.high, p.low, p.adj_close, p.adj_high, p.adj_low, "
        f"p.volume, p.turnover, p.market_cap, p.upper_limit, p.lower_limit, "
        f"(SELECT q.adj_close FROM daily_prices q "
        f" WHERE q.code = p.code AND q.date <= ? AND q.date >= ? ORDER BY q.date DESC LIMIT 1) AS base_adj, "
        f"(SELECT q.date FROM daily_prices q "
        f" WHERE q.code = p.code AND q.date <= ? AND q.date >= ? ORDER BY q.date DESC LIMIT 1) AS base_date "
        f"FROM daily_prices p WHERE p.date = ? {extra_where}",
        (cut, floor, cut, floor, iso),
    ).fetchall()


def _base_row(
    code: str,
    meta: tuple[str, str | None, str | None],
    close: float | None,
    adj_close: float | None,
    base_adj: float | None,
    base_date: str | None,
    volume: float | None,
    turnover: float | None,
    market_cap: float | None,
) -> dict[str, Any]:
    name, market, sector33 = meta
    base_close, chg, chg_pct = _scaled_base(close, adj_close, base_adj)
    out: dict[str, Any] = {
        "code": code,
        "name": name,
        "market": market,
        "sector33": sector33,
        "close": close,
        "base_close": base_close,
        "base_date": base_date if base_close is not None else None,
        "chg": chg,
        "chg_pct": chg_pct,
        "volume": volume,
        "turnover": turnover,
        "market_cap": market_cap,
    }
    return out


def compute_price_ranking(
    db: Session,
    kind: PriceRankingKind,
    as_of: date,
    limit: int = 100,
) -> tuple[list[dict[str, Any]], int, str | None]:
    universe = _universe_map(db, as_of)
    if not universe:
        return [], 0, None
    conn = db.connection()
    if kind.startswith(("up_", "down_")):
        dir_key, _, span = kind.partition("_")
        cutoff = return_cutoff(as_of, span)
        raw_rows = _query_with_cutoff(conn, as_of, cutoff)
        items: list[dict[str, Any]] = []
        base_dates: dict[str, int] = {}
        for (code, close, _high, _low, adj_close, _ah, _al, vol, turn, cap, _ul, _ll, base_adj, bdate) in raw_rows:
            meta = universe.get(code)
            if meta is None:
                continue
            row = _base_row(code, meta, close, adj_close, base_adj, bdate, vol, turn, cap)
            pct = row["chg_pct"]
            if pct is None:
                continue
            if (dir_key == "up" and pct > 0) or (dir_key == "down" and pct < 0):
                items.append(row)
                if bdate:
                    base_dates[bdate] = base_dates.get(bdate, 0) + 1
        items.sort(key=lambda r: (-r["chg_pct"] if dir_key == "up" else r["chg_pct"], r["code"]))
        rep_base = max(base_dates.items(), key=lambda kv: (kv[1], kv[0]))[0] if base_dates else None
        total = len(items)
        picked = items[:limit]
        for i, r in enumerate(picked, 1):
            r["rank"] = i
        return picked, total, rep_base

    if kind in ("stop_high", "stop_low"):
        side = "upper" if kind == "stop_high" else "lower"
        col = "upper_limit" if side == "upper" else "lower_limit"
        cutoff = as_of - timedelta(days=1)
        raw_rows = _query_with_cutoff(conn, as_of, cutoff, f"AND p.{col} = 1")
        reasons = latest_reasons_for_date(db, as_of)
        items = []
        base_dates = {}
        for (code, close, _high, _low, adj_close, _ah, _al, vol, turn, cap, _ul, _ll, base_adj, bdate) in raw_rows:
            meta = universe.get(code)
            if meta is None:
                st = conn.exec_driver_sql(
                    "SELECT COALESCE(name, code), market, sector33 FROM stocks WHERE code = ?", (code,)
                ).fetchone()
                meta = (st[0], MARKET_OF.get(st[1], st[1]) if st[1] else None, st[2]) if st else (code, None, None)
            row = _base_row(code, meta, close, adj_close, base_adj, bdate, vol, turn, cap)
            info = reasons.get((code, side))
            if info:
                row.update(info)
            items.append(row)
            if bdate:
                base_dates[bdate] = base_dates.get(bdate, 0) + 1
        items.sort(key=lambda r: (
            r["chg_pct"] is None,
            -(r["chg_pct"] or 0.0) if side == "upper" else (r["chg_pct"] or 0.0),
            r["code"],
        ))
        for i, r in enumerate(items, 1):
            r["rank"] = i
        rep_base = max(base_dates.items(), key=lambda kv: (kv[1], kv[0]))[0] if base_dates else None
        return items, len(items), rep_base

    is_high = kind in ("high_52w", "high_ytd")
    window_start = (
        as_of - timedelta(days=SPAN_52W_DAYS)
        if kind in ("high_52w", "low_52w")
        else date(as_of.year, 1, 1)
    )
    iso = as_of.isoformat()
    prev_cut = (as_of - timedelta(days=1)).isoformat()
    prev_floor = (as_of - timedelta(days=1 + BASE_LOOKBACK_DAYS)).isoformat()
    cmp_op = "cur.adj_high > span.ext" if is_high else "cur.adj_low < span.ext"
    agg_fn = "MAX(p.adj_high)" if is_high else "MIN(p.adj_low)"
    raw_rows = conn.exec_driver_sql(
        f"WITH cur AS ("
        f"  SELECT code, close, high, low, adj_close, adj_high, adj_low, volume, turnover, market_cap "
        f"  FROM daily_prices WHERE date = ? AND adj_high IS NOT NULL AND adj_low IS NOT NULL"
        f"), span AS ("
        f"  SELECT p.code, {agg_fn} AS ext "
        f"  FROM daily_prices p JOIN cur USING (code) "
        f"  WHERE p.date >= ? AND p.date < ? "
        f"  GROUP BY p.code"
        f") "
        f"SELECT cur.code, cur.close, cur.high, cur.low, cur.adj_close, cur.adj_high, cur.adj_low, "
        f"cur.volume, cur.turnover, cur.market_cap, span.ext, "
        f"(SELECT q.adj_close FROM daily_prices q "
        f" WHERE q.code = cur.code AND q.date <= ? AND q.date >= ? ORDER BY q.date DESC LIMIT 1) AS base_adj, "
        f"(SELECT q.date FROM daily_prices q "
        f" WHERE q.code = cur.code AND q.date <= ? AND q.date >= ? ORDER BY q.date DESC LIMIT 1) AS base_date "
        f"FROM cur JOIN span USING (code) WHERE span.ext IS NOT NULL AND {cmp_op}",
        (iso, window_start.isoformat(), iso, prev_cut, prev_floor, prev_cut, prev_floor),
    ).fetchall()
    items = []
    base_dates = {}
    for (code, close, high, low, adj_close, adj_high, adj_low, vol, turn, cap, prev_ext_adj, base_adj, bdate) in raw_rows:
        meta = universe.get(code)
        if meta is None:
            continue
        row = _base_row(code, meta, close, adj_close, base_adj, bdate, vol, turn, cap)
        scale = (close / adj_close) if (close is not None and adj_close) else 1.0
        row["extremum"] = high if is_high else low
        row["prev_extremum"] = round(prev_ext_adj * scale, 1) if prev_ext_adj is not None else None
        items.append(row)
        if bdate:
            base_dates[bdate] = base_dates.get(bdate, 0) + 1
    items.sort(key=lambda r: (
        r["chg_pct"] is None,
        -(r["chg_pct"] or 0.0) if is_high else (r["chg_pct"] or 0.0),
        r["code"],
    ))
    total = len(items)
    for i, r in enumerate(items, 1):
        r["rank"] = i
    rep_base = max(base_dates.items(), key=lambda kv: (kv[1], kv[0]))[0] if base_dates else None
    return items, total, rep_base


def limit_targets_for_date(db: Session, as_of: date, missing_only: bool = False) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for kind, side in (("stop_high", "upper"), ("stop_low", "lower")):
        rows, _, _ = compute_price_ranking(db, kind, as_of)
        for r in rows:
            if missing_only and r.get("reason"):
                continue
            items.append({"side": side, **r})
    if not items:
        return []
    codes = sorted({r["code"] for r in items})
    marks = ",".join("?" * len(codes))
    start_ts = f"{(as_of - timedelta(days=DISCLOSURE_LOOKBACK_DAYS)).isoformat()} 00:00:00"
    end_ts = f"{as_of.isoformat()} 23:59:59"
    disclosures: dict[str, list[dict[str, str | None]]] = {}
    for code, no, at, title in db.connection().exec_driver_sql(
        f"SELECT code, disclosure_no, disclosed_at, title FROM tdnet_disclosures "
        f"WHERE code IN ({marks}) AND disclosed_at >= ? AND disclosed_at <= ? "
        f"ORDER BY disclosed_at DESC, disclosure_no DESC",
        (*codes, start_ts, end_ts),
    ):
        disclosures.setdefault(code, []).append({
            "disclosure_no": no,
            "disclosed_at": str(at)[:16] if at else None,
            "title": title,
        })
    for r in items:
        r["disclosures"] = disclosures.get(r["code"], [])
    return items
