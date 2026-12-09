from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config
from app.db import SessionLocal
from app.fred import FredClient, ingest, load_registry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="FRED のマクロ指標を版（ALFRED）ごとに fred_observations へ取り込む")
    ap.add_argument("--backfill", action="store_true", help="全期間の版を取り直す（UPSERT・冪等）")
    ap.add_argument("--series", nargs="+", metavar="ID", help="config/macro/fred_series.json の ID。省略で全部")
    args = ap.parse_args(argv)

    registry = [e["id"] for e in load_registry()]
    unknown = sorted(set(args.series or ()) - set(registry))
    if unknown:
        ap.error(f"config/macro/fred_series.json に無い系列: {', '.join(unknown)}")
    if not config.FRED_API_KEY:
        print("FRED_API_KEY が無いので FRED の取込は使えない。何もしない")
        return 0
    series_ids = args.series or registry
    print(f"fred ingest {len(series_ids)} 系列 {'backfill' if args.backfill else '差分'}")
    db = SessionLocal()
    try:
        with FredClient(config.FRED_API_KEY) as client:
            failed = ingest(db, client, series_ids, backfill=args.backfill)
    finally:
        db.close()
    if failed:
        print(f"fred 失敗 {len(failed)} 系列: {', '.join(failed)}")
        return 1
    print("fred done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
