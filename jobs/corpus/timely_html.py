from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import corpus
from app.corpus import timely
from app.db import SessionLocal

PROGRESS = 1000


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="tdnet_pdf_documents の HTML から、題名が timely.kinds に当たるか J-Quants の種類が業績予想・配当予想の修正の開示を corpus.db の timely に入れる（KAB-785）")
    ap.add_argument("--limit", type=int, default=0, help="入れる書類の数。古い順。0 で全部")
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
    docs = sections = 0
    try:
        for notice, found in timely.html_notices(db, done):
            if args.limit and docs >= args.limit:
                break
            docs += 1
            if not args.dry_run:
                sections += corpus.add(engine, timely.html_document(db, notice, found))
            if docs % PROGRESS == 0:
                print(f"途中 docs={docs} sections={sections}", flush=True)
    finally:
        db.close()
    print(f"完了 docs={docs} sections={sections} extractor={timely.HTML_EXTRACTOR} dry_run={args.dry_run}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
