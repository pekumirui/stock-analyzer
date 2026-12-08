#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.xbrl.codes import jq_lookup_code
from jobs._r2common import resolve_database_url, sqlite_path_from_url
from jobs.market.homepage_briefing import DEFAULT_CONFIG, FOUND_SLACK, load_registry

_DESCRIPTION = (
    f"最新の短信表紙が「決算補足説明資料：有」で、開示の {FOUND_SLACK.days} 日前以降に"
    "保存済みの説明資料が無い銘柄を、時価総額の大きい順に出す"
)
COLUMNS = (
    "code", "name", "scale_category", "disclosed_at", "last_pub",
    "n_docs", "market_cap", "homepage", "in_registry",
)
_LATEST = """
SELECT code, disclosed_at, has_material
FROM (
    SELECT code, disclosed_at, has_material,
           ROW_NUMBER() OVER (
               PARTITION BY code
               ORDER BY disclosed_at DESC, disclosure_no DESC
           ) AS n
    FROM tanshin_covers
    WHERE disclosed_at IS NOT NULL AND disclosed_at != ''
)
WHERE n = 1 AND has_material = 1
"""
_DOCS = """
SELECT code, MAX(pubdate) AS last_pub, COUNT(*) AS n_docs
FROM briefing_documents
WHERE status = 'saved' AND pubdate IS NOT NULL AND pubdate != ''
GROUP BY code
"""
_PRICES = """
SELECT p.code, p.market_cap
FROM daily_prices p
JOIN (
    SELECT code, MAX(date) AS date FROM daily_prices GROUP BY code
) latest ON latest.code = p.code AND latest.date = p.date
"""
_STOCKS = """
SELECT s.code, s.name, s.scale_category, h.url
FROM stocks s
LEFT JOIN homepages h ON h.code = s.code
"""


@dataclass(frozen=True)
class Gap:
    code: str
    name: str
    scale_category: str
    disclosed_at: str
    last_pub: str
    n_docs: int
    market_cap: float | None
    homepage: str
    in_registry: bool


def _stamp(value: object) -> str:
    return str(value).strip().replace("T", " ")[:19]


def _near(last_pub: str, disclosed_at: str) -> bool:
    if not last_pub:
        return False
    at = datetime.strptime(_stamp(disclosed_at), "%Y-%m-%d %H:%M:%S")
    return _stamp(last_pub) >= (at - FOUND_SLACK).strftime("%Y-%m-%d %H:%M:%S")


def _cap(value: float | None) -> str:
    if value is None:
        return ""
    if value.is_integer():
        return str(int(value))
    return format(value, "f").rstrip("0").rstrip(".")


def _summary(gaps: list[Gap]) -> str:
    n = len(gaps)
    none = sum(gap.n_docs == 0 for gap in gaps)
    stale = sum(gap.n_docs > 0 for gap in gaps)
    known = sum(gap.in_registry for gap in gaps)
    return f"n={n} n_none={none} n_stale={stale} n_in_registry={known} n_not_in_registry={n - known}"


def _line(gap: Gap) -> str:
    return "\t".join((
        gap.code, gap.name, gap.scale_category, gap.disclosed_at, gap.last_pub,
        str(gap.n_docs), _cap(gap.market_cap), gap.homepage, "1" if gap.in_registry else "0",
    ))


def census(conn: sqlite3.Connection, config: Path = DEFAULT_CONFIG) -> list[Gap]:
    registered = {jq_lookup_code(issuer.code) for issuer in load_registry(config)}
    docs = {code: (last_pub, n_docs) for code, last_pub, n_docs in conn.execute(_DOCS)}
    stocks = {
        code: (name or "", scale or "", url or "")
        for code, name, scale, url in conn.execute(_STOCKS)
    }
    caps = dict(conn.execute(_PRICES))
    gaps: list[Gap] = []
    for code, disclosed_at, _has in conn.execute(_LATEST):
        last_pub, n_docs = docs.get(code, ("", 0))
        if _near(str(last_pub or ""), str(disclosed_at)):
            continue
        name, scale, url = stocks.get(code, ("", "", ""))
        raw_cap = caps.get(code)
        gaps.append(Gap(
            code=str(code),
            name=name,
            scale_category=scale,
            disclosed_at=_stamp(disclosed_at),
            last_pub=_stamp(last_pub) if last_pub else "",
            n_docs=int(n_docs),
            market_cap=None if raw_cap is None else float(raw_cap),
            homepage=url,
            in_registry=jq_lookup_code(str(code)) in registered,
        ))
    gaps.sort(key=lambda gap: (gap.market_cap is None, -(gap.market_cap or 0.0), gap.code))
    return gaps


def database_path(arg: str) -> Path | None:
    if arg:
        return Path(arg)
    if os.environ.get("PROD_RO_DB"):
        return Path(os.environ["PROD_RO_DB"])
    return sqlite_path_from_url(resolve_database_url())


def run(path: Path, *, config: Path = DEFAULT_CONFIG, log=print) -> list[Gap]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=60)
    try:
        conn.execute("PRAGMA query_only=ON")
        gaps = census(conn, config)
    finally:
        conn.close()
    log("\t".join(COLUMNS))
    for gap in gaps:
        log(_line(gap))
    log(_summary(gaps))
    return gaps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_DESCRIPTION)
    parser.add_argument("--db", default="", help="stock.db（既定は PROD_RO_DB、無ければ DATABASE_URL）")
    args = parser.parse_args(argv)
    db = database_path(args.db)
    if db is None or not db.is_file():
        print(f"db が無い: {db}")
        return 2
    run(db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
