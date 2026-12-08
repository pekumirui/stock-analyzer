#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.market.briefing_store import SOURCE_HOMEPAGE
from app.market.briefing_visible import TANSHIN_SQL, choose, far_floor, load_exceptions, parse_times
from app.point_in_time import SQL_STAMP, readable_on
from jobs._r2common import resolve_database_url, sqlite_path_from_url

SHIFTS = (
    ("earlier", None),
    ("same", timedelta(0)),
    ("later<=1h", timedelta(hours=1)),
    ("later<=1d", timedelta(days=1)),
    ("later<=8d", timedelta(days=8)),
    ("later>8d", None),
)


@dataclass(frozen=True)
class Change:
    document_id: str
    code: str
    pubdate: str
    old: str
    new: str
    rule: str
    title: str
    far: bool = False
    excepted: bool = False


def shift_label(old: datetime, new: datetime) -> str:
    if new < old:
        return "earlier"
    delta = new - old
    for label, limit in SHIFTS[1:-1]:
        if delta <= limit:
            return label
    return "later>8d"


def plan(conn: sqlite3.Connection, exceptions: frozenset[tuple[str, str]] = frozenset()) -> tuple[list[Change], int]:
    times: dict[str, list[datetime]] = {}
    out: list[Change] = []
    rows = conn.execute(
        "SELECT document_id, code, pubdate, saved_at, title FROM briefing_documents "
        "WHERE source = ? AND status = 'saved' ORDER BY code, pubdate, document_id",
        (SOURCE_HOMEPAGE,),
    ).fetchall()
    for document_id, code, pubdate, saved_at, title in rows:
        old = readable_on(pubdate.strip().replace("T", " ")[:19])
        if code not in times:
            times[code] = parse_times(conn.execute(TANSHIN_SQL, {"code": code}).fetchall())
        excepted = (document_id, pubdate) in exceptions
        new, rule = choose(pubdate, datetime.fromisoformat(saved_at), times[code], floor=not excepted)
        out.append(Change(
            document_id, code, pubdate, old.strftime(SQL_STAMP), new.strftime(SQL_STAMP), rule, title,
            far=far_floor(pubdate, new, rule), excepted=excepted,
        ))
    others = conn.execute("SELECT count(*) FROM briefing_documents WHERE source != ?", (SOURCE_HOMEPAGE,)).fetchone()[0]
    return out, others


def apply(conn: sqlite3.Connection, changes: list[Change]) -> None:
    have = {row[1] for row in conn.execute("PRAGMA table_info(briefing_documents)")}
    with conn:
        if "visible_at" not in have:
            conn.execute("ALTER TABLE briefing_documents ADD COLUMN visible_at VARCHAR(19)")
        for c in changes:
            cur = conn.execute(
                "UPDATE briefing_documents SET visible_at = ? WHERE source = ? AND document_id = ?",
                (c.new, SOURCE_HOMEPAGE, c.document_id),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f"{c.document_id}: {cur.rowcount} rows changed")


def run(
    path: Path, *, dry_run: bool, verbose: bool = False, log=print,
    exceptions: frozenset[tuple[str, str]] | None = None,
) -> list[Change]:
    listed = load_exceptions() if exceptions is None else exceptions
    uri = f"file:{path}?mode=ro" if dry_run else f"file:{path}"
    conn = sqlite3.connect(uri, uri=True, timeout=60)
    try:
        changes, others = plan(conn, listed)
        rules = Counter(c.rule for c in changes)
        shifts = Counter(shift_label(datetime.fromisoformat(c.old), datetime.fromisoformat(c.new)) for c in changes)
        for c in changes:
            label = shift_label(datetime.fromisoformat(c.old), datetime.fromisoformat(c.new))
            if verbose or label in ("earlier", "later>8d") or c.far or c.excepted:
                tags = " far_floor" * c.far + " excepted" * c.excepted
                log(f"{label}{tags} {c.rule} {c.code} {c.document_id} {c.pubdate} -> {c.new} {c.title}")
        matched = {(c.document_id, c.pubdate) for c in changes if c.excepted}
        for doc_id, pubdate in sorted(listed - matched):
            log(f"exception_unmatched {doc_id} {pubdate}")
        if not dry_run:
            apply(conn, changes)
    finally:
        conn.close()
    head = "visible_at dry_run" if dry_run else "visible_at"
    log(f"{head}: homepage={len(changes)} other_sources_untouched={others}")
    log(f"far_floor={sum(c.far for c in changes)} excepted={len(matched)} exception_unmatched={len(listed - matched)}")
    log("rule " + " ".join(f"{k}={rules[k]}" for k in ("seen", "tanshin", "file")))
    log("shift " + " ".join(f"{label}={shifts[label]}" for label, _ in SHIFTS))
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="会社のページから取った説明資料に visible_at を入れる（KAB-746）")
    parser.add_argument("--db", default="", help="stock.db（既定は PROD_RO_DB、無ければ DATABASE_URL）")
    parser.add_argument("--apply", action="store_true", help="書く。付けなければ件数と大きく動く行を出すだけ")
    parser.add_argument("--verbose", action="store_true", help="全行を出す")
    args = parser.parse_args(argv)
    if args.db:
        db = Path(args.db)
    elif os.environ.get("PROD_RO_DB"):
        db = Path(os.environ["PROD_RO_DB"])
    else:
        db = sqlite_path_from_url(resolve_database_url())
    if not db.is_file():
        print(f"missing {db}")
        return 2
    run(db, dry_run=not args.apply, verbose=args.verbose)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
