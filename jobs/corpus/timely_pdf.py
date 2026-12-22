from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.corpus import timely, timely_pdf
from app.db import SessionLocal
from app.share_paths import share_path
from jobs._r2common import date_window, fail_if_mount_down
from jobs.corpus.timely import SLEEP_SEC, tdnet_pdf


def fetcher(days: int):
    get = tdnet_pdf(days)

    def fetch(notice: timely.Notice) -> bytes | None:
        time.sleep(SLEEP_SEC)
        try:
            return get(notice)
        except HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    return fetch


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="普通株の日本語の適時開示のうち、本文も PDF もまだ持っていないものの PDF を、種類で選ばずに TDnet から取って data/timely に残す（KAB-895）。新しい順。stock.db と corpus.db には書かない")
    ap.add_argument("days", type=int, help="今日（JST）から遡るこの日数の開示だけ（今日を含む）。TDnet は約 30 日しか残さない")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="取る開示を数えるだけ")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("days must be a positive integer")
    dest = args.dest or share_path("timely")
    rc = fail_if_mount_down("timely_pdf", dest, require_existing=False)
    if rc is not None:
        return rc
    with SessionLocal() as db:
        todo = [n for n in timely_pdf.unsaved(db, dest, date_window(args.days)[0]) if n.pdf_name]
    if args.dry_run:
        print(f"timely_pdf dry-run listed={len(todo)}", flush=True)
        return 0
    counts = timely_pdf.save_all(todo, fetcher(args.days), dest, {}, log=lambda s: print(s, flush=True))
    print(f"timely_pdf {counts.line(len(todo))}", flush=True)
    return 1 if counts.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
