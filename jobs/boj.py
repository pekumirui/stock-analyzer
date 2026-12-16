from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.boj import DEFAULT_START_YEAR, BojClient, ingest, load_registry
from app.db import SessionLocal


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="日本銀行の時系列統計データ検索サイト API からマクロ指標を boj_observations へ取り込む")
    ap.add_argument("--backfill", action="store_true", help="開始年以降をすべて取り直す（UPSERT・冪等）")
    ap.add_argument("--since", type=int, default=DEFAULT_START_YEAR, metavar="YEAR", help=f"取り込み開始年（既定 {DEFAULT_START_YEAR}）")
    ap.add_argument("--series", nargs="+", metavar="ID", help="config/macro/boj_series.json の ID。省略で全部")
    args = ap.parse_args(argv)

    registry = load_registry()
    by_id = {e["id"]: e for e in registry}
    unknown = sorted(set(args.series or ()) - set(by_id))
    if unknown:
        ap.error(f"config/macro/boj_series.json に無い系列: {', '.join(unknown)}")
    entries = [by_id[i] for i in args.series] if args.series else registry
    print(f"boj ingest {len(entries)} 系列 {'backfill' if args.backfill else '差分'} (since {args.since})")
    db = SessionLocal()
    try:
        with BojClient() as client:
            failed = ingest(db, client, entries, backfill=args.backfill, since_year=args.since)
    finally:
        db.close()
    if failed:
        print(f"boj 失敗 {len(failed)} 系列: {', '.join(failed)}")
        return 1
    print("boj done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
