from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT, ROOT / "mcp"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import oauth
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import engine as stock_engine
from app.models import Topix
from app.paper_trade import accounts
from app.paper_trade import db as paper_db

JST = accounts.JST


def benchmark(opened: date) -> tuple[date, float]:
    query = (select(Topix.date, Topix.close).where(Topix.date <= opened, Topix.close.is_not(None))
             .order_by(Topix.date.desc()).limit(1))
    with stock_engine.connect() as conn:
        row = conn.execute(query).first()
    if row is None:
        raise SystemExit(f"stock.db の topix に {opened} 以前の終値が無い")
    return row[0], float(row[1])


def _show_token(out: TextIO, account_id: str, token: str, what: str) -> None:
    print(f"{account_id}: {what}。トークンはこの 1 回だけ表示する（DB には SHA-256 だけ残る）:", file=out)
    print(token, file=out)


def _revoke(args: argparse.Namespace, out: TextIO) -> None:
    revoked = oauth.OAuthStore(args.oauth_db).revoke_account(args.id)
    print(f"OAuth の token {revoked} 件を失効させた", file=out)


def create_account(args: argparse.Namespace, out: TextIO) -> None:
    opened = date.fromisoformat(args.opened_on) if args.opened_on else datetime.now(JST).date()
    bench_date, bench_close = benchmark(opened)
    token = accounts.create(paper_db.open_engine(args.db), accounts.Opening(
        account_id=args.id, name=args.name, opened_date=opened, benchmark_date=bench_date, benchmark_close=bench_close,
        initial_cash=args.initial_cash, slippage_bps=args.slippage_bps, participation_rate=args.participation_rate,
    ))
    print(f"開設日 {opened}、初期資金 {args.initial_cash:,} 円、基準 TOPIX {bench_close}（{bench_date}）", file=out)
    _show_token(out, args.id, token, "口座を作った")


def rotate_token(args: argparse.Namespace, out: TextIO) -> None:
    token = accounts.rotate(paper_db.open_engine(args.db), args.id)
    _revoke(args, out)
    _show_token(out, args.id, token, "トークンを作り直した（前のトークンはもう通らない）")


def suspend(args: argparse.Namespace, out: TextIO) -> None:
    accounts.set_status(paper_db.open_engine(args.db), args.id, "suspended")
    _revoke(args, out)
    print(f"口座 {args.id} を止めた", file=out)


def resume(args: argparse.Namespace, out: TextIO) -> None:
    accounts.set_status(paper_db.open_engine(args.db), args.id, "active")
    print(f"口座 {args.id} を戻した。止める前の OAuth の token は失効したままなので、つなぎ直す", file=out)


def list_accounts(args: argparse.Namespace, out: TextIO) -> None:
    head = ("account_id", "name", "status", "opened", "initial_cash", "cash", "benchmark", "token_issued_at")
    print("\t".join(head), file=out)
    for a in accounts.summaries(paper_db.open_engine(args.db)):
        print("\t".join(map(str, (a.account_id, a.name, a.status, a.opened_date, a.initial_cash, a.cash,
                                  f"{a.benchmark_close}@{a.benchmark_date}", a.token_issued_at.isoformat(timespec="seconds")))),
              file=out)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="ペーパートレードの口座を管理する（口座トークンの発行・作り直し・停止・一覧）")
    ap.add_argument("--db", type=Path, default=paper_db.db_path(ROOT), help="paper_trade.db")
    ap.add_argument("--oauth-db", type=Path, default=oauth.db_path(ROOT), help="MCP の oauth.db（止めた口座の token を消す）")
    sub = ap.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-account", help="口座を作り、口座トークンを 1 度だけ表示する")
    create.add_argument("--id", required=True, help="口座 ID（英小文字・数字・_・-）")
    create.add_argument("--name", required=True, help="表示名（エージェント名など）")
    create.add_argument("--initial-cash", type=int, default=accounts.DEFAULT_INITIAL_CASH, help="初期資金（円）")
    create.add_argument("--opened-on", default=None, help="開設日 YYYY-MM-DD。省略すると今日（JST）")
    create.add_argument("--slippage-bps", type=float, default=5.0)
    create.add_argument("--participation-rate", type=float, default=0.10)
    create.set_defaults(run=create_account)
    for name, run, text in (
        ("rotate-token", rotate_token, "口座トークンを作り直し、前のトークンと OAuth の token を失効させる"),
        ("suspend", suspend, "口座を止め、口座トークンと OAuth の token を通らなくする"),
        ("resume", resume, "止めた口座を戻す"),
    ):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--id", required=True)
        cmd.set_defaults(run=run)
    sub.add_parser("list", help="口座の一覧").set_defaults(run=list_accounts)
    return ap


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    args = parser().parse_args(argv)
    try:
        args.run(args, out)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except IntegrityError as exc:
        print(f"error: 口座 ID が既にある: {exc.orig}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
