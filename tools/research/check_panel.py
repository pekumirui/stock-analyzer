from __future__ import annotations

import os
import resource
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import sqlite_readonly_engine
from app.market.jquants_names import INDEX_NAMES, TOPIX_TR_CODE
from app.models import DailyPrice, IndexBar
from app.research.lookahead import entered_by
from app.research.panel import Panel, build, load, save
from app.research.spec import UNIVERSE_NAMES

AS_OF_DAYS = (date(2019, 8, 9), date(2022, 5, 13), date(2025, 10, 31))
SESSIONS_A_YEAR = 245
TOPIX_CODE = "0000"
PEERS = {"TOPIX500": "002C", "TOPIX1000": "002E"}
ROUNDING_YEN = 0.05
SHOWN = 20


def compare_as_of(db: Session, whole: Panel, day: date) -> None:
    part = build(db, as_of=day)
    column_of = {code: j for j, code in enumerate(whole.codes)}
    columns = [column_of[code] for code in part.codes]
    n, cells, wrong = len(part.sessions), 0, Counter()
    if whole.sessions[:n] != part.sessions:
        raise SystemExit(f"{day} までの営業日が違う")
    entered = {whole.codes[j] for j in np.flatnonzero(entered_by(whole.known, n - 1))}
    if entered != set(part.codes):
        raise SystemExit(f"{day} までに銘柄群に入った銘柄が違う: {sorted(entered ^ set(part.codes))[:SHOWN]}")
    for name, expected in part.known.items():
        got = whole.known[name][:n][:, columns]
        differs = ~((got == expected) | (np.isnan(got) & np.isnan(expected)))
        cells += differs.size
        if differs.any():
            wrong[name] = int(differs.sum())
    print(f"as_of={day}: {n} 日 × {len(columns)} 銘柄 × {len(part.known)} 項目 = {cells:,} マスのうち、"
          f"違うマス {sum(wrong.values())} {dict(wrong)}", flush=True)


def index_returns(db: Session, panel: Panel, code: str) -> np.ndarray:
    closes = dict(db.execute(select(IndexBar.date, IndexBar.close).where(IndexBar.code == code)).all())
    level = np.array([closes.get(d) or np.nan for d in panel.sessions])
    return level[1:] / level[:-1] - 1


def last_known(values: np.ndarray) -> np.ndarray:
    seen = np.maximum.accumulate(np.where(np.isnan(values), 0, np.arange(len(values))[:, None]))
    return np.take_along_axis(values, seen, axis=0)


def cap_weighted(panel: Panel, universe: str) -> tuple[np.ndarray, np.ndarray]:
    gross = panel.outcomes["return_close"][:-1].astype(float)
    paid = np.nan_to_num(panel.outcomes["dividend"][1:] / panel.known["close"][:-1].astype(float))
    held = (panel.known[f"in_{universe}"][:-1] == 1) & ~np.isnan(gross)
    weight = np.nan_to_num(last_known(panel.known["market_cap"][:-1].astype(float))) * held
    weight /= weight.sum(axis=1, keepdims=True)
    gross = np.nan_to_num(gross)
    return (weight * gross).sum(axis=1), (weight * (gross - paid)).sum(axis=1)


def tracking(ours: np.ndarray, index: np.ndarray, rows: np.ndarray) -> str:
    gap = (ours - index)[rows]
    return f"追跡誤差 年{np.nanstd(gap) * SESSIONS_A_YEAR ** 0.5:.2%}、平均の差 年{np.nanmean(gap) * SESSIONS_A_YEAR:+.2%}"


def compare_index(db: Session, panel: Panel) -> None:
    days = np.array(panel.sessions[1:])
    price, gross = (index_returns(db, panel, code) for code in (TOPIX_CODE, TOPIX_TR_CODE))
    for universe, peer in PEERS.items():
        ours_gross, ours_price = cap_weighted(panel, universe)
        members = (panel.known[f"in_{universe}"] == 1).sum(axis=1)
        full = members[:-1] > 0.9 * members[-1]
        print(f"\n{universe}: 銘柄がそろうのは {days[full][0]} から（最初の日は {members[0]} 銘柄）")
        for label, rows in (("全期間", np.ones(len(days), bool)), ("そろった期間", full)):
            print(f"  {label} 配当なし 対 {INDEX_NAMES[TOPIX_CODE]}: {tracking(ours_price, price, rows)}")
            print(f"  {label} 配当なし 対 {INDEX_NAMES[peer]}: {tracking(ours_price, index_returns(db, panel, peer), rows)}")
            print(f"  {label} 配当込み 対 {INDEX_NAMES[TOPIX_TR_CODE]}: {tracking(ours_gross, gross, rows)}")
        print("  年   配当なし(行列,TOPIX) 配当込み(行列,TOPIX) 配当の寄与(行列,TOPIX,差)")
        for year in sorted({d.year for d in days}):
            rows = np.array([d.year == year for d in days])
            a, b, c, d = ((np.prod(1 + np.nan_to_num(x[rows])) - 1) for x in (ours_price, price, ours_gross, gross))
            print(f"  {year} {a:8.2%} {b:8.2%} {c:8.2%} {d:8.2%} {c - a:7.2%} {d - b:7.2%} {(c - a) - (d - b):+7.2%}")


def report_items(panel: Panel) -> None:
    listed = ~np.isnan(panel.known["scale"])
    since = (np.array(panel.sessions) >= date(2018, 1, 1))[:, None]
    large, small = (panel.known[f"in_{name}"] == 1 for name in ("TOPIX1000", "OUTSIDE500"))
    rows = (listed, large, large & since, small, small & since)
    print("\n項目ごとの NaN の割合（上場中の日、TOPIX1000 の日、そのうち 2018 年から、OUTSIDE500 の日、そのうち 2018 年から）")
    for part in (panel.known, panel.outcomes):
        for name, values in part.items():
            empty = np.isnan(values)
            print(f"  {name:28}" + "".join(f" {empty[r].mean():7.2%}" for r in rows))


def report_universes(panel: Panel) -> None:
    years = np.array([d.year for d in panel.sessions])
    for name in UNIVERSE_NAMES:
        values = panel.known[f"in_{name}"]
        inside, known = values == 1, ~np.isnan(values).any(axis=1)
        count = inside.sum(axis=1)
        joined, left = (np.append(0, (a & ~b).sum(axis=1)) for a, b in ((inside[1:], inside[:-1]), (inside[:-1], inside[1:])))
        both = known & np.append(False, known[:-1])
        print(f"\n{name}: 決められる日 {known.sum()}（最初は {panel.sessions[int(np.argmax(known))]}）、一度でも入った銘柄 "
              f"{int(inside[known].any(axis=0).sum())}\n| 年 | 銘柄数（年末） | 最小 | 最大 | 1 日に入る数 | 1 日に出る数 | いちばん動いた日の出入り |\n"
              "|---|---|---|---|---|---|---|")
        for year in sorted(set(years[known])):
            day, moved = known & (years == year), both & (years == year)
            print(f"| {year} | {count[day][-1]:,} | {count[day].min():,} | {count[day].max():,} | {joined[moved].mean():.1f} | "
                  f"{left[moved].mean():.1f} | {(joined + left)[moved].max():,} |", flush=True)


def report_delisted(panel: Panel) -> None:
    gone = np.argwhere(panel.outcomes["delisted"] == 1)
    member = panel.known["in_TOPIX1000"] == 1
    listed = ~np.isnan(panel.known["scale"])
    traded = ~np.isnan(panel.known["close"])
    print(f"\n途中で上場が終わった銘柄 {len(gone)}（うち最後の日まで TOPIX1000 {sum(member[r, c] for r, c in gone)}）")
    print("  年ごと", dict(sorted(Counter(panel.sessions[r].year for r, _ in gone).items())))
    silent = [(panel.codes[c], int(r - np.flatnonzero(traded[:r + 1, c])[-1])) for r, c in gone if not traded[r, c]]
    print(f"  最後の日に値の付かなかった銘柄と、空いた日数 {len(silent)}: {silent[:SHOWN]}")
    print(f"  上場中なのに最後の営業日に値の無い銘柄 {[panel.codes[c] for c in np.flatnonzero(listed[-1] & ~traded[-1])]}")
    for name in ("buyable", "sellable"):
        shut = (panel.outcomes[name] == 0) & member
        print(f"  TOPIX1000 の日のうち {name}=0: {int(shut.sum())} マス（{int(member.sum()):,} マス中）")


def compare_adjusted(db: Session, panel: Panel) -> None:
    index = panel.known["index_close"]
    listed = ~np.isnan(panel.known["scale"])
    row_of = {d: i for i, d in enumerate(panel.sessions)}
    shown: dict[str, list] = {}
    pairs = 0
    for j, code in enumerate(panel.codes):
        rows = db.execute(select(DailyPrice.date, DailyPrice.adj_close, DailyPrice.adj_factor)
                          .where(DailyPrice.code == code).order_by(DailyPrice.date)).all()
        at = np.array([row_of[r.date] for r in rows])
        adjusted = np.array([r.adj_close for r in rows], dtype=float)
        ours = index[at, j].astype(float)
        theirs, mine = adjusted[1:] / adjusted[:-1] - 1, ours[1:] / ours[:-1] - 1
        rounding = (1 + theirs) * ROUNDING_YEN * (1 / adjusted[1:] + 1 / adjusted[:-1]) * 1.01 + 1e-6
        pairs += len(mine)
        for k in np.flatnonzero(~(np.abs(theirs - mine) <= rounding)):
            split = rows[k + 1].adj_factor not in (None, 1.0)
            reason = "再上場をまたぐ" if not listed[at[k]:at[k + 1] + 1, j].all() else "分割の日" if split else "その他"
            shown.setdefault(reason, []).append(
                (code, str(rows[k + 1].date), round(float(theirs[k]), 5), round(float(mine[k]), 5)))
    print(f"\n前向きの価格指数と adj_close の日次リターン: {pairs:,} 組のうち、adj_close の丸め（0.1 円）で説明できない食い違い "
          f"{ {reason: len(rows) for reason, rows in shown.items()} }")
    for reason, rows in shown.items():
        print(f"  {reason}: {rows[:SHOWN]}")


def main() -> int:
    with Session(sqlite_readonly_engine(os.environ["PROD_RO_DB"])) as db, tempfile.TemporaryDirectory() as tmp:
        save(build(db), Path(tmp))
        panel = load(Path(tmp))
        print(f"{panel.sessions[0]}〜{panel.sessions[-1]} {len(panel.sessions)} 日 × {len(panel.codes)} 銘柄 "
              f"digest {panel.digest}", flush=True)
        print(f"メモリの最大 {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MB", flush=True)
        report_universes(panel)
        report_items(panel)
        report_delisted(panel)
        compare_adjusted(db, panel)
        compare_index(db, panel)
        print()
        for day in AS_OF_DAYS:
            compare_as_of(db, panel, day)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
