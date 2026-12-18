from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy.orm import Session

from app.db import SessionLocal, init_db
from app.market import market_index, stock_classes
from app.market.ingest import master_rows
from app.market.jquants import JQuantsClient
from app.models import StockClassInterval

KEEP = ("Date", "Code", "CoName", "S17Nm", "S33Nm", "ScaleCat", "Mkt", "MktNm", "MrgnNm", "ProdCat")
CACHE = Path("/var/tmp/stock_class_master")
LIGHT_YEARS = 5


def _five_years_ago(today: date) -> date:
    try:
        return today.replace(year=today.year - LIGHT_YEARS)
    except ValueError:
        return today.replace(year=today.year - LIGHT_YEARS, day=28)


def read(cache: Path, day: str) -> list[dict] | None:
    try:
        with gzip.open(cache / f"{day}.json.gz", "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, EOFError, ValueError):
        return None


def fetch(jq: JQuantsClient, cache: Path, days: list[str]) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    todo = [d for d in days if read(cache, d) is None]
    print(f"営業日 {len(days)}（{days[0]}〜{days[-1]}）/ 未取得 {len(todo)}", flush=True)
    t0 = time.monotonic()
    for i, d in enumerate(todo, 1):
        raw = jq.equities_master(date=d)
        got = stock_classes.listing_day(raw)
        if got != date.fromisoformat(d):
            raise RuntimeError(f"{d} の銘柄一覧の Date が {got}")
        tmp = cache / f"{d}.tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump([{k: r.get(k) for k in KEEP} for r in raw], fh, ensure_ascii=False)
        os.replace(tmp, cache / f"{d}.json.gz")
        if i % 50 == 0 or i == len(todo):
            print(f"  [{i}/{len(todo)}] {d} {len(raw)} 銘柄 {time.monotonic() - t0:.0f} 秒", flush=True)


def build(db: Session, cache: Path, days: list[str]) -> int:
    db.query(StockClassInterval).delete()
    for d in days:
        raw = read(cache, d)
        if raw is None:
            raise RuntimeError(f"{d} の銘柄一覧が {cache} に無い")
        stock_classes.record(db, stock_classes.listing_day(raw), master_rows(raw), commit=False)
    db.commit()
    return db.query(StockClassInterval).count()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="from_", help="最初の日 YYYY-MM-DD（省略時は 5 年前の今日。Light の下限）")
    ap.add_argument("--cache", type=Path, default=CACHE, help="取った日の銘柄一覧を置く所。やり直すと続きから取る")
    args = ap.parse_args()
    today = date.today()
    first = args.from_ or _five_years_ago(today).isoformat()
    with JQuantsClient() as jq:
        days = jq.trading_days(first, today.isoformat())
        fetch(jq, args.cache, days)
    init_db()
    db = SessionLocal()
    try:
        print(f"区間 {build(db, args.cache, days)} 行", flush=True)
        print(market_index.rebuild(db))
    finally:
        db.close()


if __name__ == "__main__":
    main()
