"""銘柄の業種と市場を CSV で出す（KAB-877）。本番の囲いで流す。"""

from __future__ import annotations

import csv
import os
import sqlite3
import sys

db = sqlite3.connect(f"file:{os.environ['PROD_RO_DB']}?mode=ro", uri=True)
out = csv.writer(sys.stdout)
out.writerow(("code", "sector17", "sector33", "market"))
out.writerows(db.execute("select code, sector17, sector33, market from stocks order by code"))
