from __future__ import annotations

import argparse
import sys
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.research.panel import Benchmarks, Outcomes, Panel, load
from app.research.portfolio import (CORE, SESSIONS_A_YEAR, Costs, Market, Picks, Style, Summary, Tilt, View, centred_ranks,
                                    mean_ranks, simulate)
from app.research.spec import SPEC, UNIVERSE_NAMES, CostTier, EvaluationSpec

SEED = 967
STRENGTHS = (0.0, 0.03, 0.05)
NOISE_KEPT_AFTER_HORIZON = 0.8
INDICATORS = {"利益利回り": 1, "純資産倍率の逆数": 1, "予想の修正 60 日": 1, "営業増益": 1, "値動きの荒さ 60 日": -1,
              "20 日リターン": -1}
SURVEY = {"超過": 0.007, "追跡誤差": 0.026, "指数に対する最大の負け幅": -0.049}
PLENTY = 10 ** 12
COSTLESS = replace(SPEC, cost_tiers=(CostTier(0, 0.0),), impact_coefficient=0.0)
CLOSEST = 30_000_000
LARGE = {u.name for u in SPEC.universes}


def _picks(names: int, share: float) -> tuple[str, Style]:
    return f"芯 {1 - share:.0%} + {names} 銘柄" if share < 1 else f"個別だけ {names} 銘柄", Picks(names, share)


TILTS: Mapping[str, Style] = {f"全銘柄を傾ける ±{100 * a:g}%": Tilt(a) for a in (0.002, 0.005, 0.01, 0.02, 0.05)}
STYLES = {**TILTS, **dict([_picks(20, 0.5), _picks(30, 0.7), _picks(50, 0.5), _picks(50, 0.8), _picks(50, 1.0)])}
CLOSER_STYLES = {**TILTS, **dict(_picks(names, share) for share in (0.5, 0.7, 1.0) for names in (10, 20, 30, 50))}
SMALL_STYLES = {**dict(_picks(names, share) for share in (0.5, 1.0) for names in (20, 30, 50)), **TILTS}
RECOMMENDED: Mapping[int, tuple[Style, Style]] = {
    10_000_000: (Picks(20, 0.5), Picks(20, 0.5, 3)),
    30_000_000: (Tilt(0.05), Tilt(0.05, 0.03)),
    100_000_000: (Tilt(0.01), Tilt(0.01, 0.01)),
    1_000_000_000: (Tilt(0.005), Tilt(0.005, 0.01)),
}


@dataclass(frozen=True)
class SurveyTilt:
    slope: float
    uses_core = False

    def tranche(self, view: View, number: int) -> np.ndarray:
        rank = np.nan_to_num(centred_ranks(np.where(view.member, view.score, np.nan)))
        raw = np.maximum(view.index_weight + self.slope * rank, 0) * view.member
        return raw / raw.sum() / len(view.tranches)


def check_index(panel: Panel) -> None:
    stage = SPEC.stage("design")
    print("\n### 点数がゼロのとき、時価総額の重みの成績に合うか\n")
    print("| 銘柄群 | 時価総額の重みとの差（年率） | 同じく追跡誤差 | 配当込みTOPIX との差（年率） | 同じく追跡誤差 |")
    print("|---|---|---|---|---|")
    for universe in (u.name for u in SPEC.universes):
        market = Market(panel, universe)
        record = simulate(market, np.zeros(panel.known["close"].shape), Tilt(0.001), PLENTY, first=stage.first, last=stage.last,
                          spec=COSTLESS)
        start, stop = market.rows(stage.first, stage.last)
        returns = np.nan_to_num(panel.outcomes["return_close"][:, market.columns])
        ideal = np.array([market.index_weight(row) @ returns[row] for row in range(start + 1, stop - 1)])
        gap = record.returns[1:] - ideal
        s = record.summary()
        print(f"| {universe} | {gap.mean() * SESSIONS_A_YEAR:+.2%} | {gap.std() * SESSIONS_A_YEAR ** 0.5:.2%} | "
              f"{s.yearly_excess:+.2%} | {s.tracking_error:.2%} |")


def _over_past(values: np.ndarray, sessions: int) -> np.ndarray:
    run = np.cumsum(np.nan_to_num(values), axis=0, dtype=float)
    run[sessions:] -= run[:-sessions].copy()
    return run


def survey_scores(panel: Panel) -> list[np.ndarray]:
    k = panel.known
    cap = k["market_cap"].astype(float)
    close = k["index_close"].astype(float)
    change = np.vstack([np.full((1, close.shape[1]), np.nan), close[1:] / close[:-1] - 1])
    mean = _over_past(change, 60) / 60
    rough = np.sqrt(np.maximum(_over_past(change ** 2, 60) / 60 - mean ** 2, 0))
    last = np.vstack([np.full((20, close.shape[1]), np.nan), close[20:] / close[:-20] - 1])
    raw = (k["forecast_profit"] / cap, k["equity"] / cap, _over_past(k["revision_profit"], 60) / cap,
           k["operating_profit_change"] / cap, rough, last)
    return [sign * values for sign, values in zip(INDICATORS.values(), raw)]


def survey_market(panel: Panel) -> Market:
    price_only = replace(
        panel, outcomes=Outcomes({**panel.outcomes, "dividend": np.zeros_like(panel.outcomes["dividend"])}),
        benchmarks=Benchmarks({**panel.benchmarks, "topix_tr": panel.benchmarks["topix"]}))
    return Market(price_only, "TOPIX1000")


def replicate(panel: Panel) -> None:
    market = survey_market(panel)
    score = np.full(panel.known["close"].shape, np.nan)
    score[:, market.columns] = mean_ranks([s[:, market.columns] for s in survey_scores(panel)], market.member)
    flat = replace(SPEC, cost_tiers=(CostTier(0, 10.0),), impact_coefficient=0.0, tranches=1)
    first = date(2020, 1, 1)
    record = simulate(market, score, SurveyTilt(0.003), PLENTY, first=first, last=panel.sessions[-1], spec=flat, fill="close")
    s = record.summary()
    print("\n### 試作の再現（調査で成績を見た 6 指標。TOPIX1000、片道 10bp、配当なし、終値で約定）\n")
    print("| | 調査 | ここ |\n|---|---|---|")
    for name, ours in zip(SURVEY, (s.yearly_excess, s.tracking_error, s.worst_relative_drawdown)):
        print(f"| {name} | {SURVEY[name]:+.1%} | {ours:+.2%} |")
    print(f"\n回転 年 {s.yearly_turnover:.0%}、保有 {s.names:.0f} 銘柄、年ごと {({y: f'{v:+.1%}' for y, v in s.excess_by_year.items()})}")
    rows = range(market.rows(first, first)[0], len(score), 20)
    ranks = [centred_ranks(np.where(market.member[row], score[row, market.columns], np.nan)) for row in rows]
    kept = [np.corrcoef(a[ok], b[ok])[0, 1] for a, b in zip(ranks, ranks[1:]) if (ok := np.isfinite(a) & np.isfinite(b)).any()]
    print(f"点数の順位の、20 営業日後との相関 {np.mean(kept):.2f}")


def through_design(panel: Panel, spec: EvaluationSpec) -> Panel:
    return panel.head(bisect_right(panel.sessions, spec.stage("design").last) + spec.entry_lag_sessions + spec.horizon_sessions)


class Planted:
    def __init__(self, market: Market, spec: EvaluationSpec, strengths: Sequence[float] = STRENGTHS,
                 kept_after_horizon: float = NOISE_KEPT_AFTER_HORIZON) -> None:
        self.strengths = strengths
        ahead = np.log1p(np.nan_to_num(market.panel.outcomes["return_open"][:, market.columns]).astype(float))
        run = np.vstack([np.zeros((1, ahead.shape[1])), np.cumsum(ahead, axis=0)])
        rows = np.arange(len(ahead))
        first, last = (np.minimum(rows + n, len(ahead))
                       for n in (spec.entry_lag_sessions, spec.entry_lag_sessions + spec.horizon_sessions))
        self.market = market
        self.spec = spec
        self.stage = spec.stage("design")
        self.future = self._ranked(run[last] - run[first])
        self.keep = kept_after_horizon ** (1 / spec.horizon_sessions)

    def _ranked(self, values: np.ndarray) -> np.ndarray:
        member = self.market.member
        return np.stack([np.nan_to_num(centred_ranks(np.where(m, v, np.nan))) for m, v in zip(member, values)]) * 12 ** 0.5

    def _drifting(self, rng: np.random.Generator, columns: int) -> np.ndarray:
        noise = rng.standard_normal((len(self.future), columns))
        for row in range(1, len(noise)):
            noise[row] = self.keep * noise[row - 1] + (1 - self.keep ** 2) ** 0.5 * noise[row]
        return noise

    def scores(self, seed: int, sector_share: float = 0.0) -> Iterator[np.ndarray]:
        rng = np.random.default_rng([SEED, seed])
        noise = self._drifting(rng, self.future.shape[1])
        if sector_share:
            sector = np.nan_to_num(self.market.sector).astype(int)
            shared = np.take_along_axis(self._drifting(rng, sector.max() + 1), sector, axis=1)
            noise = sector_share ** 0.5 * shared + (1 - sector_share) ** 0.5 * noise
        for strength in self.strengths:
            out = np.full((len(noise), len(self.market.panel.codes)), np.nan)
            out[:, self.market.columns] = strength * self.future + (1 - strength ** 2) ** 0.5 * noise
            yield out

    def measured_ic(self, scores: np.ndarray) -> float:
        first, stop = self.market.rows(self.stage.first, self.stage.last)
        ranked = [(centred_ranks(np.where(self.market.member[r], scores[r, self.market.columns], np.nan)), self.future[r])
                  for r in range(first, min(stop, len(self.future) - self.spec.entry_lag_sessions - self.spec.horizon_sessions), 5)]
        return float(np.mean([np.corrcoef(a[ok], b[ok])[0, 1] for a, b in ranked if (ok := np.isfinite(a)).any()]))


@dataclass(frozen=True)
class Trial:
    summaries: Mapping[float, list[Summary]]
    excess: Mapping[float, list[float]]

    def mean(self, strength: float, name: str) -> float:
        return float(np.mean([getattr(s, name) for s in self.summaries[strength]]))

    def carried(self, strength: float) -> tuple[float, float]:
        gains = np.subtract(self.excess[strength], self.excess[0.0])
        return float(gains.mean()), float(gains.std(ddof=1) / len(gains) ** 0.5)

    def net_ir(self, strength: float) -> float:
        paid = self.mean(strength, "yearly_cost") + self.mean(strength, "core_share") * CORE.yearly_expense
        return (self.carried(strength)[0] - paid) / self.mean(strength, "tracking_error")


def trials(planted: Planted, styles: Mapping[str, Style], capital: int, seeds: int, sector_share: float = 0.0,
           **options) -> dict[str, Trial]:
    found = {name: Trial({s: [] for s in STRENGTHS}, {s: [] for s in STRENGTHS}) for name in styles}
    for seed in range(seeds):
        for strength, scores in zip(STRENGTHS, planted.scores(seed, sector_share)):
            for name, style in styles.items():
                record = simulate(planted.market, scores, style, capital, first=planted.stage.first, last=planted.stage.last,
                                  spec=planted.spec, **options)
                found[name].summaries[strength].append(record.summary())
                found[name].excess[strength].append(float(record.excess.mean()) * SESSIONS_A_YEAR)
    return found


HEAD = ("組入れ", "点数なしの超過", "超過 0.03", "超過 0.05", "IR 0.03", "IR 0.05", "伝わった分 0.03", "伝わった分 0.05", "費用", "正味 IR 0.03",
        "正味 IR 0.05", "追跡誤差", "回転", "銘柄数", "芯", "現金", "1 回の注文", "薄い段の売買", "薄い段の費用")


def show(found: Mapping[str, Trial]) -> None:
    print(f"| {' | '.join(HEAD)} |\n|{'---|' * len(HEAD)}")
    for name, t in found.items():
        cells = [name, *(f"{t.mean(s, 'yearly_excess'):+.1%}" for s in STRENGTHS),
                 *(f"{t.mean(s, 'information_ratio'):.2f}" for s in STRENGTHS[1:]),
                 *(f"{gain:+.1%} ± {error:.1%}" for gain, error in map(t.carried, STRENGTHS[1:])),
                 f"{t.mean(0.03, 'yearly_cost'):.2%}", *(f"{t.net_ir(s):.2f}" for s in STRENGTHS[1:]),
                 f"{t.mean(0.03, 'tracking_error'):.1%}", f"{t.mean(0.03, 'yearly_turnover'):.0%}", f"{t.mean(0.03, 'names'):.0f}",
                 f"{t.mean(0.03, 'core_share'):.0%}", f"{t.mean(0.03, 'cash_share'):.1%}",
                 f"{t.mean(0.03, 'orders_a_turn'):.0f}", f"{t.mean(0.03, 'thinnest_traded_share'):.0%}",
                 f"{t.mean(0.03, 'thinnest_cost_share'):.0%}"]
        print(f"| {' | '.join(cells)} |", flush=True)


def compare_styles(planted: Planted, capitals: tuple[int, ...], seeds: int) -> None:
    measured = [[planted.measured_ic(s) for s in planted.scores(seed)] for seed in range(seeds)]
    every = planted.spec.horizon_sessions // planted.spec.tranches
    print(f"\n### 組入れの形（{planted.market.universe}、{planted.stage.first}〜{planted.stage.last}、"
          f"{every} 営業日ごとに {planted.spec.tranches} 分の 1 を入替、乱数 {seeds} 通り）\n")
    print(f"測った IC の平均 {np.mean(measured, axis=0).round(4).tolist()}、"
          f"乱数ごとのばらつき {np.std(measured, axis=0, ddof=1).round(4).tolist()}")
    for capital in capitals:
        print(f"\n資金 {capital:,} 円\n")
        styles = SMALL_STYLES if planted.market.universe not in LARGE else CLOSER_STYLES if capital == CLOSEST else STYLES
        show(trials(planted, styles, capital, seeds))


def compare_assumptions(planted: Planted, capitals: tuple[int, ...], seeds: int) -> None:
    print(f"\n### 勧める形の感度（乱数 {seeds} 通り）")
    for capital in (c for c in capitals if c in RECOMMENDED):
        free, capped = RECOMMENDED[capital]
        print(f"\n資金 {capital:,} 円、{capped}\n")
        cases = {"始値で約定": (capped, {}), "費用 2 倍": (capped, {"cost_multiplier": 2.0}), "終値で約定": (capped, {"fill": "close"}),
                 "点数の半分が業種で共通、上限あり": (capped, {"sector_share": 0.5}), "同じ、上限なし": (free, {"sector_share": 0.5})}
        show({label: trials(planted, {label: style}, capital, seeds, **options)[label]
              for label, (style, options) in cases.items()})


def small_orders(panel: Panel) -> None:
    market = Market(panel, "TOPIX1000")
    thin = market.member & (market.turnover >= 5e7) & (market.turnover < 1e8)
    spread, impact = Costs.of(market.turnover[thin], market.sigma[thin], SPEC, 1.0).split(np.full(int(thin.sum()), 1e6))
    total = spread + impact
    print(f"\n売買代金 5,000 万〜1 億円の銘柄（TOPIX1000 に入っている {len(total):,} 銘柄日）へ 100 万円の注文を 1 回出す費用: "
          f"中央値 {np.median(total):,.0f} 円（{np.median(total) / 100:.0f}bp。気配の開き {np.median(spread):,.0f} 円、値動きへの影響 "
          f"{np.median(impact):,.0f} 円）、9 割は {np.percentile(total, 90):,.0f} 円以下")


SECTIONS = ("index", "replicate", "orders", "styles", "assumptions")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="組入れの形を、でたらめな点数と、強さの分かる信号を仕込んだ点数だけで比べる")
    ap.add_argument("--panel", type=Path, default=Path.home() / "research" / "panel-all")
    ap.add_argument("--universe", default=SPEC.primary_universe, choices=UNIVERSE_NAMES)
    ap.add_argument("--tranches", type=int, action="append", help="何回に分けて入れ替えるか。1 なら 20 営業日ごとに全部。何度も書ける")
    ap.add_argument("--capital", type=int, action="append", help="資金（円）。何度も書ける")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--only", choices=SECTIONS, action="append")
    args = ap.parse_args(argv)
    wanted, capitals = args.only or SECTIONS, tuple(args.capital or SPEC.capitals_yen)
    panel = load(args.panel)
    print(f"行列 {panel.digest}、SPEC 版 {SPEC.version}")
    for name, check in (("index", check_index), ("replicate", replicate), ("orders", small_orders)):
        if name in wanted:
            check(panel)
    if {"styles", "assumptions"} & {*wanted}:
        market = Market(panel if args.universe in LARGE else through_design(panel, SPEC), args.universe)
        for tranches in args.tranches or [SPEC.tranches]:
            planted = Planted(market, replace(SPEC, tranches=tranches))
            for name, compare in (("styles", compare_styles), ("assumptions", compare_assumptions)):
                if name in wanted:
                    compare(planted, capitals, args.seeds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
