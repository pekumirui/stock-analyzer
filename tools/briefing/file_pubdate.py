#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.market.briefing_store import SOURCE_HOMEPAGE
from app.market.briefing_visible import TANSHIN_SQL, choose, file_pubdate, load_exceptions, parse_times
from app.point_in_time import SQL_STAMP
from app.share_paths import share_path
from jobs._r2common import resolve_database_url, sqlite_path_from_url
from jobs.market.homepage_briefing import pdf_date
from tools.briefing.visible_at import SHIFTS, shift_label


@dataclass(frozen=True)
class Change:
    document_id: str
    code: str
    pubdate: str
    new_pubdate: str
    visible_at: str
    new_visible_at: str
    title: str


def plan(
    conn: sqlite3.Connection, files: Path, exceptions: frozenset[tuple[str, str]],
) -> tuple[list[Change], Counter]:
    seen: Counter = Counter()
    times: dict[str, list[datetime]] = {}
    out: list[Change] = []
    rows = conn.execute(
        "SELECT document_id, code, pubdate, visible_at, saved_at, rel_path, storage, title FROM briefing_documents "
        "WHERE source = ? AND status = 'saved' ORDER BY code, pubdate, document_id",
        (SOURCE_HOMEPAGE,),
    ).fetchall()
    for document_id, code, pubdate, visible_at, saved_at, rel_path, storage, title in rows:
        seen["rows"] += 1
        path = files / rel_path
        if storage != "local" or not path.is_file():
            seen["unread"] += 1
            continue
        saved = datetime.fromisoformat(saved_at).replace(microsecond=0)
        new_pubdate = file_pubdate(pubdate, pdf_date(path.read_bytes()), saved)
        if new_pubdate == pubdate:
            continue
        if (document_id, pubdate) in exceptions:
            seen["exception_pubdate_changed"] += 1
        if code not in times:
            times[code] = parse_times(conn.execute(TANSHIN_SQL, {"code": code}).fetchall())
        floor = (document_id, new_pubdate) not in exceptions
        new_visible = choose(new_pubdate, saved, times[code], floor=floor)[0].strftime(SQL_STAMP)
        if visible_at and new_visible < visible_at:
            raise RuntimeError(f"{document_id}: visible_at would move earlier {visible_at} -> {new_visible}")
        out.append(Change(document_id, code, pubdate, new_pubdate, visible_at or "", new_visible, title))
    return out, seen


def apply(conn: sqlite3.Connection, changes: list[Change]) -> None:
    with conn:
        for c in changes:
            cur = conn.execute(
                "UPDATE briefing_documents SET pubdate = ?, visible_at = ? "
                "WHERE source = ? AND document_id = ? AND pubdate = ?",
                (c.new_pubdate, c.new_visible_at, SOURCE_HOMEPAGE, c.document_id, c.pubdate),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f"{c.document_id}: {cur.rowcount} rows changed")


def run(path: Path, files: Path, *, dry_run: bool, verbose: bool = False, log=print) -> list[Change]:
    uri = f"file:{path}?mode=ro" if dry_run else f"file:{path}"
    conn = sqlite3.connect(uri, uri=True, timeout=60)
    try:
        changes, seen = plan(conn, files, load_exceptions())
        shifts = Counter(
            shift_label(datetime.fromisoformat(c.visible_at), datetime.fromisoformat(c.new_visible_at))
            for c in changes if c.visible_at
        )
        for c in changes:
            if verbose or c.new_visible_at != c.visible_at:
                log(f"{c.code} {c.document_id} pubdate {c.pubdate} -> {c.new_pubdate} "
                    f"visible_at {c.visible_at} -> {c.new_visible_at} {c.title[:60]}")
        if not dry_run:
            apply(conn, changes)
    finally:
        conn.close()
    head = "file_pubdate dry_run" if dry_run else "file_pubdate"
    moved = sum(c.new_visible_at != c.visible_at for c in changes)
    log(f"{head}: homepage={seen['rows']} unread={seen['unread']} pubdate_changed={len(changes)} "
        f"visible_moved={moved} exception_pubdate_changed={seen['exception_pubdate_changed']}")
    log("shift " + " ".join(f"{label}={shifts[label]}" for label, _ in SHIFTS))
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="会社のページの説明資料の pubdate を、PDF の中の日時が遅ければそれに直す（KAB-816）",
    )
    parser.add_argument("--db", default="", help="stock.db（既定は PROD_RO_DB、無ければ DATABASE_URL）")
    parser.add_argument("--files", default="", help="data/briefing（既定は共有データの置き場）")
    parser.add_argument("--apply", action="store_true", help="書く。付けなければ件数と動く行を出すだけ")
    parser.add_argument("--verbose", action="store_true", help="pubdate だけ動く行も出す")
    args = parser.parse_args(argv)
    if args.db:
        db = Path(args.db)
    elif os.environ.get("PROD_RO_DB"):
        db = Path(os.environ["PROD_RO_DB"])
    else:
        db = sqlite_path_from_url(resolve_database_url())
    if args.files:
        files = Path(args.files)
    elif os.environ.get("PROD_RO_DB"):
        files = Path(os.environ["PROD_RO_DB"]).parent / "data" / "briefing"
    else:
        files = share_path("briefing")
    if not db.is_file():
        print(f"missing {db}")
        return 2
    run(db, files, dry_run=not args.apply, verbose=args.verbose)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
