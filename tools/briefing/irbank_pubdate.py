#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.market.briefing_index import default_path as default_index_path
from jobs._r2common import resolve_database_url, sqlite_path_from_url
from tools.briefing.irbank_ingest import title_clock_pubdate

TARGETS = (("stock", "briefing_documents"), ("index", "documents"))


@dataclass(frozen=True)
class Fix:
    document_id: str
    code: str
    old: str
    new: str
    title: str


@dataclass(frozen=True)
class Plan:
    name: str
    table: str
    rows: int
    midnight: int
    fixes: list[Fix]

    def line(self) -> str:
        return (
            f"{self.name}: rows={self.rows} midnight={self.midnight} "
            f"fix={len(self.fixes)} keep={self.rows - len(self.fixes)}"
        )


def plan(conn: sqlite3.Connection, name: str, table: str) -> Plan:
    rows = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    midnight = conn.execute(
        f"SELECT document_id, code, pubdate, title FROM {table} "
        "WHERE source = 'irbank' AND pubdate LIKE '% 00:00:00' ORDER BY pubdate, document_id"
    ).fetchall()
    fixes = [
        Fix(document_id, code, pubdate, new, title)
        for document_id, code, pubdate, title in midnight
        if (new := title_clock_pubdate(pubdate, title)) != pubdate
    ]
    return Plan(name, table, rows, len(midnight), fixes)


def apply(conn: sqlite3.Connection, p: Plan) -> None:
    with conn:
        for fix in p.fixes:
            cur = conn.execute(
                f"UPDATE {p.table} SET pubdate = ? WHERE source = 'irbank' AND document_id = ? AND pubdate = ?",
                (fix.new, fix.document_id, fix.old),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f"{p.name} {fix.document_id}: {cur.rowcount} rows changed")


def run(paths: dict[str, Path | None], *, dry_run: bool, log=print) -> list[Plan]:
    plans: list[Plan] = []
    for name, table in TARGETS:
        path = paths.get(name)
        if path is None or not path.is_file():
            log(f"{name}: missing {path}")
            continue
        uri = f"file:{path}?mode=ro" if dry_run else f"file:{path}"
        conn = sqlite3.connect(uri, uri=True, timeout=60)
        try:
            p = plan(conn, name, table)
            for fix in p.fixes:
                log(f"fix {name} {fix.document_id} {fix.code} {fix.old} -> {fix.new} {fix.title}")
            if not dry_run:
                apply(conn, p)
        finally:
            conn.close()
        plans.append(p)
    head = "irbank_pubdate dry_run" if dry_run else "irbank_pubdate"
    log(" ".join([head, *(p.line() for p in plans)]))
    return plans


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IR BANK の 0 時の pubdate を題名の末尾の時刻に直す")
    parser.add_argument("--db", default="", help="stock.db（既定は DATABASE_URL）")
    parser.add_argument("--index", default="", help="briefings.db（既定は data/corpus/briefings.db）")
    parser.add_argument("--dry-run", action="store_true", help="直す行の一覧と件数だけ出し、書かない")
    args = parser.parse_args(argv)
    db = Path(args.db) if args.db else sqlite_path_from_url(resolve_database_url())
    index = Path(args.index) if args.index else default_index_path()
    plans = run({"stock": db, "index": index}, dry_run=args.dry_run)
    return 0 if plans else 2


if __name__ == "__main__":
    raise SystemExit(main())
