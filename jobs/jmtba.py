from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal
from app.jmtba import JmtbaClient, ingest, load_registry
from app.share_paths import share_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="日本工作機械工業会の受注統計（速報・確報の PDF）を号ごとに jmtba_values へ取り込む")
    ap.add_argument("--backfill", action="store_true",
                    help="一覧の全 PDF と、一覧に無い直近 24 か月の速報を読み直す（UPSERT・冪等）")
    args = ap.parse_args(argv)

    registry = load_registry()
    db = SessionLocal()
    try:
        with JmtbaClient() as client:
            failed = ingest(db, client, registry, backfill=args.backfill, archive_root=share_path("stats") / "jmtba")
    finally:
        db.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
