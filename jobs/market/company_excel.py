from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.db import SessionLocal
from app.market.company_excel import CompanyExcelClient, code5, ingest, load_issuers, revisit_visible
from app.share_paths import share_path
from jobs._r2common import MountDisconnected, check_mount


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="会社が IR ページに置く Excel（Dataset・ファクトブックなど）を取り、中身が変わったら原本を残して版を company_excel_versions に足す。"
                    "取ったことの無い URL だけを取り、取ったことのある URL は間隔をあけて取り直す",
    )
    ap.add_argument("--only", help="この銘柄だけ（4〜5 字のコード）")
    ap.add_argument("--pending", type=int, metavar="DAYS",
                    help="この日数のうちに短信が出た銘柄だけ見る。取ったことのある URL は 20 時間に 1 回だけ取り直す（毎時用）。"
                         "省くと全銘柄を見て、取ったことのある URL は 6 日に 1 回だけ取り直す（週 1 回用）")
    ap.add_argument("--revisit-visible", action="store_true",
                    help="取り込んだ時刻を見える時刻にした版に、一覧のリンクの文字と URL の年月から掲載日を当て直す（取り直さない）。"
                         "--apply が無ければ変わる版を出すだけ")
    ap.add_argument("--apply", action="store_true", help="--revisit-visible の結果を DB に書く")
    args = ap.parse_args(argv)

    dest = share_path("company_excel")
    try:
        check_mount(dest, require_existing=False)
    except MountDisconnected as exc:
        print(f"company_excel: {exc}")
        return 1
    db = SessionLocal()
    try:
        with CompanyExcelClient() as client:
            issuers = [i for i in load_issuers() if not args.only or i.code == code5(args.only)]
            if args.revisit_visible:
                failed = revisit_visible(db, client, issuers, apply=args.apply)
            else:
                failed = ingest(db, client, issuers, dest, pending_days=args.pending)
    finally:
        db.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
