#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx

from app import config, irbank_api
from app.corpus import timely, timely_list
from app.db import SessionLocal, run_sqlite_write
from app.share_paths import share_path
from app.xbrl import disclosures as tdnet_disclosures
from jobs._r2common import fail_if_mount_down, jst_today

DESCRIPTION = """tdnet_disclosures に IRBANK の一覧（origin=irbank）がまだ無い銘柄の過去の適時開示一覧を、IRBANK の API から取って stock.db に保存する（KAB-1026）。

2026-11-16 以降は jobs/xbrl/tdnet_list.py（TDnet 公式）が全社の一覧を取る。このジョブはそれより前の抜けを埋めるため、cron が 1 日 1 回流す。left=0 になったら cron から外す。
一覧だけを取り、PDF の取得や corpus.db への投入は行わない（PDF は jobs/corpus/timely_pdf_irbank.py、corpus 投入は jobs/corpus/timely.py が担う）。
1 社の全ページを取り終えてから tdnet_disclosures へ upsert するので、途中で止まっても銘柄単位で整合を保つ。
対象期間に TDnet 開示が 0 件（または 404）だった社は data/timely/irbank_list_empty.json に残して次から飛ばす。
続けて 5 社失敗したら鍵か API の側の問題とみて止まる（終了コード 1）。
1 日の上限・--limit・--min-remaining で止まるときは終了コード 0。鍵は環境変数 IRBANK_API_KEY。

  python jobs/corpus/timely_list_irbank.py --since 2021-08-01 --until 2026-11-20 --dry-run
  deploy/cron-run.sh jobs/corpus/timely_list_irbank.py --since 2021-08-01 --until 2026-11-20 --limit 2110 --min-remaining 1890

最後の 1 行: timely_list_irbank stopped=<done|limit|min_remaining|daily_limit|failed_in_a_row> listed=… done=… empty=… rows=… changed=… requests=… failed=… left=<残社数> last=<code> remaining=<日次残枠>
"""

EMPTY = "irbank_list_empty.json"


def requester(client: httpx.Client, sleep: float):
    def get(url: str, params: dict | None = None) -> httpx.Response:
        time.sleep(sleep)
        return irbank_api.get(client, url, params)

    return get


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=date.fromisoformat, required=True, help="この日（YYYY-MM-DD）以降に公表された開示だけ")
    ap.add_argument("--until", type=date.fromisoformat, default=None, help="この日（YYYY-MM-DD）までに公表された開示だけ。既定は今日（JST）")
    ap.add_argument("--limit", type=int, default=0, help="この実行で使う API 請求回数の上限。0 で上限まで")
    ap.add_argument("--min-remaining", type=int, default=0, help="日次残枠がこの回数以下になったら次の社へ進まず止まる。0 で無効")
    ap.add_argument("--sleep", type=float, default=1.1, help="請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1")
    ap.add_argument("--retry-empty", action="store_true", help="0 件だった社の記録を捨てて、もう一度取りにいく")
    ap.add_argument("--dest", type=Path, default=None, help="0 件記録 JSON の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="対象の社数を数えるだけ。IRBANK に求めず DB にも書かない")
    args = ap.parse_args(argv)
    if args.limit < 0 or args.min_remaining < 0 or args.sleep < 0:
        ap.error("--limit・--min-remaining・--sleep は 0 以上")
    until = args.until or jst_today()
    if until < args.since:
        ap.error("--until は --since 以降")
    if not args.dry_run and not config.IRBANK_API_KEY:
        print("IRBANK_API_KEY が無いので IRBANK の API は使えない。何もしない", flush=True)
        return 2
    dest = args.dest or share_path("timely")
    rc = fail_if_mount_down("timely_list_irbank", dest, require_existing=False)
    if rc is not None:
        return rc
    path = dest / EMPTY
    empty = json.loads(path.read_text()) if path.is_file() and not args.retry_empty else {}
    with SessionLocal() as db:
        todo = timely_list.pending_issuers(db, empty)
    if args.dry_run:
        print(f"timely_list_irbank dry-run listed={len(todo)} empty={len(empty)}", flush=True)
        return 0

    def store(rows: list[tdnet_disclosures.Disclosure]) -> int:
        with SessionLocal() as db:
            return run_sqlite_write(db, partial(tdnet_disclosures.store, db, rows))

    try:
        with irbank_api.client() as client:
            counts = timely_list.fetch_all(
                todo, requester(client, args.sleep), store, args.since, until, empty,
                limit=args.limit, min_remaining=args.min_remaining,
                log=lambda s: print(s, flush=True),
            )
    finally:
        timely.save(path, json.dumps(empty, ensure_ascii=False, indent=0, sort_keys=True).encode())
    print(f"timely_list_irbank {counts.line(len(todo))}", flush=True)
    return 1 if counts.stopped == "failed_in_a_row" else 0


if __name__ == "__main__":
    raise SystemExit(main())
