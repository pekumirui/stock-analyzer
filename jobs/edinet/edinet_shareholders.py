from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import SessionLocal
from app.edinet.shareholders import fill_missing
from app.xbrl.shareholders import rebuild_shareholders, refresh_versions


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true",
                    help="parsed の EDINET filing から大株主・所有者別を作り直す")
    ap.add_argument("--refresh-only", action="store_true",
                    help="ダウンロードせず、訂正・取下げ・最新だけ付け直す")
    ap.add_argument("--fill-missing", action="store_true",
                    help="大株主が未収録の有報・半期報・2Q の四半期報告書に、手元の ZIP から大株主の行だけを足す。"
                         "ほかの行は変えない。止めても同じコマンドで続きから")
    ap.add_argument("--code", help="stocks.code 5 桁")
    args = ap.parse_args()

    if args.rebuild + args.refresh_only + args.fill_missing == 0:
        ap.error("--rebuild・--refresh-only・--fill-missing のどれかを指定する")
    if args.fill_missing and (args.rebuild or args.refresh_only):
        ap.error("--fill-missing はほかと一緒に指定できない")

    db = SessionLocal()
    try:
        if args.fill_missing:
            counts = fill_missing(db, code=args.code)
            print(f"edinet shareholders fill done {counts}")
            return 0 if counts["errors"] == 0 else 1
        if args.refresh_only and not args.rebuild:
            print(f"edinet shareholders refreshed={refresh_versions(db)}")
            return 0
        stats = rebuild_shareholders(db, code=args.code)
        print(f"edinet shareholders {stats}")
        return 0 if stats.get("errors", 0) == 0 else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
