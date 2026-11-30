from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import SessionLocal
from app.edinet.archive import backfill, backfill_targets
from app.edinet.client import skip_on_maintenance


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=1000, help="最大件数（0 以下は無制限）")
    ap.add_argument("--dry-run", action="store_true", help="対象の件数と先頭 10 件だけ")
    args = ap.parse_args(argv)

    db = SessionLocal()
    try:
        targets = backfill_targets(db)
        if args.dry_run:
            print(f"edinet archive dry-run remaining={len(targets)}")
            for t in targets[:10]:
                print(f"  {t.doc.doc_id} type={t.doc.doc_type_code} file={t.file_type} "
                      f"file_date={t.doc.file_date} expires={t.expires}")
            return 0
        if not os.environ.get("EDINET_API_KEY"):
            print("edinet archive skip: EDINET_API_KEY が無い")
            return 0
        batch = targets if args.limit <= 0 else targets[:args.limit]
        print(f"edinet archive docs={len(batch)} remaining={len(targets)}", flush=True)

        from app.edinet_wrapper import EdinetClient

        try:
            with EdinetClient() as client:
                st = backfill(db, client, batch)
        except Exception as exc:
            code = skip_on_maintenance("edinet_archive", exc)
            if code is not None:
                return code
            raise
        left = len(targets) - st["saved"] - st["gone"]
        print(f"edinet archive done saved={st['saved']} gone={st['gone']} "
              f"errors={st['errors']} remaining={left}")
        return 0 if st["errors"] == 0 else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
