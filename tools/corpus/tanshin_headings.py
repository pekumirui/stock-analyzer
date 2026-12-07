from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.corpus import tanshin_sections as ts

MAX_CHARS = 60


def default_corpus() -> Path:
    if "PROD_RO_DB" in os.environ:
        return Path(os.environ["PROD_RO_DB"]).parent / "data" / "corpus" / "corpus.db"
    from app.corpus import default_path

    return default_path()


def role(key: str) -> str:
    if key in ts.HEADINGS:
        return ts.HEADINGS[key]
    if key in ts.TOP_LEVEL_HEADINGS:
        return f"{ts.TOP_LEVEL_HEADINGS[key]}(top)"
    if key in ts.STATEMENTS:
        return "statement"
    if key in ts.NOTE_HEADINGS:
        return "note"
    if key in ts.CONTENTS:
        return "contents"
    return "-"


def count(rows) -> tuple[Counter, int]:
    docs: Counter = Counter()
    seen: set[str] = set()
    current = None
    n = 0
    for doc_id, body in rows:
        if doc_id != current:
            docs.update(seen)
            seen, current, n = set(), doc_id, n + 1
        for line in body.split("\n"):
            key = ts.heading_key(line)
            if key and key != ts.compact(line) and len(line) <= MAX_CHARS and ts.PROSE not in line:
                seen.add(key)
    docs.update(seen)
    return docs, n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="corpus.db の短信で見出しらしい行を書類の数で数え、tanshin_sections の対応と並べる（KAB-724）")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db（prod-run では本番のもの）")
    ap.add_argument("--min-docs", type=int, default=20, help="この通数以上の見出しだけ出す")
    ap.add_argument("--unmapped", action="store_true", help="どの一覧にも無い見出しだけ出す")
    args = ap.parse_args(argv)
    path = args.corpus or default_corpus()
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    rows = con.execute("SELECT doc_id, text FROM latest_sections WHERE source = 'tdnet' ORDER BY doc_id, id")
    docs, n = count(rows)
    print(f"書類 {n} 通")
    for key, c in docs.most_common():
        if c < args.min_docs:
            break
        if args.unmapped and role(key) != "-":
            continue
        print(f"{c}\t{role(key)}\t{key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
