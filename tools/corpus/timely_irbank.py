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

from app import config, corpus
from app.corpus import JST, timely
from app.db import SessionLocal
from app.share_paths import share_path
from jobs._r2common import fail_if_mount_down, jst_today
from tools.briefing.irbank_ingest import code5, issuers

DESCRIPTION = """TDnet が消した過去の適時開示（買収・借入・特別損益・固定資産の譲渡）を IRBANK の API から corpus.db に入れる（KAB-749）。

毎日の分は jobs/corpus/timely.py（cron）が TDnet から取る。このツールは cron に入れない。
銘柄ごとの開示一覧 GET /v1/securities/{4桁}/disclosures の TDnet の開示のうち、題名が app.corpus.timely.kinds に当たり、
公表が --since 以降のものの PDF を GET /v1/disclosures/{14桁}/pdf で取る。鍵は環境変数 IRBANK_API_KEY。
PDF は data/timely/<4桁>/<14桁>.pdf に残し、手元にあれば取りに行かない。
入れ済み（extractions）の開示は取らないので、何度流しても同じ結果。
1 日の上限を使い切ったら止める（終了コード 0）。続きは翌日、--from に最後の銘柄コードを渡す。

  python tools/corpus/timely_irbank.py --code 9828 --since 2025-01-01 --dry-run
  deploy/cron-run.sh tools/corpus/timely_irbank.py --all --since 2021-08-01

最後の 1 行: timely_irbank stopped=<done|limit|daily_limit> companies=… last=<code> listed=… added=… done=… failed=… remaining=<その日の残り>
"""

PAGE = 100
RETRIES = 5
DAILY_REMAINING = "x-ratelimit-daily-remaining"


class Api:
    def __init__(self, client: httpx.Client, sleep: float) -> None:
        self.client = client
        self.sleep = sleep
        self.remaining: str = "?"

    def get(self, url: str, params: dict | None = None) -> httpx.Response:
        for attempt in range(RETRIES):
            time.sleep(self.sleep)
            r = self.client.get(url, params=params)
            self.remaining = r.headers.get(DAILY_REMAINING, self.remaining)
            if r.status_code == 429:
                if self.remaining == "0":
                    raise timely.Stop("daily_limit")
                time.sleep(int(r.headers.get("retry-after") or 60))
                continue
            if r.status_code >= 500:
                time.sleep(5 * 2 ** attempt)
                continue
            return r
        raise timely.Stop(f"http={r.status_code} {url}")


def disclosures(api: Api, code4: str, since: date, until: date) -> list[dict]:
    out: list[dict] = []
    params: dict = {"from": since.isoformat(), "to": until.isoformat(), "limit": PAGE}
    while True:
        r = api.get(f"{config.IRBANK_API_BASE}/securities/{code4}/disclosures", params)
        if r.status_code == 404:
            return out
        r.raise_for_status()
        body = r.json()
        out.extend(body.get("disclosures") or [])
        if not body.get("next_cursor"):
            return out
        params = {**params, "cursor": body["next_cursor"]}


def notices(rows: list[dict], code: str) -> list[timely.Notice]:
    out = []
    for d in rows:
        title = str(d.get("title") or "")
        if d.get("source") != "tdnet" or not timely.kinds(title):
            continue
        at = datetime.fromisoformat(str(d["disclosed_at"])).astimezone(JST)
        doc_id = str(d["doc_id"])
        out.append(timely.Notice(doc_id, code, title, at, f"{config.IRBANK_API_BASE}/disclosures/{doc_id}/pdf"))
    return sorted(out, key=lambda n: (n.published_at, n.pdf_id))


def pdf(api: Api, url: str) -> bytes:
    r = api.get(url)
    r.raise_for_status()
    if not r.content.startswith(b"%PDF"):
        raise ValueError(f"not a PDF ({len(r.content)} bytes)")
    return r.content


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--code", action="append", default=[], help="銘柄コード（4 桁か 5 桁）。複数可")
    ap.add_argument("--all", action="store_true", help="全銘柄（ETF・ファンドを除く）")
    ap.add_argument("--since", type=date.fromisoformat, required=True, help="この日（YYYY-MM-DD）以降に公表された開示だけ")
    ap.add_argument("--from", dest="start", default=None, help="この銘柄コードから（止まった続き）")
    ap.add_argument("--limit", type=int, default=0, help="この実行で見る社数。0 で全部")
    ap.add_argument("--sleep", type=float, default=1.1, help="請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="一覧だけ読む。PDF も corpus.db も読まない・書かない")
    args = ap.parse_args(argv)
    if bool(args.code) == args.all:
        ap.error("--code か --all のどちらか一方を指定してください")
    if args.limit < 0 or args.sleep < 0:
        ap.error("--limit と --sleep は 0 以上")
    if not config.IRBANK_API_KEY:
        print("IRBANK_API_KEY が無いので IRBANK の API は使えない。何もしない", flush=True)
        return 2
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
    until = jst_today()
    total = timely.Counts()
    stopped, companies, last = "done", 0, ""
    headers = {"Authorization": f"Bearer {config.IRBANK_API_KEY}"}
    with httpx.Client(timeout=60, headers=headers, follow_redirects=True) as client:
        api = Api(client, args.sleep)
        try:
            for issuer in todo:
                last = issuer.code
                found = notices(disclosures(api, issuer.code4, args.since, until), issuer.code)
                if args.dry_run:
                    for n in found:
                        print(f"{n.code} {n.published_at:%Y-%m-%d %H:%M} {n.pdf_id} {'+'.join(timely.kinds(n.title))} {n.title}", flush=True)
                    total.listed += len(found)
                else:
                    got = timely.ingest(engine, found, lambda url: pdf(api, url), dest, log=lambda s: print(s, flush=True))
                    for key in ("listed", "added", "done", "failed"):
                        setattr(total, key, getattr(total, key) + getattr(got, key))
                companies += 1
            if args.limit and len(todo) == args.limit:
                stopped = "limit"
        except timely.Stop as exc:
            stopped = "daily_limit" if str(exc) == "daily_limit" else f"error {exc}"
    print(f"timely_irbank stopped={stopped} companies={companies} last={last} {total.line()} remaining={api.remaining}", flush=True)
    return 0 if stopped in ("done", "limit", "daily_limit") else 1


if __name__ == "__main__":
    raise SystemExit(main())
