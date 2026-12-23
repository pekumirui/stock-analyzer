from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import SPAN_52W_DAYS
from app.market.jquants_names import TOPIX_TR_CODE
from app.market.margin import sector_short_ratios_on
from app.market.market_index import MARKETS, POPULATION, SCALES
from app.market.price_ranking import PRICE_RANKING_KINDS
from earnings_tools import DAY_TIMEOUT, GetJson, _clamp, _mn, _num, _pct, _str_list, _tsv, code4, parse_date

SECTIONS = ("sectors", "breadth", "scale")
SPANS = (1, 5, 20, 60, 240)
SUMMARY_SPANS = (1, 5, 20)
SORT_SPAN = 5
SUMMARY_SECTORS = 5
SECTOR_STOCKS = 10
BREADTH_DAYS = 10
RATIO_SPANS = (25, 6)
RANKING_LIMIT = 20
MAX_RANKING_LIMIT = 100
LIMIT_KINDS = ("stop_high", "stop_low")
SITE = "https://kabukpi.com"
REASON_NOTE = ("「AI 調査の理由」は、AI が開示と報道から書いた要約。売買の判断に使うなら出典で確かめる。"
               f"{SITE} の出典はログインが要る。URL の末尾は TDnet の開示番号で、corpus_read の doc_id に渡すと読めることがある")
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


def _ret(c: list[float], j: int, back: int) -> float | None:
    return None if j < back else (c[j] / c[j - back] - 1) * 100


def _closes_line(name: str, rows: list[tuple[str, float]]) -> str:
    c = [r[1] for r in rows]
    return f"{name} {rows[-1][0]} 終値 {c[-1]} 騰落% " + " / ".join(f"{k}日 {_pct(_ret(c, len(c) - 1, k))}" for k in SPANS)


def _topix(conn: sqlite3.Connection, iso: str, days: int | None) -> tuple[list[str], list[str]]:
    count = max(SPANS[-1], days or 0) + 1
    rows = conn.execute("SELECT date, round(close, 2) FROM topix WHERE date <= ? AND close IS NOT NULL "
                        "ORDER BY date DESC LIMIT ?", (iso, count)).fetchall()[::-1]
    tr_rows = conn.execute("SELECT date, round(close, 2) FROM index_bars WHERE code = ? AND date <= ? AND close IS NOT NULL "
                           "ORDER BY date DESC LIMIT ?", (TOPIX_TR_CODE, iso, count)).fetchall()[::-1]
    tr_line = [_closes_line("TOPIX配当込", tr_rows)] if tr_rows else []
    if not rows:
        return [f"TOPIX の値が {iso} 以前に無い", *tr_line], []
    t, c = [r[0] for r in rows], [r[1] for r in rows]
    i = len(c) - 1
    hi = conn.execute("SELECT round(MAX(high), 2) FROM topix WHERE date >= ? AND date <= ?",
                      ((date.fromisoformat(t[i]) - timedelta(days=SPAN_52W_DAYS)).isoformat(), t[i])).fetchone()[0]
    lines = [f"{_closes_line('TOPIX', rows)} 52週高値 {hi}（{_pct((c[i] / hi - 1) * 100)}%）", *tr_line]
    if days is None:
        return lines, []
    tr = dict(tr_rows)
    daily = [[t[j], c[j], _pct(_ret(c, j, 1)), tr.get(t[j], "")] for j in range(max(0, i - days + 1), i + 1)]
    return lines, ["", "## TOPIX 日足", _tsv([["日付", "終値", "前日比%", "配当込終値"]] + daily)]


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


def _sector_table(rows: list[tuple[str, Series]], dates: list[str], spans: tuple[int, ...], shorts: dict[str, float]) -> str:
    body = [[*row, _num(None if row[0] not in shorts else shorts[row[0]] * 100)] for row in _span_rows(rows, dates, spans)]
    return _tsv([["業種", *(f"{k}日%" for k in spans), "空売り比率%"], *body])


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


def _ranking_kind(args: dict[str, Any]) -> str | None:
    kind = args.get("ranking")
    if kind is not None and kind not in PRICE_RANKING_KINDS:
        raise ValueError(f"ranking に無い種類: {kind}。使える種類: {', '.join(PRICE_RANKING_KINDS)}")
    return kind


def _sources(row: dict[str, Any]) -> str:
    return " / ".join(f"{s['title']} {SITE if s['url'].startswith('/') else ''}{s['url']}" for s in row.get("reason_sources") or [])


def _ranking(get_json: GetJson, kind: str, iso: str, limit: int) -> list[str]:
    d = get_json("/api/ranking/price", {"kind": kind, "date": iso, "limit": limit}, DAY_TIMEOUT)
    rows = d["rows"][:limit]
    base = f"、比べた日 {d['base_date']}" if d["base_date"] else ""
    title = f"## ランキング {kind}（{d['date'] or iso}{base}、該当 {d['total']} 社中 {len(rows)} 社）"
    if not rows:
        return ["", title, "該当なし"]
    renewed = any(r.get("extremum") is not None for r in rows)
    researched = kind in LIMIT_KINDS
    head = ["順位", "code", "銘柄", "業種", "市場", "騰落%", "終値", "売買代金億", "時価総額億"] + (["更新した値", "それまでの値"] if renewed else [])
    head += ["AI 調査の理由", "出典"] if researched else []
    body = [[str(r["rank"]), code4(r["code"]), r["name"], r["sector33"], r["market"], _pct(r["chg_pct"]), _price(r["close"]),
             "" if r["turnover"] is None else f"{r['turnover'] / 1e8:,.1f}",
             "" if r["market_cap"] is None else f"{r['market_cap'] / 100:,.0f}",
             *([_price(r.get("extremum")), _price(r.get("prev_extremum"))] if renewed else []),
             *([r.get("reason") or "未調査", _sources(r)] if researched else [])] for r in rows]
    return ["", title, *([REASON_NOTE] if researched else []), _tsv([head, *body])]


def tool_market_context(args: dict[str, Any], open_db: Callable[[], sqlite3.Connection], get_json: GetJson,
                        open_session: Callable[[], Session]) -> str:
    iso = parse_date(args.get("date"), default=date.today()).isoformat()
    days = None if args.get("days") is None else _clamp(args.get("days"), 0, 1, 250, "days")
    sections = _sections(args)
    sector = str(args.get("sector") or "").strip()
    kind = _ranking_kind(args)
    limit = _clamp(args.get("ranking_limit"), RANKING_LIMIT, 1, MAX_RANKING_LIMIT, "ranking_limit")
    summary = not sections and not sector and kind is None
    ranking = _ranking(get_json, kind, iso, limit) if kind else []
    conn = open_db()
    try:
        topix, daily = _topix(conn, iso, days)
        need = max(SPANS[-1], (days or BREADTH_DAYS) + RATIO_SPANS[0] - 1)
        dates = [d for (d,) in conn.execute("SELECT date FROM market_breadth_daily WHERE date <= ? "
                                            "GROUP BY date ORDER BY date DESC LIMIT ?", (iso, need))][::-1]
        if not dates:
            return "\n".join([*topix, f"業種・騰落数の集計が {iso} 以前に無い"] + ranking + daily)
        br = _breadth(conn, dates)
        out = [*topix, _prime_line(br, dates)]
        kinds = (["sector33"] if summary or "sectors" in sections else []) + (["scale", "market"] if "scale" in sections else [])
        idx = _index_series(conn, kinds, dates)
        sectors = _sectors_by_span(idx, dates)
        sort_note = f"{dates[-1]}、{SORT_SPAN}日騰落で並べる。時価総額加重"
        shorts: dict[str, float] = {}
        if sectors:
            with open_session() as db:
                short_day, shorts = sector_short_ratios_on(db, date.fromisoformat(iso))
            if short_day and short_day.isoformat() != dates[-1]:
                sort_note += f"。空売り比率は {short_day} の値"
        if summary:
            n = SUMMARY_SECTORS
            picked = sectors if len(sectors) <= 2 * n else sectors[:n] + sectors[-n:]
            out += ["", f"## 業種 上位{n}・下位{n}（{sort_note}）",
                    _sector_table(picked, dates, SUMMARY_SPANS, shorts)]
        if "sectors" in sections:
            out += ["", f"## 33業種（{sort_note}）",
                    _sector_table(sectors, dates, SPANS, shorts)]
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
    return "\n".join(out + ranking + daily)
