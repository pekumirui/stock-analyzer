from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal
from app.xbrl.pdf.segments import load_readings, pdf_segment_filings, read_pdf_segments, replace_pdf_segments
from jobs.xbrl.tdnet_pdf_ingest import code5


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="短信 PDF（1Q・3Q）のセグメント表を読み直し、照合を通ったものだけ xbrl_segments に入れる")
    ap.add_argument("--since", type=date.fromisoformat, help="この日以降に開示された filing（YYYY-MM-DD）")
    ap.add_argument("--until", type=date.fromisoformat, help="この日までに開示された filing（YYYY-MM-DD）")
    ap.add_argument("--codes", nargs="+", default=[], help="銘柄コード（4 桁か 5 桁）")
    ap.add_argument("--dry-run", action="store_true", help="数えるだけで書かない")
    ap.add_argument("--from-json", type=Path,
                    help="ルールで通らない書類に使う読み（既定は config/xbrl/pdf_segment_readings.json）。同じ照合にかける")
    args = ap.parse_args(argv)
    readings = load_readings(args.from_json) if args.from_json else None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    counts: Counter = Counter()
    db = SessionLocal()
    try:
        filings = pdf_segment_filings(db, args.since, args.until, sorted({code5(c) for c in args.codes}))
        for filing in filings:
            if args.dry_run:
                found = read_pdf_segments(db, filing, readings)
            else:
                found = replace_pdf_segments(db, filing, now, readings)
                db.commit()
            counts[found.cause] += 1
            counts["rows"] += len(found.values)
            counts["prior_rows"] += len(found.prior)
        print(f"pdf_segments filings={len(filings)} dry_run={args.dry_run} "
              + " ".join(f"{k}={v}" for k, v in sorted(counts.items())), flush=True)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
