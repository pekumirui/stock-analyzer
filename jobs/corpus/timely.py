from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy.engine import Engine

from app import corpus
from app.corpus import timely
from app.db import SessionLocal
from app.share_paths import share_path
from jobs import _tdnet
from jobs._r2common import date_window, fail_if_mount_down, http_get

USER_AGENT = "stock-analyzer-tdnet-timely/1.0"
SLEEP_SEC = 0.4
MAX_PER_RUN = 1000


def on_tdnet(days: int) -> Callable[[timely.Notice], bool]:
    start, _ = date_window(days)
    return lambda notice: bool(notice.pdf_name) and notice.published_at.date() >= start


def tdnet_pdf(days: int) -> Callable[[timely.Notice], bytes | None]:
    fetchable = on_tdnet(days)

    def fetch(notice: timely.Notice) -> bytes | None:
        if not fetchable(notice):
            return None
        data = http_get(f"{_tdnet.TDNET_BASE}/{notice.pdf_name}.pdf", user_agent=USER_AGENT)
        if not data.startswith(b"%PDF"):
            raise ValueError(f"not a PDF ({len(data)} bytes)")
        return data

    return fetch


def _left(engine: Engine, notices: list[timely.Notice]) -> list[timely.Notice]:
    done = timely.ingested(engine)
    return [n for n in notices if n.no not in done]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="tdnet_disclosures の開示のうち種類の付くもの（app/disclosure_kinds.py。決算短信・月次・その他を除く）を、本文にして corpus.db の timely に入れる（KAB-749・KAB-842・KAB-899）。新しい順。本文は TDnet の ZIP の summary、tdnet_pdf_documents の HTML、data/timely の PDF の順に探し、どれも無ければ TDnet から PDF を取る")
    ap.add_argument("days", type=int, help="TDnet から PDF を取るのは今日（JST）から遡るこの日数の開示だけ（今日を含む）。TDnet は約 30 日しか残さない")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--limit", type=int, default=MAX_PER_RUN, help="1 回に入れる件数の上限。残りは次の回が入れる。corpus.db の排他ロックを長く持たないため。既定 %(default)s")
    ap.add_argument("--dry-run", action="store_true", help="入れていない開示と本文の在りかを数えるだけ。corpus.db に書かず、PDF も取らない")
    args = ap.parse_args(argv)
    if args.days < 1 or args.limit < 1:
        ap.error("days and --limit must be positive integers")
    dest = args.dest or share_path("timely")
    db = SessionLocal()
    try:
        listed = timely.notices(db)
        if args.dry_run:
            left = _left(corpus.read_engine(args.corpus), listed)
            held = timely.held(db, left, dest)
            sources = Counter(held.get(n.no) or ("tdnet" if n.pdf_name else "none") for n in left)
            print(f"timely dry-run listed={len(listed)} done={len(listed) - len(left)} "
                  + " ".join(f"{k}={v}" for k, v in sorted(sources.items())), flush=True)
            return 0
        rc = fail_if_mount_down("timely", dest, require_existing=False)
        if rc is not None:
            return rc
        engine = corpus.open_engine(args.corpus)
        left = _left(engine, listed)
        held, fetchable = timely.held(db, left, dest), on_tdnet(args.days)
        ready = sorted((n for n in left if n.no in held or fetchable(n)), key=lambda n: n.published_at, reverse=True)
        counts = timely.ingest(engine, db, ready[:args.limit], tdnet_pdf(args.days), dest, sleep=SLEEP_SEC,
                               log=lambda s: print(s, flush=True))
    finally:
        db.close()
    counts.listed, counts.done = len(listed), len(listed) - len(left)
    print(f"timely done {counts.line()} missing={counts.missing + len(left) - len(ready)} "
          f"waiting={max(0, len(ready) - args.limit)} {corpus.sizes(engine)}", flush=True)
    return 1 if counts.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
