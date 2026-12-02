import os
import sqlite3
import statistics
import time

from tools.perf.holders_rows import RAW_SQL

SRC = os.environ["PROD_RO_DB"]
TABLES = ("large_holdings", "large_holding_reports")
COVER = (
    "CREATE INDEX ix_cover_lhr ON large_holding_reports (doc_id, is_latest, withdrawn, parse_status, code, "
    "issuer_edinet_code, issuer_name, obligation_date, file_date, submit_datetime, form_code)"
)


def timed(c, n=9):
    ts = []
    rows = 0
    for _ in range(n):
        t0 = time.perf_counter()
        rows = len(c.execute(RAW_SQL).fetchall())
        ts.append((time.perf_counter() - t0) * 1000)
    return rows, f"min={min(ts):.1f} med={statistics.median(ts):.1f} max={max(ts):.1f}ms"


def main():
    path = "/tmp/lh.db"
    if os.path.exists(path):
        os.remove(path)
    c = sqlite3.connect(path)
    c.execute(f"ATTACH 'file:{SRC}?mode=ro' AS src")
    for t in TABLES:
        c.execute(c.execute("SELECT sql FROM src.sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0])
        c.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t}")
        for (sql,) in c.execute(
            "SELECT sql FROM src.sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (t,)
        ).fetchall():
            c.execute(sql)
    c.commit()
    c.execute("DETACH src")
    c.execute("ANALYZE")
    print("copy indexes:", c.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall())
    print("plan:", c.execute("EXPLAIN QUERY PLAN " + RAW_SQL).fetchall())
    print("copy, current indexes", timed(c))
    c.execute(COVER)
    c.execute("ANALYZE")
    print("plan:", c.execute("EXPLAIN QUERY PLAN " + RAW_SQL).fetchall())
    print("copy, + covering index on reports", timed(c))
    c.execute(
        "CREATE INDEX ix_cover_lh ON large_holdings (edinet_code, doc_id, name, shares_held, holding_ratio, "
        "holding_ratio_prev, total_funds, purpose)"
    )
    c.execute("ANALYZE")
    print("plan:", c.execute("EXPLAIN QUERY PLAN " + RAW_SQL).fetchall())
    print("copy, + covering on both", timed(c))
    c.close()
    os.remove(path)


if __name__ == "__main__":
    main()
