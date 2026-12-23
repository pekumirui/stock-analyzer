from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date
from typing import Any

from app.market.margin import MARGIN_TYPES
from app.market.market_index import MARKET_OF, MARKETS
from app.models import ScreenMetric
from earnings_tools import _clamp, _str_list, _tsv, code4

DEFAULT_LIMIT = 30
MAX_LIMIT = 100
MAX_FILTERS = 20
NOT_FIELDS = ("code", "price_date", "computed_at", "div_up_from_start", "margin_type")
FIELDS = {c.key: c for c in ScreenMetric.__table__.columns if c.key not in NOT_FIELDS}
KINDS = {name: c.type.python_type for name, c in FIELDS.items()}
STREAK, STREAK_OPEN = "div_up_years", "div_up_from_start"
ORDERS = ("desc", "asc")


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
        if lo is None and hi is None:
            raise ValueError(f"{name} に min か max を渡す")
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


def _show(row: sqlite3.Row, name: str) -> str:
    v = row[name]
    if v is None:
        return ""
    if KINDS[name] is bool:
        return "はい" if v else "いいえ"
    if name == STREAK and row[STREAK_OPEN]:
        return f"{v}+"
    return f"{v:g}" if isinstance(v, float) and abs(v) < 1e5 else str(v)


def tool_stock_find(args: dict[str, Any], open_db: Callable[[], sqlite3.Connection]) -> str:
    filters = _filters(args.get("filters"))
    sort = _field(args.get("sort") or (filters[0][0] if filters else "market_cap"), "sort")
    order = str(args.get("order") or "desc")
    if order not in ORDERS:
        raise ValueError(f"order は {' か '.join(ORDERS)}")
    limit = _clamp(args.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT, "limit")
    asked_sectors, asked_markets = _str_list(args.get("sectors"), "sectors"), _str_list(args.get("markets"), "markets")
    margin_types = _margin_types(_str_list(args.get("margin_types"), "margin_types"))
    conn = open_db()
    conn.row_factory = sqlite3.Row
    try:
        day, computed, total = conn.execute("SELECT MAX(price_date), MAX(computed_at), COUNT(*) FROM screen_metrics").fetchone()
        if not total:
            return "指標がまだ計算されていない。毎晩の日次バッチのあとに使える"
        scope, scope_args = ["1 = 1"], []
        for column, names in (("s.sector33", _sectors(conn, asked_sectors)), ("s.market", _markets(asked_markets))):
            if names:
                scope.append(_in(column, names))
                scope_args += names
        source = f"FROM screen_metrics m JOIN stocks s ON s.code = m.code WHERE {' AND '.join(scope)}"
        no_margin_type = 0
        if margin_types:
            no_margin_type = conn.execute(f"SELECT COUNT(*) {source} AND m.margin_type IS NULL", scope_args).fetchone()[0]
            source += f" AND {_in('m.margin_type', margin_types)}"
            scope_args += margin_types
        used = list(dict.fromkeys(name for name, _, _ in filters))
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
            f"SELECT s.name, s.sector33, s.market, m.* {where} "
            f"ORDER BY m.{sort} IS NULL, m.{sort} {order.upper()}, m.code LIMIT ?",
            [*scope_args, *test_args, limit]).fetchall()
    finally:
        conn.close()
    shown = list(dict.fromkeys([*used, sort]))
    direction = "大きい" if order == "desc" else "小さい"
    lines = [(f"該当 {matched} 社（調べた {looked} 社）。{len(rows)} 社を {sort} の{direction}順に表示。"
              f"株価は {day}、計算は {str(computed)[:16]}")]
    if used:
        by_field = "、".join(f"{n} {k}" for n, k in zip(used, each) if k)
        lines.append(f"値が無くて外れた会社 {missing} 社" + (f"（{by_field}）" if by_field else ""))
    if no_margin_type:
        lines.append(f"貸借区分がまだ入っていなくて外れた会社 {no_margin_type} 社（夜の日次バッチが入れる）")
    if rows:
        head = ["code", "銘柄", "業種", "市場", "貸借区分", *shown]
        body = [[code4(r["code"]), r["name"], r["sector33"], r["market"], r["margin_type"] or "", *(_show(r, n) for n in shown)] for r in rows]
        lines += ["", _tsv([head, *body])]
    if STREAK in shown and any(r[STREAK_OPEN] for r in rows):
        lines += ["", f"{STREAK} の + は、データの始まりまで増配が続いている。本当の年数はもっと長いかもしれない"]
    return "\n".join(lines)
