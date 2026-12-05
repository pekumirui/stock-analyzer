from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal
from app.xbrl.pdf_summary_purge import FILING_CHUNK, NAMESPACE, Counts, blockers, purge

PROGRESS_EVERY = 5000


def _line(label: str, c: Counts) -> str:
    return f"{label}: " + " ".join(f"{k}={v}" for k, v in c.as_dict().items())


def _progress(c: Counts) -> None:
    if c.filings % PROGRESS_EVERY < FILING_CHUNK:
        print(_line("途中", c), flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=f"KAB-644 より前に読んだ短信 PDF のサマリー（{NAMESPACE}）の facts と、そこから作った xbrl_financials の行を消す",
    )
    ap.add_argument("--yes", action="store_true", help="消す（無ければ数えるだけ）")
    args = ap.parse_args(argv)
    db = SessionLocal()
    try:
        found = blockers(db)
        if found:
            print(f"{NAMESPACE} を参照する想定外の行があるので止めます: {found}")
            return 1
        if not args.yes:
            print(_line("消す対象", purge(db, write=False)))
            print("数えるだけです。消すときは --yes を付けてください。")
            return 0
        t0 = time.monotonic()
        done = purge(db, progress=_progress)
        print(_line("消した", done) + f"（{time.monotonic() - t0:.0f} 秒）")
        left = purge(db, write=False)
        print(_line("残り", left))
        return 0 if not any(left.as_dict().values()) else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
