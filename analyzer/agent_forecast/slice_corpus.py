"""KAB-771（マージしない検証）: corpus.db・briefings.db から指定の銘柄だけを手元に切り出す。

表・索引・トリガーの定義を元から写し、行を id の順に入れる。全文検索の索引は本番と同じトリガーで作られる。
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

# 銘柄で絞る表と、その条件。ここに無い表（FTS の中身以外）はすべて写す
FILTERS = {
    "corpus.db": {
        "sections": "code IN ({c}) ORDER BY id",
        "documents": "code IN ({c})",
    },
    "briefings.db": {
        "documents": "code IN ({c})",
        "pages": "document_id IN (SELECT document_id FROM src.documents WHERE code IN ({c})) ORDER BY id",
    },
}


def slice_db(src: Path, out: Path, codes: list[str]) -> dict[str, int]:
    out.unlink(missing_ok=True)
    con = sqlite3.connect(f"file:{out}", uri=True)
    con.execute(f"ATTACH DATABASE 'file:{src.resolve()}?mode=ro&immutable=1' AS src")
    objs = con.execute("SELECT type, name, tbl_name, sql FROM src.sqlite_master WHERE sql IS NOT NULL").fetchall()
    shadow = {f"{n}_{s}" for t, n, _, sql in objs if "VIRTUAL TABLE" in sql for s in ("data", "idx", "docsize", "config", "content")}
    for t, n, _, sql in objs:
        if t == "table" and n not in shadow and not n.startswith("sqlite_"):
            con.execute(sql)
    rules = FILTERS[src.name]
    marks = ",".join("?" * len(codes))
    counts = {}
    for t, n, _, sql in objs:
        if t != "table" or n in shadow or n.startswith("sqlite_") or "VIRTUAL TABLE" in sql:
            continue
        cols = ",".join(f'"{r[1]}"' for r in con.execute(f'PRAGMA src.table_info("{n}")'))
        where = rules.get(n)
        params = codes if where else []
        sel = f'SELECT {cols} FROM src."{n}"' + (f" WHERE {where.format(c=marks)}" if where else "")
        if n in ("sections", "pages"):
            continue  # トリガーを付けたあとで入れる
        con.execute(f'INSERT INTO main."{n}" ({cols}) {sel}', params)
        counts[n] = con.execute(f'SELECT count(*) FROM main."{n}"').fetchone()[0]
    for t, n, _, sql in objs:
        if t in ("index", "trigger", "view"):
            con.execute(sql)
    for n in ("sections", "pages"):
        if n not in rules:
            continue
        cols = ",".join(f'"{r[1]}"' for r in con.execute(f'PRAGMA src.table_info("{n}")'))
        con.execute(f'INSERT INTO main."{n}" ({cols}) SELECT {cols} FROM src."{n}" WHERE {rules[n].format(c=marks)}', codes)
        counts[n] = con.execute(f'SELECT count(*) FROM main."{n}"').fetchone()[0]
    con.commit()
    con.execute("DETACH DATABASE src")
    con.execute("VACUUM")
    con.close()
    return counts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, required=True, help="元の corpus/ フォルダ")
    ap.add_argument("--out", type=Path, required=True, help="書き出す corpus/ フォルダ")
    ap.add_argument("--codes", required=True, help="5 桁のコードをカンマ区切り")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    codes = args.codes.split(",")
    for name in FILTERS:
        print(name, slice_db(args.src / name, args.out / name, codes), flush=True)


if __name__ == "__main__":
    main()
