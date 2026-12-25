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
from app.paper_trade import accounts, views
from app.paper_trade import db as paper_db
from app.paper_trade.market import Market
from app.paper_trade.orders import normalize_code
from app.paper_trade.settlement import liquidate, settle_through
from app.share_paths import share_path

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


def _market(args: argparse.Namespace) -> Market:
    return Market(stock_engine, args.intraday or share_path("intraday") / "1m")


def _pct(value: float | None) -> str:
    return "" if value is None else f"{value * 100:.2f}%"


def report(args: argparse.Namespace, out: TextIO) -> None:
    market = _market(args)
    engine = paper_db.open_engine(args.db)
    now = datetime.now(JST)
    head = ("account_id", "status", "cash", "reserved", "market_value", "nav", "settled", "return", "topix", "alpha_ann",
            "topix_tr", "alpha_ann_tr", "exposure", "selection", "selection_vol", "max_dd", "open_orders", "pending_data",
            "gross", "net", "maintenance", "margin_call")
    print("\t".join(head), file=out)
    for a in accounts.summaries(engine):
        if args.id and a.account_id != args.id:
            continue
        s = views.summary(engine, market, a.account_id, now)
        live = views.orders(engine, a.account_id, status="open", limit=1000)
        stuck = views.orders(engine, a.account_id, status="pending_data", limit=1000)
        last, split, margin = s["last_settled"] or {}, s["attribution"] or {}, s["margin"]
        print("\t".join(map(str, (
            a.account_id, a.status, s["cash"], s["reserved_cash"], s["market_value"], s["nav"], last.get("date", ""),
            _pct(last.get("cum_return")), _pct(last.get("topix_return")), _pct(last.get("alpha_annualized")),
            _pct(last.get("topix_tr_return")), _pct(last.get("alpha_annualized_tr")),
            _pct(split.get("exposure")), _pct(split.get("selection")), _pct(split.get("selection_volatility")),
            _pct(last.get("max_drawdown")), len(live), len(stuck),
            _pct(margin["gross_ratio"]), _pct(margin["net_ratio"]), _pct(margin["maintenance_ratio"]), "追証" if margin["margin_call"] else "",
        ))), file=out)
        if args.id:
            for p in views.positions(engine, market, a.account_id, now):
                print(f"  {p['code']} {p['name']} qty={p['qty']} avg_cost={p['avg_cost']} close={p['close']} "
                      f"value={p['market_value']} unrealized={p['unrealized']}", file=out)
            for lot in views.lots(engine, market, a.account_id, now):
                print(f"  {lot['code']} {lot['name']} {lot['trade_type']} qty={lot['qty']} entry_price={lot['entry_price']} close={lot['close']} "
                      f"value={lot['market_value']} unrealized={lot['unrealized']} opened={lot['opened_date']} due={lot['due_date']}", file=out)


def settle(args: argparse.Namespace, out: TextIO) -> None:
    until = date.fromisoformat(args.date) if args.date else datetime.now(JST).date()
    for o in settle_through(paper_db.open_engine(args.db), _market(args), until, log=lambda line: print(line, file=out)):
        if o.pending:
            print(f"{o.account_id} {o.day}: データ待ち（1 分足か規制の一覧）の注文 {o.pending}", file=out)


def force_liquidate(args: argparse.Namespace, out: TextIO) -> None:
    day = date.fromisoformat(args.date) if args.date else datetime.now(JST).date()
    done = liquidate(paper_db.open_engine(args.db), args.id, normalize_code(args.code), args.price, day, args.note,
                     datetime.now(JST), args.trade_type)
    if args.trade_type != "cash":
        print(f"{done['account_id']} {done['code']} の建玉（{done['trade_type']}）{done['qty']} 株を {done['price']} 円で清算: "
              f"差金 {done['difference']:,} 円、費用 {done['costs']:,} 円、実現損益 {done['realized']:,} 円、"
              f"取り消した返済注文 {done['cancelled_closes']} 件", file=out)
        return
    print(f"{done['account_id']} {done['code']} {done['qty']} 株を {done['price']} 円で清算: 代金 {done['proceeds']:,} 円、"
          f"実現損益 {done['realized']:,} 円、取り消した売りと現渡しの注文 {done['cancelled_sells']} 件", file=out)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="ペーパートレードの口座を管理する（口座トークンの発行・作り直し・停止・一覧）")
    ap.add_argument("--db", type=Path, default=paper_db.db_path(ROOT), help="paper_trade.db")
    ap.add_argument("--oauth-db", type=Path, default=oauth.db_path(ROOT), help="MCP の oauth.db（止めた口座の token を消す）")
    ap.add_argument("--intraday", type=Path, default=None, help="1 分足の置き場。省略すると data/intraday/1m")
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
    shown = sub.add_parser("report", help="口座ごとの現金・拘束・時価・NAV・対 TOPIX（_tr は配当込み）・配当込みとの差の内訳（exposure と selection）・グロスとネット（対 NAV）・維持率・追証。--id でその口座の保有と建玉も出す")
    shown.add_argument("--id", default=None)
    shown.set_defaults(run=report)
    run = sub.add_parser("settle", help="夜間精算を手で回す。--date の営業日まで、口座ごとにまだ精算していない日を古い順に")
    run.add_argument("--date", default=None, help="YYYY-MM-DD。省略すると今日（JST）")
    run.set_defaults(run=settle)
    gone = sub.add_parser("force-liquidate", help="上場廃止などで値が付かない保有か建玉を確定価格で清算する（譲渡損益と税も計上）")
    gone.add_argument("--id", required=True)
    gone.add_argument("--code", required=True)
    gone.add_argument("--trade-type", choices=paper_db.TRADE_TYPES, default="cash", help="cash 現物、margin_long 買建、margin_short 売建")
    gone.add_argument("--price", type=float, required=True, help="確定価格（TOB 価格など、円/株）")
    gone.add_argument("--date", default=None, help="清算日 YYYY-MM-DD。省略すると今日（JST）")
    gone.add_argument("--note", required=True, help="根拠（TOB の開示など）")
    gone.set_defaults(run=force_liquidate)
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
