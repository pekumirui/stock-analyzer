#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import corpus, transcripts
from app.db import SessionLocal
from app.share_paths import share_path
from app.transcripts import logmi
from jobs.corpus.logmi import crawl

DESCRIPTION = """ログミーファイナンスの説明会の書き起こしの過去分を取る（KAB-846）。cron に入れず手で流す。

タグ（既定は 決算説明会 と 個人投資家向け説明会）ごとに検索の --page ページ目から読み、一覧の日付が --since
（既定 2020-01-01）より前の記事だけのページで止める。台帳（stock.db の transcripts）にある記事は取らないので、
止まったら同じコマンドを流し直せば続きから進む。請求の間隔は --sleep 秒（2 秒より短くしない）。
鍵は LOGMI_EMAIL と LOGMI_PASSWORD。毎日の分は jobs/corpus/logmi.py（cron）。

--from-raw は data/logmi の原本から stock.db の台帳と corpus.db を作り直す。ネットワークを使わない。

  deploy/cron-run.sh tools/logmi/backfill.py
  deploy/cron-run.sh tools/logmi/backfill.py --tag 個人投資家向け説明会 --page 40
  python tools/logmi/backfill.py --from-raw

最後の 1 行: logmi_backfill done pages=… listed=… ok=… truncated=… no_code=… failed=…
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", action="append", choices=logmi.TAGS, default=None, help="既定は両方")
    ap.add_argument("--since", type=date.fromisoformat, default=logmi.SINCE, help="この日（JST）以降に公開された記事")
    ap.add_argument("--page", type=int, default=1, help="読み始める検索ページ")
    ap.add_argument("--pages", type=int, default=None, help="タグごとに読むページの上限。既定は --since まで")
    ap.add_argument("--sleep", type=float, default=logmi.INTERVAL_SEC, help="請求の間隔（秒）。2 以上")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="原本の置き場。既定は data/logmi")
    ap.add_argument("--from-raw", action="store_true", help="原本から台帳と corpus.db を作り直す。ネットワークを使わない")
    args = ap.parse_args(argv)
    if args.page < 1 or (args.pages is not None and args.pages < 1):
        ap.error("--page と --pages は 1 以上")
    if args.sleep < logmi.INTERVAL_SEC:
        ap.error(f"--sleep は {logmi.INTERVAL_SEC} 以上")
    if args.from_raw:
        return rebuild(args.corpus, args.dest)

    def walk(run: logmi.Run) -> None:
        for tag in args.tag or logmi.TAGS:
            run.walk(tag, start=args.page, stop_when_known=False, since=args.since, max_pages=args.pages)

    return crawl("logmi_backfill", walk, corpus_path=args.corpus, dest=args.dest, interval=args.sleep)


def rebuild(corpus_path: Path | None, dest: Path | None) -> int:
    engine = corpus.open_engine(corpus_path)
    db = SessionLocal()
    try:
        counts = transcripts.rebuild(db, engine, dest or share_path("logmi"), logmi.parse)
    finally:
        db.close()
    print("logmi_backfill rebuilt " + " ".join(f"{k.value}={v}" for k, v in counts.items()), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
