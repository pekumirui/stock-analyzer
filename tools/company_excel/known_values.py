from __future__ import annotations

import json
import os
import sqlite3

CODES = ["18020", "18080", "18140", "19820", "21480", "21540", "215A0", "21630", "21680", "21810", "22060", "22120", "22290", "24620", "25310", "28010", "30920", "33820", "34050", "34070", "34820", "350A0", "35580", "37740", "37880", "38360", "38370", "39790", "39850", "40510", "41800", "42060", "43430", "43850", "45020", "45390", "46350", "47160", "47320", "47840", "48190", "48490", "50210", "50760", "51080", "547A0", "58020", "60990", "62000", "63010", "63150", "64170", "65010", "65620", "67530", "68490", "68590", "69510", "69630", "69650", "69710", "70040", "70110", "70470", "71820", "72590", "73370", "75210", "77010", "77620", "77800", "79360", "79520", "79620", "80070", "80120", "80530", "80880", "81290", "81540", "82520", "83060", "83160", "84180", "85910", "85930", "86090", "88300", "91660", "92020", "92670", "93020", "94320", "94330", "94380", "94680", "95050", "95360", "96580", "97350", "99840"]
SINCE = "2023-01-01"
SQL = (
    "SELECT f.unit, f.value_num, f.element_id, c.period_type, c.start_date, c.end_date, c.is_consolidated, "
    "c.dimensions_json FROM xbrl_facts f JOIN xbrl_filings g ON g.id = f.filing_id "
    "JOIN xbrl_contexts c ON c.id = f.context_id "
    "WHERE g.code = ? AND g.submitted_at >= ? AND f.value_num IS NOT NULL"
)


def main() -> None:
    con = sqlite3.connect(f"file:{os.environ['PROD_RO_DB']}?mode=ro", uri=True)
    for code in CODES:
        yen: set[int] = set()
        raw: set[int] = set()
        n = 0
        series: dict[tuple, dict[str, float]] = {}
        for unit, v, el, ptype, start, end, cons, dims in con.execute(SQL, (code, SINCE)):
            n += 1
            v = float(v)
            if "JPY" in (unit or "").upper() and "PERSHARE" not in (unit or "").upper().replace("_", ""):
                if abs(v) >= 1e7:
                    yen.add(round(v / 1e5))
                if ptype == "duration" and start:
                    series.setdefault((el, start, cons, dims), {})[end] = v
            elif abs(v) >= 100:
                raw.add(round(v))
        derived = 0
        for ends in series.values():
            vals = [ends[e] for e in sorted(ends)]
            for a, b in zip(vals, vals[1:]):
                d = b - a
                if abs(d) >= 1e7:
                    yen.add(round(d / 1e5))
                    derived += 1
        print(json.dumps({"code": code, "facts": n, "derived": derived, "yen_1e5": sorted(yen), "raw": sorted(raw)}), flush=True)


if __name__ == "__main__":
    main()
