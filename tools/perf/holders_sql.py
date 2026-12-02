import os
import sqlite3
import statistics
import time

DB = os.environ["PROD_RO_DB"]
CODE = "E03810"
OK = "r.is_latest = 1 AND r.withdrawn = 0 AND r.parse_status = 'parsed'"
JOIN = "FROM large_holdings h JOIN large_holding_reports r ON r.doc_id = h.doc_id "
VARIANTS = {
    "bundle_cols": "SELECT h.edinet_code, h.name, h.shares_held, h.holding_ratio, h.holding_ratio_prev, h.purpose, "
    "h.total_funds, r.doc_id, r.code, r.issuer_edinet_code, r.issuer_name, r.obligation_date, r.file_date, "
    "r.submit_datetime, r.form_code, s.code, s.name, s.market, s.sector33 " + JOIN
    + "LEFT JOIN stocks s ON s.code = r.code WHERE " + OK + " AND h.edinet_code = ?",
    "no_purpose": "SELECT h.edinet_code, h.name, h.shares_held, h.holding_ratio, h.holding_ratio_prev, "
    "h.total_funds, r.doc_id, r.code, r.issuer_edinet_code, r.issuer_name, r.obligation_date, r.file_date, "
    "r.submit_datetime, r.form_code, s.code, s.name, s.market, s.sector33 " + JOIN
    + "LEFT JOIN stocks s ON s.code = r.code WHERE " + OK + " AND h.edinet_code = ?",
    "no_stocks": "SELECT h.doc_id, r.code, r.file_date " + JOIN + "WHERE " + OK + " AND h.edinet_code = ?",
    "h_only": "SELECT h.doc_id, h.holding_ratio FROM large_holdings h WHERE h.edinet_code = ?",
    "h_index_only": "SELECT h.doc_id FROM large_holdings h WHERE h.edinet_code = ?",
    "r_no_filter": "SELECT h.doc_id, r.code " + JOIN + "WHERE h.edinet_code = ?",
}


def timed(conn, sql, n=7):
    ts = []
    rows = 0
    for _ in range(n):
        t0 = time.perf_counter()
        rows = len(conn.execute(sql, (CODE,)).fetchall())
        ts.append((time.perf_counter() - t0) * 1000)
    return rows, ts


def fresh(pragmas=()):
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    for p in pragmas:
        c.execute(p).fetchall()
    c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    return c


def fmt(ts):
    return f"min={min(ts):.1f} med={statistics.median(ts):.1f} max={max(ts):.1f}ms"


def main():
    c = fresh()
    print("sqlite", sqlite3.sqlite_version, "page_size", c.execute("PRAGMA page_size").fetchone(),
          "cache_size", c.execute("PRAGMA cache_size").fetchone(), "mmap", c.execute("PRAGMA mmap_size").fetchone())
    print("db bytes", os.path.getsize(DB))
    for name, sql in VARIANTS.items():
        fresh_ts = []
        for _ in range(7):
            conn = fresh()
            t0 = time.perf_counter()
            rows = len(conn.execute(sql, (CODE,)).fetchall())
            fresh_ts.append((time.perf_counter() - t0) * 1000)
            conn.close()
        same = fresh()
        rows2, same_ts = timed(same, sql)
        same.close()
        mm_ts = []
        for _ in range(7):
            conn = fresh(("PRAGMA mmap_size=1073741824",))
            t0 = time.perf_counter()
            len(conn.execute(sql, (CODE,)).fetchall())
            mm_ts.append((time.perf_counter() - t0) * 1000)
            conn.close()
        big_ts = []
        for _ in range(7):
            conn = fresh(("PRAGMA cache_size=-200000",))
            t0 = time.perf_counter()
            len(conn.execute(sql, (CODE,)).fetchall())
            big_ts.append((time.perf_counter() - t0) * 1000)
            conn.close()
        print(f"{name:14s} rows={rows} fresh_conn {fmt(fresh_ts)} | same_conn {fmt(same_ts[1:])} "
              f"| fresh+mmap {fmt(mm_ts)} | fresh+cache200MB {fmt(big_ts)}")


if __name__ == "__main__":
    main()
