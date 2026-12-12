from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import corpus
from app.corpus import timely
from app.db import SessionLocal

PROGRESS = 1000
SOURCES = (
    ("html", timely.html_notices, timely.html_document),
    ("zip", timely.zip_notices, timely.zip_document),
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="stock.db にある原文（tdnet_pdf_documents の HTML と、本文が summary だけの TDnet の ZIP）から、題名が timely.kinds に当たるか種類が業績予想・配当予想の修正の開示を corpus.db の timely に入れる（KAB-785・KAB-787）")
    ap.add_argument("--limit", type=int, default=0, help="入れる書類の数。原文の種類ごとに古い順。0 で全部")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dry-run", action="store_true", help="対象を数えるだけ。corpus.db に書かない")
    args = ap.parse_args(argv)
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    engine = corpus.open_engine(args.corpus)
    done = timely.ingested(engine)
    db = SessionLocal()
    try:
        for name, notices, document in SOURCES:
            docs = sections = 0
            for notice, found in notices(db, done):
                if args.limit and docs >= args.limit:
                    break
                docs += 1
                done.add(timely.disclosure_no(notice.pdf_id))
                if not args.dry_run:
                    sections += corpus.add(engine, document(db, notice, found))
                if docs % PROGRESS == 0:
                    print(f"途中 {name} docs={docs} sections={sections}", flush=True)
            print(f"完了 {name} docs={docs} sections={sections} dry_run={args.dry_run}", flush=True)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
