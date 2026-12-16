from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.db import engine as stock_engine
from app.paper_trade import db as paper_db
from app.paper_trade.market import Market
from app.paper_trade.schedule import JST
from app.paper_trade.settlement import settle_through
from app.share_paths import share_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ペーパートレードの夜間精算。口座ごとに、まだ精算していない営業日を古い順に精算する（規則は docs/jobs/paper_trade.md）")
    ap.add_argument("--date", default=None, help="この営業日まで精算する（YYYY-MM-DD）。省略すると今日（JST）")
    ap.add_argument("--db", type=Path, default=None, help="paper_trade.db。省略すると PAPER_TRADE_DB か data/paper_trade/paper_trade.db")
    ap.add_argument("--intraday", type=Path, default=None, help="1 分足の置き場。省略すると data/intraday/1m")
    args = ap.parse_args(argv)
    until = date.fromisoformat(args.date) if args.date else datetime.now(JST).date()
    paper = paper_db.open_engine(args.db or paper_db.db_path(ROOT))
    market = Market(stock_engine, args.intraday or share_path("intraday") / "1m")
    outcomes = settle_through(paper, market, until)
    pending = sum(len(o.pending) for o in outcomes)
    print(f"paper_trade done until={until} days={len(outcomes)} fills={sum(o.fills for o in outcomes)} pending={pending}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
