#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import corpus
from app.share_paths import share_path

DESCRIPTION = """corpus.db の timely の 18 桁の doc_id（TDnet の PDF 名 1401… と ZIP 名 0812…）を末尾 14 桁の開示番号に書き換え、
data/timely の 18 桁の名前の PDF を 14 桁の名前にする 1 回だけの移行（KAB-842）。既定は数えるだけで、--apply で書く。

sections は書き換えを止めてある（トリガー）が、ここでは doc_id だけを変える。行の id と本文は変えないので、
全文検索の索引 sections_fts（rowid と本文だけを持つ）はそのまま正しい。同じ開示が 14 桁でも入っていると
書類ごとの最新版の規則が崩れるので、1 件でもあれば何も書かずに止める。何度流しても同じ結果。

  python tools/corpus/timely_doc_ids.py
  deploy/cron-run.sh tools/corpus/timely_doc_ids.py --apply
"""

TABLES = ("sections", "extractions", "documents")
UPDATE_TRIGGER = next(d for d in corpus.FTS_DDL if "sections_append_only_update" in d)


def _long(a: str = "") -> str:
    return f"{a}source = 'timely' AND length({a}doc_id) = 18 AND substr({a}doc_id, 5) NOT GLOB '*[^0-9]*'"


@dataclass
class Plan:
    rows: dict[str, int] = field(default_factory=dict)
    prefixes: Counter = field(default_factory=Counter)
    collisions: dict[str, int] = field(default_factory=dict)
    odd: int = 0

    def lines(self) -> list[str]:
        return [
            "corpus " + " ".join(f"{t}={n}" for t, n in self.rows.items())
            + " prefixes=" + ",".join(f"{p}:{n}" for p, n in sorted(self.prefixes.items())),
            "collisions " + " ".join(f"{t}={n}" for t, n in self.collisions.items()),
            f"odd_doc_ids={self.odd}",
        ]


def plan(con: sqlite3.Connection) -> Plan:
    out = Plan()
    for table in TABLES:
        out.rows[table] = con.execute(f"SELECT count(*) FROM {table} WHERE {_long()}").fetchone()[0]  # nosec B608
        out.collisions[table] = con.execute(
            f"SELECT count(*) FROM {table} a WHERE {_long('a.')} AND EXISTS ("  # nosec B608
            f"SELECT 1 FROM {table} b WHERE b.source = 'timely' AND b.doc_id = substr(a.doc_id, 5))"
        ).fetchone()[0]
    out.prefixes.update(dict(con.execute(
        f"SELECT substr(doc_id, 1, 4), count(*) FROM extractions WHERE {_long()} GROUP BY 1")))  # nosec B608
    out.odd = con.execute(
        "SELECT count(*) FROM extractions WHERE source = 'timely' "  # nosec B608
        f"AND NOT (length(doc_id) = 14 AND doc_id NOT GLOB '*[^0-9]*') AND NOT ({_long()})"
    ).fetchone()[0]
    return out


def migrate(con: sqlite3.Connection) -> dict[str, int]:
    con.isolation_level = None
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("DROP TRIGGER IF EXISTS sections_append_only_update")
        changed = {t: con.execute(f"UPDATE {t} SET doc_id = substr(doc_id, 5) WHERE {_long()}").rowcount  # nosec B608
                   for t in TABLES}
        con.execute(UPDATE_TRIGGER)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return changed


@dataclass
class Pdfs:
    renamed: int = 0
    same: int = 0
    differ: list[Path] = field(default_factory=list)

    def line(self) -> str:
        return f"pdfs rename={self.renamed} duplicate_same={self.same} duplicate_differ={len(self.differ)}"


def pdfs(dest: Path, *, apply: bool) -> Pdfs:
    out = Pdfs()
    for path in sorted(dest.glob("*/*.pdf")):
        if len(path.stem) != 18 or not path.stem[4:].isdigit():
            continue
        target = path.with_name(f"{path.stem[4:]}.pdf")
        if not target.exists():
            out.renamed += 1
            if apply:
                path.rename(target)
        elif target.read_bytes() == path.read_bytes():
            out.same += 1
            if apply:
                path.unlink()
        else:
            out.differ.append(path)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--apply", action="store_true", help="書き換える。無ければ数えるだけ")
    args = ap.parse_args(argv)
    path = args.corpus or corpus.default_path()
    dest = args.dest or share_path("timely")
    if args.apply:
        corpus.open_engine(path).dispose()
    con = sqlite3.connect(f"file:{path}" if args.apply else f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        found = plan(con)
        for line in found.lines():
            print(line, flush=True)
        if any(found.collisions.values()) or found.odd:
            print("timely_doc_ids stopped=collision 同じ開示が 14 桁でも入っているか、読めない doc_id がある。何も書かない", flush=True)
            return 1
        started = time.monotonic()
        changed = migrate(con) if args.apply else {}
        elapsed = time.monotonic() - started
    finally:
        con.close()
    moved = pdfs(dest, apply=args.apply)
    print(moved.line(), flush=True)
    for p in moved.differ:
        print(f"differ {p} と {p.with_name(p.stem[4:] + '.pdf').name} の中身が違う。どちらも残す", flush=True)
    print(" ".join([f"timely_doc_ids apply={args.apply}", *(f"{t}={n}" for t, n in changed.items()),
                    f"seconds={elapsed:.1f}"]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
