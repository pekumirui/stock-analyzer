import argparse
import csv
import json
import sqlite3
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def extract(db):
    data = {
        "t": db.execute(
            "SELECT date, coalesce(open, close) FROM topix "
            "WHERE date BETWEEN '2016-01-01' AND '2026-12-25' AND close IS NOT NULL ORDER BY date"
        ).fetchall()
    }
    common = (HERE / "universe.sql").read_text(encoding="utf-8")
    for key in ("events", "controls", "paths", "ops"):
        sql = (HERE / f"{key}.sql").read_text(encoding="utf-8")
        data[key] = []
        sql = common + sql
        for year in range(2017, 2027):
            query = sql.replace("START", f"{year}-01-01").replace(
                "END", f"{year}-12-31"
            )
            data[key].extend(db.execute(query))
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.resolve().is_relative_to(HERE.parents[1]):
        parser.error("--out はリポジトリ外を指定してください")
    args.out.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as db:
        data = extract(db)
    path = args.out / "data.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with (args.out / "trades.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            "銘柄コード,開示日,本決算フラグ,増配率,発表日利回り,平均売買代金億円,業種,対指数1日,対指数5日,対指数20日,対指数60日,株価60日,TOPIX60日".split(
                ","
            )
        )
        for row in data["events"]:
            if row[22] is not None:
                writer.writerow(
                    [row[i] for i in (0, 1, 2, 3, 4, 5, 6, 17, 18, 19, 22, 27, 28)]
                )
    with (args.out / "results.txt").open("w", encoding="utf-8") as file:
        subprocess.run(["node", HERE / "analyze.js", path], stdout=file, check=True)


if __name__ == "__main__":
    main()
