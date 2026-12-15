from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import corpus
from app.corpus import JST, timely
from app.share_paths import share_path
from app.xbrl.codes import jq_lookup_code
from jobs import _tdnet
from jobs._r2common import date_window, fail_if_mount_down, http_get
from jobs.monthly.tdnet_monthly_r2 import tdnet_pdf_id

USER_AGENT = "stock-analyzer-tdnet-timely/1.0"
SLEEP_SEC = 0.4


def notices(rows: list[dict]) -> list[timely.Notice]:
    out: dict[str, timely.Notice] = {}
    for row in rows:
        title = str(row.get("title") or "")
        pdf_id = tdnet_pdf_id(str(row.get("document_url") or ""))
        code = jq_lookup_code(str(row.get("company_code") or ""))
        if not timely.kinds(title) or not pdf_id or not code:
            continue
        at = datetime.fromisoformat(str(row["pubdate"])).replace(tzinfo=JST)
        out.setdefault(pdf_id, timely.Notice(pdf_id, code, title, at, str(row["document_url"])))
    return sorted(out.values(), key=lambda n: (n.published_at, n.pdf_id))


def _get(url: str) -> bytes:
    return http_get(url, user_agent=USER_AGENT)


def _pdf(url: str) -> bytes:
    data = _get(url)
    if not data.startswith(b"%PDF"):
        raise ValueError(f"not a PDF ({len(data)} bytes)")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TDnet の買収・借入・特別損益・固定資産の譲渡・受注・業績予想や配当予想の修正の適時開示の PDF を文章にし、corpus.db に入れる（KAB-749・KAB-785）")
    ap.add_argument("days", type=int, help="今日（JST）から遡る日数（今日を含む）。TDnet は約 30 日しか残さない")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="PDF の置き場。既定は data/timely")
    ap.add_argument("--dry-run", action="store_true", help="対象の開示を並べるだけ。PDF も corpus.db も読まない・書かない")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("days must be a positive integer")
    start, end = date_window(args.days)
    todo = notices(_tdnet.fetch_days(start, end, _get, SLEEP_SEC))
    if args.dry_run:
        for n in todo:
            print(f"{n.code} {n.published_at:%Y-%m-%d %H:%M} {n.pdf_id} {'+'.join(timely.kinds(n.title))} {n.title}", flush=True)
        print(f"timely dry-run listed={len(todo)} range={start}..{end}", flush=True)
        return 0
    dest = args.dest or share_path("timely")
    rc = fail_if_mount_down("timely", dest, require_existing=False)
    if rc is not None:
        return rc
    engine = corpus.open_engine(args.corpus)
    counts = timely.ingest(engine, todo, _pdf, dest, sleep=SLEEP_SEC, log=lambda s: print(s, flush=True))
    print(f"timely done {counts.line()} range={start}..{end} {corpus.sizes(engine)}", flush=True)
    return 1 if counts.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
