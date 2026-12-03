import json
import os
import sqlite3
import statistics
import time

DB = os.environ["PROD_RO_DB"]
DAY = "2026-11-13"
SINCE = "2024-09-04"
NEEDED = ("disclosure_no, code, disclosed_date, disclosed_time, type_of_period, type_of_document, period_start, "
          "period_end, fiscal_year_start, fiscal_year_end, net_sales, operating_profit, ordinary_profit, profit, eps")
HISTORY = (f"SELECT {{cols}} FROM statements WHERE code IN (SELECT code FROM statements WHERE disclosed_date = '{DAY}' "
           "AND type_of_document LIKE '%FinancialStatements%') "
           f"AND disclosed_date <= '{DAY}' AND disclosed_date >= '{SINCE}' ORDER BY code, disclosed_date, disclosure_no")
GROSS = ("SELECT f.code, f.is_consolidated, f.period_start, f.period_end, f.value, g.source, g.doc_id, g.submitted_at "
         "FROM xbrl_financials f JOIN xbrl_filings g ON g.id = f.filing_id JOIN xbrl_std_items s ON s.id = f.std_item_id "
         f"WHERE f.code IN (SELECT code FROM statements WHERE disclosed_date = '{DAY}') AND s.code = 'gross_profit' "
         "AND f.value_kind = 'actual' AND g.parse_status = 'parsed' AND f.period_end >= '2024-06-30'")


def io():
    out = {}
    for line in open("/proc/self/io"):
        k, v = line.split(":")
        out[k] = int(v)
    return out


def connect(mmap):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    if mmap:
        con.execute(f"PRAGMA mmap_size={mmap}")
    return con


def run(label, queries, mmap=0, reuse=False, runs=6):
    con = connect(mmap) if reuse else None
    walls, cpus, rchar, rows = [], [], [], 0
    for i in range(runs):
        c = con or connect(mmap)
        before, t, p = io(), time.perf_counter(), time.process_time()
        rows = sum(len(c.execute(q).fetchall()) for q in queries)
        walls.append(time.perf_counter() - t)
        cpus.append(time.process_time() - p)
        rchar.append(io()["rchar"] - before["rchar"])
        if not reuse:
            c.close()
    print(json.dumps({"case": label, "rows": rows, "wall_ms": round(statistics.median(walls[1:]) * 1000, 1),
                      "cpu_ms": round(statistics.median(cpus[1:]) * 1000, 1),
                      "read_syscall_mb": round(statistics.median(rchar[1:]) / 2**20, 1)}), flush=True)


def main():
    wide = HISTORY.format(cols="*")
    narrow = HISTORY.format(cols=NEEDED)
    for label, qs in (("history all columns", [wide]), ("history needed columns", [narrow]), ("gross profit join", [GROSS])):
        run(f"{label} | new connection", qs)
        run(f"{label} | reused connection", qs, reuse=True)
        run(f"{label} | new connection + mmap", qs, mmap=4 << 30)
        run(f"{label} | reused + mmap", qs, mmap=4 << 30, reuse=True)


if __name__ == "__main__":
    main()
