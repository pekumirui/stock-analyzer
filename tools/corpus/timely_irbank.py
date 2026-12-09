#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx

from app import corpus
from app.corpus import JST, timely
from app.db import SessionLocal
from app.share_paths import share_path
from jobs._r2common import fail_if_mount_down
from tools.briefing.irbank_ingest import (
    PDF_URL,
    USER_AGENT,
    Missing,
    RateLimited,
    code5,
    fetch_list,
    fetch_pdf_url,
    issuers,
    parse_ir_list,
)


DESCRIPTION = """TDnet が消した過去の適時開示（買収・借入・特別損益・固定資産の譲渡）を IR BANK から corpus.db に一度だけ入れる（KAB-749）。

毎日の分は jobs/corpus/timely.py（cron）が TDnet から取る。このツールは cron に入れない。
会社ごとの開示一覧 https://irbank.net/{4桁}/ir を読み、題名が app.corpus.timely.kinds に当たり、
公表が --since 以降の開示の PDF を取る。PDF は data/timely/<4桁>/<18桁>.pdf に残し、手元にあれば取りに行かない。
入れ済み（extractions）の開示は取らないので、何度流しても同じ結果。
429 / 503 で止める（終了コード 0）。続きは --from に最後の銘柄コードを渡す。

  python tools/corpus/timely_irbank.py --code 9828 --since 2025-01-01 --dry-run
  deploy/cron-run.sh tools/corpus/timely_irbank.py --all --since 2021-08-01 --sleep 1

最後の 1 行: timely_irbank stopped=<done|limit|rate_limited> companies=… last=<code> listed=… added=… done=… failed=…
"""


def notices(page: str, code: str, code4: str, since: date) -> list[timely.Notice]:
    out = []
    for d in parse_ir_list(page, code4):
        at = datetime.fromisoformat(d.pubdate).replace(tzinfo=JST)
        if at.date() >= since and timely.kinds(d.title):
            out.append(timely.Notice(d.document_id, code, d.title, at, PDF_URL.format(no=d.pdf_id)))
    return sorted(out, key=lambda n: (n.published_at, n.pdf_id))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--code", action="append", default=[], help="銘柄コード（4 桁か 5 桁）。複数可")
    ap.add_argument("--all", action="store_true", help="全銘柄（ETF・ファンドを除く）")
    ap.add_argument("--since", type=date.fromisoformat, required=True, help="この日（YYYY-MM-DD）以降に公表された開示だけ")
    ap.add_argument("--from", dest="start", default=None, help="この銘柄コードから（止まった続き）")
    ap.add_argument("--limit", type=int, default=0, help="この実行で見る社数。0 で全部")
    ap.add_argument("--sleep", type=float, default=1.0, help="IR BANK への請求間隔（秒）。既定 1")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="一覧だけ読む。PDF も corpus.db も読まない・書かない")
    args = ap.parse_args(argv)
    if bool(args.code) == args.all:
        ap.error("--code か --all のどちらか一方を指定してください")
    if args.limit < 0 or args.sleep < 0:
        ap.error("--limit と --sleep は 0 以上")
    codes = None if args.all else sorted({code5(c) for c in args.code})
    db = SessionLocal()
    try:
        todo, notes = issuers(db, codes, rescan=True)
    finally:
        db.close()
    for note in notes:
        print(note, flush=True)
    if args.start:
        todo = [i for i in todo if i.code >= code5(args.start)]
    if args.limit:
        todo = todo[:args.limit]
    dest = args.dest or share_path("timely")
    if not args.dry_run:
        rc = fail_if_mount_down("timely_irbank", dest, require_existing=False)
        if rc is not None:
            return rc
    engine = None if args.dry_run else corpus.open_engine(args.corpus)
    total = timely.Counts()
    stopped, companies, last = "done", 0, ""

    def fetch(url: str) -> bytes:
        try:
            return fetch_pdf_url(client, url)
        except RateLimited as exc:
            raise timely.Stop(str(exc)) from exc

    with httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT}, follow_redirects=True) as client:
        for issuer in todo:
            last = issuer.code
            try:
                page = fetch_list(client, issuer.code4)
            except RateLimited:
                stopped = "rate_limited"
                break
            except Missing:
                print(f"skip missing {issuer.code}", flush=True)
                continue
            time.sleep(args.sleep)
            found = notices(page, issuer.code, issuer.code4, args.since)
            if args.dry_run:
                for n in found:
                    print(f"{n.code} {n.published_at:%Y-%m-%d %H:%M} {n.pdf_id} {'+'.join(timely.kinds(n.title))} {n.title}", flush=True)
                total.listed += len(found)
            else:
                try:
                    got = timely.ingest(engine, found, fetch, dest, sleep=args.sleep, log=lambda s: print(s, flush=True))
                except timely.Stop:
                    stopped = "rate_limited"
                    break
                for key in ("listed", "added", "done", "failed"):
                    setattr(total, key, getattr(total, key) + getattr(got, key))
            companies += 1
        else:
            if args.limit and len(todo) == args.limit:
                stopped = "limit"
    print(f"timely_irbank stopped={stopped} companies={companies} last={last} {total.line()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
