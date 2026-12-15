from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import SessionLocal, run_sqlite_write
from app.xbrl import disclosures
from jobs import _tdnet
from jobs._r2common import date_window, http_get

USER_AGENT = "stock-analyzer-tdnet-list/1.0"
SLEEP_SEC = 0.4


def _get(url: str) -> bytes:
    return http_get(url, user_agent=USER_AGENT)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TDnet の開示一覧の全行を tdnet_disclosures に入れる（KAB-840）")
    ap.add_argument("days", type=int, help="今日（JST）から遡る日数（今日を含む）。TDnet は約 30 日しか残さない")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("days must be a positive integer")
    start, end = date_window(args.days)
    listed = _tdnet.fetch_days(start, end, _get, SLEEP_SEC)
    rows = []
    for row in listed:
        if found := disclosures.from_list_row(row):
            rows.append(found)
        else:
            print(f"skip {row.get('company_code')} {row.get('pubdate')} {row.get('title')}: 開示番号か銘柄が読めない", flush=True)
    db = SessionLocal()
    try:
        changed = run_sqlite_write(db, lambda: disclosures.store(db, rows))
    finally:
        db.close()
    print(f"tdnet_list done listed={len(listed)} stored={len(rows)} changed={changed} range={start}..{end}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
