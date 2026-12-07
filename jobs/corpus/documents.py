from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import corpus
from app.corpus import documents
from app.db import SessionLocal


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="corpus.db に入れ済みの書類の期・訂正フラグを stock.db から documents 表に埋める（KAB-723）")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    engine = corpus.open_engine(args.corpus)
    db = SessionLocal()
    try:
        counts = documents.backfill(db, engine)
    finally:
        db.close()
    summary = " ".join(f"{k}={v}" for k, v in counts.items())
    print(f"完了 {summary} {corpus.sizes(engine)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
