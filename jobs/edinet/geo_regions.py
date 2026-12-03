from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import SessionLocal
from app.edinet.geo_regions import backfill


def _code5(raw: str) -> str:
    code = raw.strip().upper()
    return code if len(code) == 5 else f"{code}0"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zips", type=Path, required=True,
                    help="EDINET の ZIP（<doc_id>_type1.zip）を置いたフォルダ。下の階層も読む。ダウンロードはしない")
    ap.add_argument("--codes", nargs="+", help="銘柄コード（4 桁か 5 桁）に限る")
    ap.add_argument("--dry-run", action="store_true", help="DB に書かず、状態の件数と不一致・失敗の一覧だけ出す")
    args = ap.parse_args(argv)
    if not args.zips.is_dir():
        ap.error(f"フォルダが無い: {args.zips}")
    db = SessionLocal()
    try:
        report = backfill(db, args.zips, codes={_code5(c) for c in args.codes or []} or None, dry_run=args.dry_run)
    finally:
        db.close()
    print(f"edinet geo zips={report.zips} matched={report.matched} dry_run={args.dry_run}")
    for (metric, status), n in sorted(report.statuses.items()):
        print(f"  {metric} {status} {n}")
    for doc_id, metric, status, reason in report.problems:
        print(f"  {status} doc_id={doc_id} metric={metric} reason={reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
