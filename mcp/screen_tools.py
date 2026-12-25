from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from datetime import date
from statistics import median
from typing import Any

from sqlalchemy.orm import Session

from app.market.margin import MARGIN_TYPES, alerts_on, fee_per_day, lending_fees_on, tradable_margin_types
from app.market.market_index import MARKET_OF, MARKETS
from app.models import LendingFee, MarginAlert, ScreenMetric
from app.paper_trade.calendar import next_session
from app.paper_trade.margin import LEGS, Barred, opening_terms
from earnings_tools import _clamp, _str_list, _tsv, alert_tags, code4, fee_per_close

DEFAULT_LIMIT = 30
MAX_LIMIT = 100
MAX_FILTERS = 20
NOT_FIELDS = ("code", "price_date", "computed_at", "div_up_from_start", "margin_type")
FIELDS = {c.key: c for c in ScreenMetric.__table__.columns if c.key not in NOT_FIELDS}
KINDS = {name: c.type.python_type for name, c in FIELDS.items()}
STREAK, STREAK_OPEN = "div_up_years", "div_up_from_start"
ORDERS = ("desc", "asc")
SHORT_SALE = LEGS["margin_short", "sell"]


def _same_name(name: str) -> str:
    return name.strip().replace("・", "･")


def field_guide() -> str:
    return "\n".join(f"{name}\t{c.comment}" for name, c in FIELDS.items())


def _field(raw: Any, label: str) -> str:
    if raw not in FIELDS:
        raise ValueError(f"{label} に無い項目: {raw}。使える項目:\n{field_guide()}")
    return raw


def _bound(name: str, raw: Any, side: str) -> Any:
    if raw is None:
        return None
    if KINDS[name] is date:
        try:
            return date.fromisoformat(str(raw)).isoformat()
        except ValueError:
            raise ValueError(f"{name} の {side} は YYYY-MM-DD で書く: {raw}") from None
    if isinstance(raw, bool) and KINDS[name] is bool:
        return int(raw)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{name} の {side} は数で書く: {raw}")
    return raw


def _filters(raw: Any) -> list[tuple[str, Any, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(f, dict) for f in raw):
        raise ValueError("filters は [{field, min, max}] の配列で渡す")
    if len(raw) > MAX_FILTERS:
        raise ValueError(f"filters は {MAX_FILTERS} 個まで")
    out = []
    for f in raw:
        unknown = f.keys() - {"field", "min", "max"}
        if unknown:
            raise ValueError(f"filters に無いキー: {', '.join(sorted(unknown))}。使えるのは field, min, max")
        name = _field(f.get("field"), "filters")
        lo, hi = _bound(name, f.get("min"), "min"), _bound(name, f.get("max"), "max")
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"{name} の min が max より大きい")
        out.append((name, lo, hi))
    return out


def _names(asked: list[str], known: dict[str, list[str]], label: str) -> list[str]:
    for name in asked:
        if _same_name(name) not in known:
            raise ValueError(f"{label} に無い名前: {name}。使える名前: {', '.join(sorted(known))}")
    return [stored for name in asked for stored in known[_same_name(name)]]


def _sectors(conn: sqlite3.Connection, asked: list[str]) -> list[str]:
    known = {_same_name(n): [n] for (n,) in conn.execute(
        "SELECT DISTINCT s.sector33 FROM screen_metrics m JOIN stocks s ON s.code = m.code WHERE s.sector33 IS NOT NULL")}
    return _names(asked, known, "sectors")


def _markets(asked: list[str]) -> list[str]:
    return _names(asked, {m: [k for k, v in MARKET_OF.items() if v == m] for m in MARKETS}, "markets")


def _margin_types(asked: list[str]) -> list[str]:
    return _names(asked, {m: [m] for m in MARGIN_TYPES}, "margin_types")


def _in(column: str, names: list[str]) -> str:
    return f"{column} IN ({', '.join('?' * len(names))})"


def _number(v: float) -> str:
    return f"{v:g}" if isinstance(v, float) and abs(v) < 1e5 else str(v)


def _show(row: sqlite3.Row, name: str) -> str:
    v = row[name]
    if v is None:
        return ""
    if KINDS[name] is bool:
        return "はい" if v else "いいえ"
    if name == STREAK and row[STREAK_OPEN]:
        return f"{v}+"
    return _number(v)


def _median_lines(rows: list[sqlite3.Row], shown: list[str]) -> list[str]:
    names = [n for n in shown if KINDS[n] in (int, float)]
    by_sector: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        by_sector.setdefault(r["sector33"] or "", []).append(r)
    table = [["業種", "社数", *(cell for n in names for cell in (n, f"{n} の社数"))]]
    for sector, members in sorted(by_sector.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        line = [sector, len(members)]
        for n in names:
            values = [r[n] for r in members if r[n] is not None]
            line += [_number(round(median(values), 4)) if values else "", len(values)]
        table.append(line)
    skipped = [n for n in shown if n not in names]
    return ["", f"## 業種ごとの中央値（該当 {len(rows)} 社の全部から。項目の社数は、値のある会社の数）",
            *([f"数でないので中央値を出さない項目: {', '.join(skipped)}"] if skipped else []), _tsv(table)]


def _flag(raw: Any, label: str) -> bool:
    if raw is not None and not isinstance(raw, bool):
        raise ValueError(f"{label} は true か false で渡す: {raw}")
    return bool(raw)


def _barred(margin_type: str | None, alert: MarginAlert | None) -> bool:
    try:
        opening_terms(SHORT_SALE, margin_type, alert)
    except Barred:
        return True
    return False


def _restriction_cell(alert: MarginAlert | None) -> str:
    return alert_tags({c.key: getattr(alert, c.key) for c in MarginAlert.__table__.columns}) if alert else ""


def _fee_cell(fee: LendingFee | None, close: float | None) -> str:
    if fee is None:
        return ""
    per_day = fee_per_day(fee)
    return f"{per_day:g}円{fee_per_close(per_day, close)}" if per_day else "0"


def tool_stock_find(args: dict[str, Any], open_db: Callable[[], sqlite3.Connection], open_session: Callable[[], Session],
                    today: date | None = None, codes: Sequence[str] = ()) -> str:
    filters = _filters(args.get("filters"))
    used = list(dict.fromkeys(name for name, lo, hi in filters if lo is not None or hi is not None))
    unbounded = list(dict.fromkeys(name for name, _, _ in filters if name not in used))
    sort = _field(args.get("sort") or (used[0] if used else "market_cap"), "sort")
    order = str(args.get("order") or "desc")
    if order not in ORDERS:
        raise ValueError(f"order は {' か '.join(ORDERS)}")
    if len(codes) > MAX_LIMIT:
        raise ValueError(f"codes は {MAX_LIMIT} 銘柄まで")
    limit = _clamp(args.get("limit"), MAX_LIMIT if codes else DEFAULT_LIMIT, 1, MAX_LIMIT, "limit")
    asked_sectors, asked_markets = _str_list(args.get("sectors"), "sectors"), _str_list(args.get("markets"), "markets")
    margin_types = _margin_types(_str_list(args.get("margin_types"), "margin_types"))
    shortable = _flag(args.get("shortable"), "shortable")
    sector_medians = _flag(args.get("sector_medians"), "sector_medians")
    shown = list(dict.fromkeys([*(name for name, _, _ in filters), sort]))
    today = today or date.today()
    conn = open_db()
    conn.row_factory = sqlite3.Row
    try:
        with open_session() as db:
            alerts = alerts_on(db, today)
            kinds = tradable_margin_types(db, next_session(today)) if shortable else {}
            fees_date, fees = lending_fees_on(db, today) if shortable else (None, {})
        day, computed, total = conn.execute("SELECT MAX(price_date), MAX(computed_at), COUNT(*) FROM screen_metrics").fetchone()
        if not total:
            return "指標がまだ計算されていない"
        listed_codes = {code for (code,) in conn.execute("SELECT code FROM screen_metrics")}
        unlisted = [code for code in codes if code not in listed_codes]
        scope, scope_args = ["1 = 1"], []
        for column, names in (("m.code", list(codes)), ("s.sector33", _sectors(conn, asked_sectors)), ("s.market", _markets(asked_markets))):
            if names:
                scope.append(_in(column, names))
                scope_args += names
        source = f"FROM screen_metrics m JOIN stocks s ON s.code = m.code WHERE {' AND '.join(scope)}"
        no_margin_type = 0
        if margin_types:
            no_margin_type = conn.execute(f"SELECT COUNT(*) {source} AND m.margin_type IS NULL", scope_args).fetchone()[0]
            source += f" AND {_in('m.margin_type', margin_types)}"
            scope_args += margin_types
        cut_by_type = cut_by_alert = 0
        if shortable:
            listed = [code for (code,) in conn.execute(f"SELECT m.code {source}", scope_args)]
            lendable = [code for code in listed if not _barred(kinds.get(code), None)]
            allowed = [code for code in lendable if not _barred(kinds.get(code), alerts.get(code))]
            cut_by_type, cut_by_alert = len(listed) - len(lendable), len(lendable) - len(allowed)
            source += f" AND {_in('m.code', allowed)}"
            scope_args += allowed
        counts = ", ".join(f"COALESCE(SUM(m.{n} IS NULL), 0)" for n in used)
        some_missing = f"COALESCE(SUM({' OR '.join(f'm.{n} IS NULL' for n in used)}), 0)" if used else "0"
        looked, missing, *each = conn.execute(
            f"SELECT COUNT(*), {some_missing}{', ' + counts if used else ''} {source}", scope_args).fetchone()
        tests, test_args = [], []
        for name, lo, hi in filters:
            for op, bound in ((">=", lo), ("<=", hi)):
                if bound is not None:
                    tests.append(f" AND m.{name} {op} ?")
                    test_args.append(bound)
        where = source + "".join(tests)
        matched = conn.execute(f"SELECT COUNT(*) {where}", scope_args + test_args).fetchone()[0]
        rows = conn.execute(
            "SELECT s.name, s.sector33, s.market, "
            f"(SELECT close FROM daily_prices p WHERE p.code = m.code AND p.date = m.price_date) AS close, m.* {where} "
            f"ORDER BY m.{sort} IS NULL, m.{sort} {order.upper()}, m.code LIMIT ?",
            [*scope_args, *test_args, limit]).fetchall()
        everyone = conn.execute(f"SELECT s.sector33, {', '.join(f'm.{n}' for n in shown)} {where}",
                                scope_args + test_args).fetchall() if sector_medians else []
    finally:
        conn.close()
    direction = "大きい" if order == "desc" else "小さい"
    cut = f"。shortable で外れた会社は、貸借区分で {cut_by_type} 社、規制で {cut_by_alert} 社" if shortable else ""
    lines = [(f"該当 {matched} 社（調べた {looked} 社{cut}）。{len(rows)} 社を {sort} の{direction}順に表示。"
              f"株価は {day}、計算は {str(computed)[:16]}")]
    if unlisted:
        lines.append(f"指標の表に無い銘柄（上場中の普通株でないか、日足が無い）: {', '.join(code4(c) for c in unlisted)}")
    if used:
        by_field = "、".join(f"{n} {k}" for n, k in zip(used, each) if k)
        lines.append(f"値が無くて外れた会社 {missing} 社" + (f"（{by_field}）" if by_field else ""))
    if unbounded:
        lines.append(f"min も max も無いので絞り込まずに値だけ出した項目: {', '.join(unbounded)}")
    if no_margin_type:
        lines.append(f"貸借区分の記録が無くて外れた会社 {no_margin_type} 社")
    if rows:
        published = max((a.pub_date for a in alerts.values()), default=None)
        head = ["code", "銘柄", "業種", "市場", "貸借区分", f"規制（{f'{published} 公表' if published else '記録なし'}）",
                *([f"逆日歩/日（{f'申込日 {fees_date}' if fees_date else '記録なし'}）"] if shortable else []), *shown]
        body = [[code4(r["code"]), r["name"], r["sector33"], r["market"], r["margin_type"] or "",
                 _restriction_cell(alerts.get(r["code"])),
                 *([_fee_cell(fees.get(r["code"]), r["close"])] if shortable else []), *(_show(r, n) for n in shown)]
                for r in rows]
        lines += ["", _tsv([head, *body])]
    if STREAK in shown and any(r[STREAK_OPEN] for r in rows):
        lines += ["", f"{STREAK} の + は、データの始まりまで増配が続いている。本当の年数はもっと長いかもしれない"]
    if everyone:
        lines += _median_lines(everyone, shown)
    return "\n".join(lines)
