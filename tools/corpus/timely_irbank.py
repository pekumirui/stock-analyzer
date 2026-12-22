#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config, corpus, irbank_api
from app.corpus import timely
from app.db import SessionLocal, run_sqlite_write
from app.market.tanshin_cover import is_cover_target
from app.models import Stock
from app.share_paths import share_path
from app.xbrl import disclosures as tdnet_disclosures
from jobs._r2common import fail_if_mount_down, jst_today

DESCRIPTION = """TDnet が消した過去の適時開示のうち種類の付くもの（app/disclosure_kinds.py）を IRBANK の API から corpus.db に入れる（KAB-749・KAB-842・KAB-899）。

毎日の分は jobs/corpus/timely.py（cron）が tdnet_disclosures から入れる。このツールは cron に入れない。
銘柄ごとの開示一覧 GET /v1/securities/{4桁}/disclosures の、公表が --since 以降の TDnet の開示をすべて
stock.db の tdnet_disclosures に入れ（origin=irbank）、そのあとその銘柄の表の開示のうち題名が app.corpus.timely.kinds に当たるものを入れる。
本文は TDnet の ZIP の summary・tdnet_pdf_documents の HTML・data/timely/<4桁>/<14桁>.pdf の順に探し、
どれも無いときだけ PDF を GET /v1/disclosures/{14桁}/pdf で取る。鍵は環境変数 IRBANK_API_KEY。
入れ済み（extractions）の開示は取らないので、何度流しても同じ結果。種類を足したときも一覧を読み直さずに jobs/corpus/timely.py が入れる。
1 日の上限を使い切ったら止める（終了コード 0）。続きは翌日、--from に最後の銘柄コードを渡す。

  python tools/corpus/timely_irbank.py --code 9828 --since 2025-01-01 --dry-run
  deploy/cron-run.sh tools/corpus/timely_irbank.py --all --since 2021-08-01
  deploy/cron-run.sh tools/corpus/timely_irbank.py --all --since 2021-08-01 --until-code 70440

最後の 1 行: timely_irbank stopped=<done|limit|daily_limit> companies=… last=<code> listed=… added=… done=… failed=… remaining=<その日の残り>
"""

_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}[0-9]?$")


@dataclass(frozen=True)
class Issuer:
    code: str
    code4: str


def code5(raw: str) -> str:
    s = raw.strip().upper()
    if not _CODE_RE.fullmatch(s):
        raise ValueError(f"code は 4〜5 桁の英数字です: {raw}")
    return s + "0" if len(s) == 4 else s


def issuers(db: Session, codes: list[str] | None) -> tuple[list[Issuer], list[str]]:
    stocks = db.execute(select(Stock.code, Stock.product_category, Stock.name).order_by(Stock.code)).all()
    db.rollback()
    targets = {s.code: s.code[:4] for s in stocks if is_cover_target(s.product_category, s.name)}
    notes: list[str] = []
    if codes is not None:
        known = {s.code: s for s in stocks}
        for code in codes:
            if (stock := known.get(code)) is None:
                notes.append(f"skip unknown {code}")
            elif code not in targets:
                notes.append(f"skip excluded {code} {stock.product_category or '-'} {stock.name or ''}".rstrip())
        wanted = {targets[code] for code in codes if code in targets}
        targets = {code: code4 for code, code4 in targets.items() if code4 in wanted}
    picked: dict[str, str] = {}
    for code, code4 in sorted(targets.items(), key=lambda t: (t[1], not t[0].endswith("0"), t[0])):
        picked.setdefault(code4, code)
    return [Issuer(code, code4) for code4, code in picked.items()], notes


class Api:
    def __init__(self, client: httpx.Client, sleep: float) -> None:
        self.client = client
        self.sleep = sleep
        self.remaining: str = "?"

    def get(self, url: str, params: dict | None = None) -> httpx.Response:
        time.sleep(self.sleep)
        try:
            r = irbank_api.get(self.client, url, params)
        except irbank_api.DailyLimit as exc:
            self.remaining = "0"
            raise timely.Stop("daily_limit") from exc
        except irbank_api.Unavailable as exc:
            raise timely.Stop(str(exc)) from exc
        self.remaining = r.headers.get(irbank_api.DAILY_REMAINING, self.remaining)
        return r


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
    ap.add_argument("--until-code", default=None, help="この銘柄コードの手前で止める（含まない）")
    ap.add_argument("--limit", type=int, default=0, help="この実行で見る社数。0 で全部")
    ap.add_argument("--sleep", type=float, default=1.1, help="請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="一覧だけ読む。stock.db・corpus.db に書かず、PDF も取らない")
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
        return _run(args, db, codes)
    finally:
        db.close()


def _run(args: argparse.Namespace, db: Session, codes: list[str] | None) -> int:
    todo, notes = issuers(db, codes)
    for note in notes:
        print(note, flush=True)
    if args.start:
        todo = [i for i in todo if i.code >= code5(args.start)]
    if args.until_code:
        todo = [i for i in todo if i.code < code5(args.until_code)]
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
    with irbank_api.client() as client:
        api = Api(client, args.sleep)
        try:
            for issuer in todo:
                last = issuer.code
                rows = irbank_api.tdnet_rows(irbank_api.disclosures(api.get, issuer.code4, args.since, until), issuer.code)
                if args.dry_run:
                    for d in rows:
                        if found := timely.kinds(d.title or ""):
                            print(f"{d.code} {d.disclosed_at:%Y-%m-%d %H:%M} {d.disclosure_no} {'+'.join(found)} {d.title}", flush=True)
                            total.listed += 1
                else:
                    run_sqlite_write(db, partial(tdnet_disclosures.store, db, rows))
                    got = timely.ingest(engine, db, timely.notices(db, code=issuer.code, since=args.since),
                                        lambda n: pdf(api, irbank_api.pdf_url(n.no)), dest,
                                        log=lambda s: print(s, flush=True))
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
