from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from jobs.monthly.monthly_gap import JST, LOOKBACK_DAYS, find_gap, read_docs
from jobs.monthly.tdnet_monthly_pdf_sidecar import _code_dirs


def main() -> None:
    db = Path(os.environ["PROD_RO_DB"])
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    latest = {c: (ym // 100, ym % 100) for c, ym in
              con.execute("SELECT code, MAX(year * 100 + month) FROM monthly_values GROUP BY code")}
    today = datetime.now(JST).date()
    n = 0
    for code, code_dir in _code_dirs(db.parent / "data" / "monthly", None):
        gap = find_gap(code, read_docs(code_dir, today - timedelta(days=LOOKBACK_DAYS)),
                       latest.get(code + "0" if len(code) == 4 else code), today)
        if gap:
            n += 1
            print(gap.line(), flush=True)
    print(f"monthly_gap done gaps={n}", flush=True)


if __name__ == "__main__":
    main()
