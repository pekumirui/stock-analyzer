from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from app.config import SPAN_52W_DAYS
from app.market.market_index import MARKETS, POPULATION, SCALES
from earnings_tools import _clamp, _mn, _num, _pct, _str_list, _tsv, code4, parse_date

SECTIONS = ("sectors", "breadth", "scale")
SPANS = (1, 5, 20, 60, 240)
SUMMARY_SPANS = (1, 5, 20)
SORT_SPAN = 5
SUMMARY_SECTORS = 5
SECTOR_STOCKS = 10
BREADTH_DAYS = 10
RATIO_SPANS = (25, 6)
SCALE_KEYS = tuple(dict.fromkeys(SCALES.values()))

Series = dict[str, float]


def _sections(args: dict[str, Any]) -> list[str]:
    raw = _str_list(args.get("sections"), "sections")
    unknown = [s for s in raw if s not in SECTIONS]
    if unknown:
        raise ValueError(f"sections に無い名前: {unknown}。使える名前: {', '.join(SECTIONS)}")
    return [s for s in SECTIONS if s in raw]


def _same_sector(name: str) -> str:
    return name.strip().replace("・", "･")


def _price(v: float | None) -> str:
    return "" if v is None else f"{v:.1f}".rstrip("0").rstrip(".")


def _topix(conn: sqlite3.Connection, iso: str, days: int | None) -> tuple[str, list[str]]:
    rows = conn.execute("SELECT date, round(close, 2) FROM topix WHERE date <= ? AND close IS NOT NULL "
                        "ORDER BY date DESC LIMIT ?", (iso, max(SPANS[-1], days or 0) + 1)).fetchall()[::-1]
    if not rows:
        return f"TOPIX の値が {iso} 以前に無い", []
    t, c = [r[0] for r in rows], [r[1] for r in rows]
    i = len(c) - 1

    def ret(j: int, back: int) -> float | None:
        return None if j < back else (c[j] / c[j - back] - 1) * 100

    hi = conn.execute("SELECT round(MAX(high), 2) FROM topix WHERE date >= ? AND date <= ?",
                      ((date.fromisoformat(t[i]) - timedelta(days=SPAN_52W_DAYS)).isoformat(), t[i])).fetchone()[0]
    line = (f"TOPIX {t[i]} 終値 {c[i]} 騰落% " + " / ".join(f"{k}日 {_pct(ret(i, k))}" for k in SPANS)
            + f" 52週高値 {hi}（{_pct((c[i] / hi - 1) * 100)}%）")
    if days is None:
        return line, []
    daily = [[t[j], c[j], _pct(ret(j, 1))] for j in range(max(0, i - days + 1), i + 1)]
    return line, ["", "## TOPIX 日足", _tsv([["日付", "終値", "前日比%"]] + daily)]


def _index_series(conn: sqlite3.Connection, kinds: list[str], dates: list[str]) -> dict[tuple[str, str], Series]:
    out: dict[tuple[str, str], Series] = {}
    if not kinds:
        return out
    q = (f"SELECT kind, key, date, ret FROM market_index_daily WHERE kind IN ({','.join('?' * len(kinds))}) "
         "AND date >= ? AND date <= ?")
    for kind, key, d, r in conn.execute(q, (*kinds, dates[-SPANS[-1]:][0], dates[-1])):
        out.setdefault((kind, key), {})[d] = r
    return out


def _cum(s: Series, dates: list[str], span: int) -> float | None:
    if len(dates) < span:
        return None
    p = 1.0
    for d in dates[-span:]:
        p *= 1 + s.get(d, 0.0)
    return (p - 1) * 100


def _span_rows(series: list[tuple[str, Series]], dates: list[str], spans: tuple[int, ...]) -> list[list[str]]:
    return [[name] + [_pct(_cum(s, dates, k)) for k in spans] for name, s in series]


def _sectors_by_span(idx: dict[tuple[str, str], Series], dates: list[str]) -> list[tuple[str, Series]]:
    rows = [(key, s) for (kind, key), s in idx.items() if kind == "sector33"]
    return sorted(rows, key=lambda r: -(_cum(r[1], dates, SORT_SPAN) or 0.0))


def _breadth(conn: sqlite3.Connection, dates: list[str]) -> dict[tuple[str, str], tuple[int, ...]]:
    q = ("SELECT date, market, up, down, flat, new_high, new_low FROM market_breadth_daily "
         "WHERE date >= ? AND date <= ?")
    return {(d, m): rest for d, m, *rest in conn.execute(q, (dates[0], dates[-1]))}


def _ratio(br: dict[tuple[str, str], tuple[int, ...]], market: str, dates: list[str], i: int, span: int) -> str:
    if i + 1 < span:
        return ""
    win = [br[(d, market)] for d in dates[i + 1 - span:i + 1] if (d, market) in br]
    down = sum(r[1] for r in win)
    return _num(sum(r[0] for r in win) / down * 100) if down else ""


def _prime_line(br: dict[tuple[str, str], tuple[int, ...]], dates: list[str]) -> str:
    i = len(dates) - 1
    up, down, flat, new_high, new_low = br.get((dates[i], MARKETS[0]), (None,) * 5)
    ratios = " / ".join(f"{k}日 {_ratio(br, MARKETS[0], dates, i, k)}" for k in RATIO_SPANS)
    return (f"{MARKETS[0]} {dates[i]} 値上がり {up} / 値下がり {down} / 変わらず {flat} 騰落レシオ {ratios} "
            f"新高値 {new_high} / 新安値 {new_low}")


def _breadth_table(br: dict[tuple[str, str], tuple[int, ...]], dates: list[str], n: int) -> list[str]:
    head = ["日付"] + [f"{m}{c}" for m in MARKETS for c in ("上", "下", "騰落25", "騰落6", "新高", "新安")]
    rows = []
    for i in range(max(0, len(dates) - n), len(dates)):
        row = [dates[i]]
        for m in MARKETS:
            up, down, _flat, new_high, new_low = br.get((dates[i], m), (None,) * 5)
            row += [str(up), str(down), _ratio(br, m, dates, i, 25), _ratio(br, m, dates, i, 6),
                    "" if new_high is None else str(new_high), "" if new_low is None else str(new_low)]
        rows.append(row)
    return ["", "## 騰落数・騰落レシオ（25日・6日の値上がり数の合計 ÷ 値下がり数の合計 × 100）", _tsv([head] + rows)]


def _sector_stocks(conn: sqlite3.Connection, sector: str, iso: str) -> list[str]:
    names = {_same_sector(n): n for (n,) in conn.execute(
        f"SELECT DISTINCT sector33 FROM stocks WHERE {POPULATION} AND sector33 IS NOT NULL")}
    name = names.get(_same_sector(sector))
    if name is None:
        raise ValueError(f"sector に無い業種: {sector}。使える名前: {', '.join(sorted(names.values()))}")
    day = conn.execute("SELECT MAX(date) FROM daily_prices WHERE date <= ?", (iso,)).fetchone()[0]
    rows = []
    for code, nm, close, turnover, cap, adj, prev in conn.execute(
            "SELECT s.code, s.name, p.close, p.turnover, p.market_cap, p.adj_close, "
            "(SELECT q.adj_close FROM daily_prices q WHERE q.code = p.code AND q.date < p.date ORDER BY q.date DESC LIMIT 1) "
            "FROM stocks s JOIN daily_prices p ON p.code = s.code AND p.date = ? "
            f"WHERE s.code IN (SELECT code FROM stocks WHERE {POPULATION} AND sector33 = ?)", (day, name)):
        if adj is not None and prev:
            rows.append(((adj / prev - 1) * 100, code, nm, close, turnover, cap))
    rows.sort(key=lambda r: -r[0])
    shown = rows if len(rows) <= 2 * SECTOR_STOCKS else rows[:SECTOR_STOCKS] + rows[-SECTOR_STOCKS:]
    body = [[code4(code), nm, _pct(r), _price(close), _mn(turnover),
             "" if cap is None else f"{cap / 100:,.0f}"] for r, code, nm, close, turnover, cap in shown]
    return ["", f"## {name} 1日騰落の上位{SECTOR_STOCKS}・下位{SECTOR_STOCKS}（{day}、{len(rows)} 社中。優先株は除く）",
            _tsv([["code", "銘柄", "1日%", "終値", "売買代金百万", "時価総額億"]] + body)]


def tool_market_context(args: dict[str, Any], open_db: Callable[[], sqlite3.Connection]) -> str:
    iso = parse_date(args.get("date"), default=date.today()).isoformat()
    days = None if args.get("days") is None else _clamp(args.get("days"), 0, 1, 250, "days")
    sections = _sections(args)
    sector = str(args.get("sector") or "").strip()
    summary = not sections and not sector
    conn = open_db()
    try:
        topix, daily = _topix(conn, iso, days)
        need = max(SPANS[-1], (days or BREADTH_DAYS) + RATIO_SPANS[0] - 1)
        dates = [d for (d,) in conn.execute("SELECT date FROM market_breadth_daily WHERE date <= ? "
                                            "GROUP BY date ORDER BY date DESC LIMIT ?", (iso, need))][::-1]
        if not dates:
            return "\n".join([topix, f"業種・騰落数の集計が {iso} 以前に無い"] + daily)
        br = _breadth(conn, dates)
        out = [topix, _prime_line(br, dates)]
        kinds = (["sector33"] if summary or "sectors" in sections else []) + (["scale", "market"] if "scale" in sections else [])
        idx = _index_series(conn, kinds, dates)
        sectors = _sectors_by_span(idx, dates)
        sort_note = f"{dates[-1]}、{SORT_SPAN}日騰落で並べる。時価総額加重"
        if summary:
            n = SUMMARY_SECTORS
            picked = sectors if len(sectors) <= 2 * n else sectors[:n] + sectors[-n:]
            out += ["", f"## 業種 上位{n}・下位{n}（{sort_note}）",
                    _tsv([["業種"] + [f"{k}日%" for k in SUMMARY_SPANS]] + _span_rows(picked, dates, SUMMARY_SPANS))]
        if "sectors" in sections:
            out += ["", f"## 33業種（{sort_note}）",
                    _tsv([["業種"] + [f"{k}日%" for k in SPANS]] + _span_rows(sectors, dates, SPANS))]
        if "breadth" in sections:
            out += _breadth_table(br, dates, days or BREADTH_DAYS)
        if "scale" in sections:
            groups = [(k, idx.get(("scale", k), {})) for k in SCALE_KEYS] + [(m, idx.get(("market", m), {})) for m in MARKETS]
            out += ["", f"## 規模別・市場区分別（{dates[-1]}、時価総額加重）",
                    _tsv([["区分"] + [f"{k}日%" for k in SPANS]] + _span_rows(groups, dates, SPANS))]
        if sector:
            out += _sector_stocks(conn, sector, iso)
    finally:
        conn.close()
    return "\n".join(out + daily)
