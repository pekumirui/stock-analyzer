from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.bulk.datasets import DATASETS
from app.bulk.files import build, build_lock
from app.db import engine, sqlite_readonly_engine
from app.share_paths import share_path
from jobs._r2common import jst_today


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=list(DATASETS), action="append", help="この dataset だけ作り直す（繰り返し可）")
    ap.add_argument("--dest", type=Path, default=share_path("bulk"), help="置き場")
    args = ap.parse_args(argv)
    source = sqlite_readonly_engine(engine.url.database)
    with build_lock(args.dest) as free:
        if not free:
            print("bulk_files already running", flush=True)
            return 0
        for name in args.only or DATASETS:
            started = time.monotonic()
            done = build(source, args.dest, DATASETS[name], jst_today())
            print(f"bulk_files dataset={name} rows={done.rows} files={done.files} changed={done.changed} "
                  f"removed={done.removed} bytes={done.size} sec={time.monotonic() - started:.1f}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
