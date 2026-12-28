import argparse
import ctypes
import ctypes.util
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.db import SessionLocal, init_db
from app.market import feeds, ingest, analytics, lending_fees, lending_stops, market_index, screen_metrics
from app.market.adjust import readjust
from app.market.earnings_schedule import sync
from app.market.price_gap import report_price_gap
from app.point_in_time import JST

GLIBC_M_MMAP_THRESHOLD = -3


def map_large_arrays_outside_heap() -> None:
    libc = ctypes.util.find_library("c")
    mallopt = getattr(ctypes.CDLL(libc), "mallopt", None) if libc else None
    if mallopt is not None:
        mallopt(GLIBC_M_MMAP_THRESHOLD, 128 * 1024)


def main():
    map_large_arrays_outside_heap()
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="取得日 YYYY-MM-DD (省略時は今日)")
    ap.add_argument("--backfill", type=int, help="年数を指定して初回バックフィル")
    ap.add_argument("--backfill-feeds", type=int, metavar="YEARS",
                    help="信用規制・信用残高・指数・空売りの過去分だけを年数を指定して取る。取ってある日は飛ばす")
    ap.add_argument("--refetch-prices", action="store_true",
                    help="DB にある日足を全部取り直して指標を計算し直す")
    ap.add_argument("--readjust-prices", action="store_true",
                    help="調整後株価を DB の調整前の値と調整係数から全銘柄計算し直して指標も計算し直す")
    ap.add_argument("--recompute-only", action="store_true",
                    help="調整後株価は触らず、指標・市況・銘柄検索の指標だけ計算し直す")
    ap.add_argument("--prices-only", action="store_true",
                    help="株価・TOPIX・信用データだけ取って指標を計算し直す。株価が揃っていなければ何も入れずに終わる")
    ap.add_argument("--no-recompute", action="store_true", help="指標の再計算をスキップ")
    args = ap.parse_args()
    as_of = date.fromisoformat(args.date) if args.date else date.today()
    daily = not (args.backfill or args.refetch_prices or args.readjust_prices or args.recompute_only
                 or args.prices_only or args.backfill_feeds)

    init_db()
    db = SessionLocal()
    try:
        if args.backfill_feeds:
            feeds.run_backfill(db, args.backfill_feeds)
            print("完了")
            return
        if daily:
            lending_fees.ingest(db, as_of)
            lending_stops.ingest(db, datetime.now(JST).date())
        n_new = None
        refetch_failed = 0
        if args.recompute_only:
            pass
        elif args.refetch_prices:
            refetch_failed = ingest.run_refetch_prices(db)
        elif args.readjust_prices:
            print(f"調整後株価を計算し直し {readjust(db)} 行")
        elif args.backfill:
            ingest.run_backfill(db, years=args.backfill)
        elif args.prices_only:
            n_new = ingest.run_daily(db, day=args.date, prices_only=True)
        else:
            n_new = ingest.run_daily(db, day=args.date)
        if args.no_recompute:
            pass
        elif n_new == 0 and analytics.indicators_current(db) and market_index.current(db):
            print("新しい株価・決算が無いので再計算をスキップ")
        else:
            db.commit()
            print("指標を再計算中 (MA/RS/ステージ)...")
            analytics.compute_indicators(db)
            print("決算後パフォーマンスを計算中...")
            analytics.compute_earnings_events(db)
            print("市況の指数と騰落数を計算中...")
            print(market_index.rebuild(db))
        if not args.prices_only and not args.recompute_only:
            try:
                n_ed = sync(db, as_of)
            except Exception:
                print("決算発表予定の更新に失敗")
                raise
            print(f"決算発表予定 {n_ed}")
        if not args.no_recompute and (n_new or not args.prices_only):
            print(f"銘柄を探すための指標 {screen_metrics.rebuild(db, as_of)} 銘柄")
        gap = report_price_gap(db, as_of, zero_is_gap=False) if daily else None
        print("完了")
        if refetch_failed or gap:
            sys.exit(1)
    except Exception:
        if daily:
            try:
                report_price_gap(db, as_of, zero_is_gap=True)
            except Exception:
                pass
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
