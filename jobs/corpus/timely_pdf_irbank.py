#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx

from app import config, irbank_api
from app.corpus import JST, timely, timely_pdf
from app.db import SessionLocal
from app.share_paths import share_path
from jobs._r2common import date_window, fail_if_mount_down
from jobs.xbrl.tdnet_pdf_ingest import Missing, RateLimited, fetch_pdf

DESCRIPTION = """普通株の日本語の適時開示のうち、本文も PDF もまだ持っていないものの PDF を、種類で選ばずに IRBANK の API から取って data/timely に残す（KAB-895）。

毎日の分は jobs/corpus/timely_pdf.py が TDnet から取る。このジョブは過去分で、cron が 1 日 1 回流す（KAB-935）。left=0 になったら cron から外す。
開示の番号・題名・時刻は stock.db の tdnet_disclosures から読むので、IRBANK には PDF だけを求める。
対象は TDnet が消した開示（30 日より前）と、TDnet の PDF 名が無い開示。公表から 2 日たっていないものは取らない。
新しい順に取り、1 日の上限か --limit で止まる（終了コード 0）。同じコマンドをもう一度流すと続きから取る。
取れなかった開示は data/timely/irbank_misses.json に残し、次からは飛ばす。続けて 5 件失敗したら鍵か API の側の問題とみて止まり、
その 5 件は残さない（終了コード 1）。stock.db と corpus.db には書かない。鍵は環境変数 IRBANK_API_KEY。

  python jobs/corpus/timely_pdf_irbank.py --since 2024-12-22 --dry-run
  deploy/cron-run.sh jobs/corpus/timely_pdf_irbank.py --since 2024-12-22 --limit 3000

最後の 1 行: timely_pdf_irbank stopped=<done|limit|daily_limit|failed_in_a_row> listed=… saved=… missing=… failed=… left=<残り>
"""

MISSES = "irbank_misses.json"
TDNET_DAYS = 30
IRBANK_AFTER = timedelta(days=2)


def from_irbank(n: timely.Notice, now: datetime) -> bool:
    on_tdnet = n.pdf_name and n.published_at.date() >= date_window(TDNET_DAYS, now.date())[0]
    return not on_tdnet and n.published_at <= now - IRBANK_AFTER


def fetcher(client: httpx.Client, sleep: float):
    def fetch(n: timely.Notice) -> bytes | None:
        time.sleep(sleep)
        try:
            return fetch_pdf(client, n.no)
        except Missing:
            return None
        except RateLimited as exc:
            if isinstance(exc.__cause__, irbank_api.DailyLimit):
                raise timely.Stop("daily_limit") from exc
            raise

    return fetch


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=date.fromisoformat, required=True, help="この日（YYYY-MM-DD）以降に公表された開示だけ")
    ap.add_argument("--limit", type=int, default=0, help="この実行で求める PDF の数。1 日の上限をほかのツールに残すために使う。0 で上限まで")
    ap.add_argument("--sleep", type=float, default=1.1, help="請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1")
    ap.add_argument("--retry-misses", action="store_true", help="取れなかった開示の記録を捨てて、もう一度取りにいく")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="取る開示を数えるだけ。IRBANK に求めない")
    args = ap.parse_args(argv)
    if args.limit < 0 or args.sleep < 0:
        ap.error("--limit と --sleep は 0 以上")
    if not args.dry_run and not config.IRBANK_API_KEY:
        print("IRBANK_API_KEY が無いので IRBANK の API は使えない。何もしない", flush=True)
        return 2
    dest = args.dest or share_path("timely")
    rc = fail_if_mount_down("timely_pdf_irbank", dest, require_existing=False)
    if rc is not None:
        return rc
    path = dest / MISSES
    misses = json.loads(path.read_text()) if path.is_file() and not args.retry_misses else {}
    now = datetime.now(JST)
    with SessionLocal() as db:
        todo = [n for n in timely_pdf.unsaved(db, dest, args.since) if n.no not in misses and from_irbank(n, now)]
    if args.dry_run:
        print(f"timely_pdf_irbank dry-run listed={len(todo)} misses={len(misses)}", flush=True)
        return 0
    batch = todo[:args.limit or None]
    try:
        with irbank_api.client() as client:
            counts = timely_pdf.save_all(batch, fetcher(client, args.sleep), dest, misses,
                                         log=lambda s: print(s, flush=True))
    finally:
        timely.save(path, json.dumps(misses, ensure_ascii=False, indent=0, sort_keys=True).encode())
    if counts.stopped == "done" and len(batch) < len(todo):
        counts.stopped = "limit"
    print(f"timely_pdf_irbank {counts.line(len(todo))}", flush=True)
    return 1 if counts.stopped == "failed_in_a_row" else 0


if __name__ == "__main__":
    raise SystemExit(main())
