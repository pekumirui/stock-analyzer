from __future__ import annotations

import os
import sqlite3

CODES = "19110,19280,26640,27420,27690,27900,27910,29100,30280,31480,32220,33910,65370,74160,74210,74940,75120,75140,75220,75610,76160,80110,81530,81630,81790,81940,82170,82780,82810,98430,99000,99460,99480,99890,99930,99940,18780".split(",")


def main() -> None:
    con = sqlite3.connect(f"file:{os.environ['PROD_RO_DB']}?mode=ro", uri=True)
    q = ",".join("?" * len(CODES))
    for row in con.execute(f"SELECT 'V', v.code, v.year, v.month, v.element, v.value FROM monthly_values v "
                           f"JOIN monthly_elements e USING (code, year, element) "
                           f"WHERE v.code IN ({q}) AND v.year >= 2023 AND e.unit = 'yoy_index'", CODES):
        print("\t".join(map(str, row)))
    for row in con.execute(f"SELECT 'P', code, year, month, confidence, basis, COALESCE(published_on, '') "
                           f"FROM monthly_publications WHERE code IN ({q}) AND year >= 2024", CODES):
        print("\t".join(map(str, row)))


if __name__ == "__main__":
    main()
