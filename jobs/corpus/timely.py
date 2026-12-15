from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import corpus
from app.corpus import timely
from app.db import SessionLocal
from app.share_paths import share_path
from jobs import _tdnet
from jobs._r2common import date_window, fail_if_mount_down, http_get

USER_AGENT = "stock-analyzer-tdnet-timely/1.0"
SLEEP_SEC = 0.4


def tdnet_pdf(days: int):
    start, _ = date_window(days)

    def fetch(notice: timely.Notice) -> bytes | None:
        if not notice.pdf_name or notice.published_at.date() < start:
            return None
        data = http_get(f"{_tdnet.TDNET_BASE}/{notice.pdf_name}.pdf", user_agent=USER_AGENT)
        if not data.startswith(b"%PDF"):
            raise ValueError(f"not a PDF ({len(data)} bytes)")
        return data

    return fetch


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="tdnet_disclosures の開示のうち買収・借入・特別損益・固定資産の譲渡・受注・業績予想や配当予想の修正を、本文にして corpus.db の timely に入れる（KAB-749・KAB-785・KAB-842）。本文は TDnet の ZIP の summary、tdnet_pdf_documents の HTML、data/timely の PDF の順に探し、どれも無ければ TDnet から PDF を取る")
    ap.add_argument("days", type=int, help="TDnet から PDF を取るのは今日（JST）から遡るこの日数の開示だけ（今日を含む）。TDnet は約 30 日しか残さない")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="入れていない開示と本文の在りかを数えるだけ。corpus.db に書かず、PDF も取らない")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("days must be a positive integer")
    dest = args.dest or share_path("timely")
    db = SessionLocal()
    try:
        todo = timely.notices(db)
        if args.dry_run:
            done = timely.ingested(corpus.read_engine(args.corpus))
            held = Counter(timely.held(db, n, dest) or ("tdnet" if n.pdf_name else "none") for n in todo if n.no not in done)
            print(f"timely dry-run listed={len(todo)} done={sum(n.no in done for n in todo)} "
                  + " ".join(f"{k}={v}" for k, v in sorted(held.items())), flush=True)
            return 0
        rc = fail_if_mount_down("timely", dest, require_existing=False)
        if rc is not None:
            return rc
        engine = corpus.open_engine(args.corpus)
        counts = timely.ingest(engine, db, todo, tdnet_pdf(args.days), dest, sleep=SLEEP_SEC,
                               log=lambda s: print(s, flush=True))
    finally:
        db.close()
    print(f"timely done {counts.line()} missing={counts.missing} {corpus.sizes(engine)}", flush=True)
    return 1 if counts.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
