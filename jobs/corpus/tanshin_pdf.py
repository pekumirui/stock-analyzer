from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import corpus
from app.corpus import Source, tanshin_pdf
from app.db import SessionLocal

PROGRESS = 1000


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="ZIP の無い過去の短信 PDF（tdnet_pdf_documents）の添付資料を文章にし、見出しで章に分けて corpus.db に入れる（KAB-722、KAB-724）")
    ap.add_argument("--since", type=date.fromisoformat, help="この日（YYYY-MM-DD）以降に出た短信だけ")
    ap.add_argument("--limit", type=int, default=0, help="読む書類の数。新しい順。0 で全部")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    args = ap.parse_args(argv)
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    engine = corpus.open_engine(args.corpus)
    done = corpus.extracted(engine, Source.TDNET, tanshin_pdf.EXTRACTOR)
    db = SessionLocal()
    added = docs = 0
    try:
        for filing in tanshin_pdf.pending(db, done, since=args.since, limit=args.limit):
            added += corpus.add(engine, tanshin_pdf.document(db, filing))
            docs += 1
            if docs % PROGRESS == 0:
                print(f"途中 docs={docs} sections={added}", flush=True)
    finally:
        db.close()
    print(f"完了 docs={docs} sections={added} extractor={tanshin_pdf.EXTRACTOR} {corpus.sizes(engine)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
