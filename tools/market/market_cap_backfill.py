from __future__ import annotations

import argparse
import csv
import gzip
import os
import sys
import time
from collections import defaultdict
from collections.abc import Iterator
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, init_db, run_sqlite_write
from app.market import market_index, screen_metrics
from app.market.jquants import JQuantsClient
from app.market.market_caps import caps_of, set_market_caps
from app.market.price_gap import is_short
from app.models import DailyPrice

ENDPOINT = "/equities/valuation"
CACHE = Path("/var/tmp/valuation_bulk")


def download(url: str) -> bytes:
    r = httpx.get(url, timeout=120)
    r.raise_for_status()
    return r.content


def fetch(jq: JQuantsClient, cache: Path, get=download) -> list[Path]:
    cache.mkdir(parents=True, exist_ok=True)
    listed = jq.bulk_files(ENDPOINT)
    files = {f["Key"]: cache / Path(f["Key"]).name for f in listed}
    todo = [f["Key"] for f in listed
            if not files[f["Key"]].exists() or files[f["Key"]].stat().st_size != int(f["Size"])]
    print(f"ファイル {len(files)} / 未取得 {len(todo)}", flush=True)
    for i, key in enumerate(todo, 1):
        tmp = files[key].with_suffix(".tmp")
        tmp.write_bytes(get(jq.bulk_url(key)))
        os.replace(tmp, files[key])
        if i % 20 == 0 or i == len(todo):
            print(f"  [{i}/{len(todo)}] {files[key].name}", flush=True)
    return sorted(files.values(), key=lambda p: p.name.split("_")[-1])


def caps_by_day(path: Path) -> Iterator[tuple[date, dict[str, float]]]:
    days: dict[str, list[dict]] = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            days[r["Date"]].append(r)
    for day in sorted(days):
        yield date.fromisoformat(day), caps_of(days[day])


def changes(db: Session, day: date, caps: dict[str, float]) -> dict[str, float] | None:
    held = dict(db.execute(select(DailyPrice.code, DailyPrice.market_cap).where(DailyPrice.date == day)).all())
    if not held or is_short(len(caps), [len(held)]):
        return None
    return {c: v for c, v in caps.items() if c in held and held[c] != v}


def apply(db: Session, paths: list[Path], *, write: bool) -> tuple[int, set[date]]:
    total, done = 0, set()
    for path in paths:
        t0 = time.monotonic()
        todo = {day: diff for day, caps in caps_by_day(path) if (diff := changes(db, day, caps)) is not None}
        db.rollback()
        if write:
            run_sqlite_write(db, lambda todo=todo: [set_market_caps(db, day, diff) for day, diff in todo.items()])
        n = sum(map(len, todo.values()))
        total += n
        done |= todo.keys()
        print(f"{path.name}: {len(todo)} 日 / {'書いた' if write else '違う'} {n} 行 / {time.monotonic() - t0:.1f} 秒", flush=True)
    return total, done


def main() -> None:
    ap = argparse.ArgumentParser(
        description="daily_prices.market_cap の過去分を、J-Quants のバリュエーション指標の一括ファイルの値に置き換える")
    ap.add_argument("--write", action="store_true", help="書き込む。付けなければ違う行を数えるだけ")
    ap.add_argument("--cache", type=Path, default=CACHE, help="取ったファイルを置く所。やり直すと続きから取る")
    args = ap.parse_args()
    with JQuantsClient() as jq:
        paths = fetch(jq, args.cache)
    if args.write:
        init_db()
    db = SessionLocal()
    try:
        total, done = apply(db, paths, write=args.write)
        left = [d for d in db.scalars(select(func.distinct(DailyPrice.date)).order_by(DailyPrice.date)) if d not in done]
        print(f"{'書いた' if args.write else '違う'}行 {total} / 値を取れず今のままの日 {len(left)}: "
              f"{', '.join(map(str, left[:20]))}", flush=True)
        if args.write:
            print(market_index.rebuild(db))
            print(f"銘柄を探すための指標 {screen_metrics.rebuild(db, date.today())} 銘柄")
    finally:
        db.close()


if __name__ == "__main__":
    main()
