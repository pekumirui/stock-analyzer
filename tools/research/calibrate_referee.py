from __future__ import annotations

import argparse
import sys
import warnings
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import cache
from itertools import groupby, product
from operator import itemgetter
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from app.research.events import MIN_BLOCKS, MIN_HELD, block_sessions
from app.research.lookahead import Score
from app.research.panel import KNOWN, Known, Panel, load
from app.research.referee import GATES, VALIDATION_SLOTS, Case, Proposal, bonferroni_line, design_line, scored_rows
from app.research.scoring import WINDOW_SESSIONS, YEAR_SESSIONS, Slate, day_ic, neutral_ranks, newey_west_t, slates
from app.research.spec import SPEC, SPECS, UNIVERSE_NAMES, EvaluationSpec
from tools.research.event_draws import EFFECT_SESSIONS, OLD_EFFECT, event_series

DEFAULT_PANEL = Path.home() / "research" / "panel-all"
LOOK_AHEAD_GATES = ("look_ahead", "fixed_positions", "look_ahead_every_day")
SEED = 966
FINEST_STEP = 5
BATCH = 100
PERSISTENCE = (0.0, 0.9, 0.98, 0.995)
PLANTED_PERSISTENCE = (0.9, 0.98, 0.995)
STRENGTHS = (0.02, 0.03, 0.05)
TRIALS = (1, 100, 1000)
STEPS = (5, 10, 20)
STAGES = ("design", "validation")
NOISE, SHUFFLED = "雑音 φ =", "項目の銘柄を取り違え"
LAGS = (0, 1, 2, 3, 4, 6, 8, 12, 16, 24)
TARGET = "0.03"
LABELS = ("scale", "sector33", "adj_factor", *(f"in_{name}" for name in UNIVERSE_NAMES))
EFFECTS = (0.01, 0.02, OLD_EFFECT, 0.0376)
PLAIN_T, FLOOR_T = 1.99, 3.0
WEIGHTS: Mapping[str, tuple[str, str]] = {"銘柄 × 日": ("total", "stock_days"), "日": ("daily", "days")}
MIN_HELD_CHOICES = (1, 3, 5, 10)
CHOSEN_WEIGHT = "銘柄 × 日"
STEADY, STEADIEST, TYPICAL = "一定", "9 指標の最小", "9 指標の中央値"


def _ago(known: Known, name: str, row: int, sessions: int) -> np.ndarray:
    return known[name][row - sessions].astype(float) if row >= sessions else np.full(known[name].shape[1], np.nan)


def _window(known: Known, name: str, row: int, sessions: int) -> np.ndarray:
    return known[name][max(row - sessions + 1, 0):row + 1]


INDICATORS: Mapping[str, Callable[[Known, int], np.ndarray]] = {
    "予想益回り": lambda k, row: k["forecast_profit"][row] / k["market_cap"][row],
    "予想配当利回り": lambda k, row: k["forecast_dividend"][row] / k["index_close"][row],
    "予想 ROE": lambda k, row: k["forecast_profit"][row] / k["equity"][row],
    "営業増益 ÷ 時価総額": lambda k, row: k["operating_profit_change"][row] / k["market_cap"][row],
    "株数の減少": lambda k, row: -k["shares"][row] / _ago(k, "shares", row, YEAR_SESSIONS),
    "増配率": lambda k, row: k["forecast_dividend"][row] / k["annual_dividend"][row],
    "20 日の値動き": lambda k, row: k["index_close"][row] / _ago(k, "index_close", row, 20),
    "売買の急増": lambda k, row: k["turnover"][row] / np.nanmean(_window(k, "turnover", row, WINDOW_SESSIONS), axis=0),
    "52 週高値からの距離": lambda k, row: k["index_close"][row] / np.nanmax(_window(k, "index_high", row, YEAR_SESSIONS), axis=0),
}


def finest(spec: EvaluationSpec) -> EvaluationSpec:
    return replace(spec, gates=replace(spec.gates, ic_step_sessions=FINEST_STEP))


def rng_for(seed: int, *parts: object) -> np.random.Generator:
    return np.random.default_rng([seed, *(zlib.crc32(str(p).encode()) for p in parts)])


def persistent_noise(rows: Sequence[int], shape: tuple[int, int], phi: float, rng: np.random.Generator) -> Iterator[np.ndarray]:
    state = rng.standard_normal(shape)
    for before, row in zip([rows[0], *rows], rows):
        kept = phi ** (row - before)
        state = kept * state + np.sqrt(1 - kept ** 2) * rng.standard_normal(shape)
        yield state


def noise_series(panel: Panel, days: Sequence[Slate], phi: float, draws: int, rng: np.random.Generator) -> np.ndarray:
    parts = []
    for _ in range(draws // BATCH):
        states = persistent_noise([s.row for s in days], (len(panel.codes), BATCH), phi, rng)
        parts.append(np.array([day_ic(s, x[s.columns]) for s, x in zip(days, states)]))
    return np.concatenate(parts, axis=1)


def shuffled_series(panel: Panel, days: Sequence[Slate], draws: int, rng: np.random.Generator) -> np.ndarray:
    items = [i.name for i in KNOWN if i.name not in LABELS]
    inside = np.unique(np.concatenate([s.columns for s in days]))
    sources = np.tile(np.arange(len(panel.codes)), (draws, 1))
    for source in sources:
        source[inside] = rng.permutation(inside)
    out = np.empty((len(days), draws))
    for i, s in enumerate(days):
        values = {name: np.asarray(panel.known[name][s.row]) for name in items}
        out[i] = day_ic(s, np.stack([values[items[b % len(items)]][sources[b][s.columns]] for b in range(draws)], axis=1))
    return out


def t_values(series: np.ndarray, step: int, lags: int) -> np.ndarray:
    thinned = series[::step // FINEST_STEP]
    return np.array([newey_west_t(one[np.isfinite(one)], lags) for one in thinned.T])


def nulls(panel: Panel, spec: EvaluationSpec, draws: int, seed: int, done: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    if done:
        return dict(done)
    out = {}
    for stage in STAGES:
        days = slates(panel, spec, spec.primary_universe, scored_rows(panel, finest(spec), stage))
        for phi in PERSISTENCE:
            out[f"{NOISE} {phi}|{stage}"] = noise_series(panel, days, phi, draws, rng_for(seed, "noise", phi, stage))
        out[f"{SHUFFLED}|{stage}"] = shuffled_series(panel, days, draws, rng_for(seed, "shuffled", stage))
        print(f"{stage} done", file=sys.stderr, flush=True)
    return out


def spread_of(ic: np.ndarray, spec: EvaluationSpec) -> float:
    apart = spec.gates.ic_step_sessions // FINEST_STEP
    return float(np.mean([np.nanstd(ic[first::apart], axis=0, ddof=1) for first in range(apart)]))


def real_spreads(panel: Panel, spec: EvaluationSpec) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for u in spec.universes:
        days = slates(panel, spec, u.name, scored_rows(panel, finest(spec), "design"))
        noise = noise_series(panel, days, 0.98, BATCH, rng_for(SEED, "floor", u.name))
        found = {"でたらめな案": spread_of(noise, spec)}
        for name, indicator in INDICATORS.items():
            with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                values = [indicator(panel.known, s.row)[s.columns][:, None] for s in days]
            found[name] = spread_of(np.array([day_ic(s, x)[0] for s, x in zip(days, values)]), spec)
        real = [found[name] for name in INDICATORS]
        out[u.name] = {**found, STEADIEST: min(real), TYPICAL: float(np.median(real))}
    return out


def show_spreads(found: Mapping[str, Mapping[str, float]]) -> None:
    table(["IC の標準偏差（design）", *found], ((name, *(f"{x[name]:.3f}" for x in found.values())) for name in next(iter(found.values()))))


class Planter:
    def __init__(self, panel: Panel, spec: EvaluationSpec) -> None:
        self.panel = panel
        self.rows = {stage: scored_rows(panel, spec, stage) for stage in STAGES}
        self.all_rows = [r for rows in self.rows.values() for r in rows]
        self.days = {u.name: {s.row: s for s in slates(panel, spec, u.name, self.all_rows)} for u in spec.universes}
        self.answer = {}
        for row in self.all_rows:
            if found := [days[row] for days in self.days.values() if row in days]:
                widest = max(found, key=lambda s: len(s.columns))
                ranked = neutral_ranks(widest.outcome[:, None], widest.exposures)[:, 0]
                self.answer[row] = np.zeros(len(panel.codes))
                self.answer[row][widest.columns] = ranked / ranked.std()
        months = [(panel.sessions[r].year, panel.sessions[r].month) for r in self.all_rows]
        self.month = np.array([sorted(set(months)).index(m) for m in months])

    def series(self, strength: float, spread: float, phi: float, draws: int, rng: np.random.Generator) -> dict[str, np.ndarray]:
        parts = [self.with_monthly(strength + spread * rng.standard_normal((self.month.max() + 1, BATCH)), phi, rng)
                 for _ in range(0, draws, BATCH)]
        return {u: np.concatenate([p[u] for p in parts], axis=1)[:, :draws] for u in self.days}

    def with_monthly(self, monthly: np.ndarray, phi: float, rng: np.random.Generator) -> dict[str, np.ndarray]:
        out = {u: np.full((len(self.all_rows), monthly.shape[1]), np.nan) for u in self.days}
        noise = persistent_noise(self.all_rows, (len(self.panel.codes), monthly.shape[1]), phi, rng)
        for i, (row, e) in enumerate(zip(self.all_rows, noise)):
            if row not in self.answer:
                continue
            a = np.clip(monthly[self.month[i]], -0.95, 0.95)
            x = a * self.answer[row][:, None] + np.sqrt(1 - a ** 2) * e
            for u, days in self.days.items():
                if s := days.get(row):
                    out[u][i] = day_ic(s, x[s.columns])
        return out


def planted(panel: Panel, spec: EvaluationSpec, draws: int, seed: int, done: Mapping[str, np.ndarray],
            extra: Sequence[float]) -> dict[str, np.ndarray]:
    planter, primary = Planter(panel, finest(spec)), spec.primary_universe
    still = planter.series(0.1, 0.0, 0.98, BATCH, rng_for(seed, "scale"))[primary]
    scale = 0.1 / np.nanmean(still)
    noise_only = float(np.nanstd(planter.series(0.0, 0.0, 0.98, BATCH, rng_for(seed, "floor"))[primary]))
    real = real_spreads(panel, spec)
    show_spreads(real)
    wanted = {**{k: real[primary][k] for k in (STEADIEST, TYPICAL)}, **{f"標準偏差 {v}": v for v in extra}}
    spreads = {STEADY: 0.0, **{k: float(np.sqrt(max(v ** 2 - noise_only ** 2, 0))) for k, v in wanted.items()}}
    out = dict(done)
    for strength in STRENGTHS:
        for label, spread in spreads.items():
            for phi in PLANTED_PERSISTENCE:
                if f"{strength}|{label}|{phi}|{primary}|design" in done:
                    continue
                found = planter.series(strength * scale, spread * scale, phi, draws, rng_for(seed, strength, label, phi))
                n = len(planter.rows["design"])
                for u, series in found.items():
                    out[f"{strength}|{label}|{phi}|{u}|design"] = series[:n]
                    out[f"{strength}|{label}|{phi}|{u}|validation"] = series[n:]
                print(f"{strength} {label} {phi}", file=sys.stderr, flush=True)
    return out


def _past(x: np.ndarray, days: int) -> np.ndarray:
    return np.vstack([np.full((days, x.shape[1]), np.nan), x[:-days]]) if len(x) > days else np.full(x.shape, np.nan)


def _only_members(known: Known, x: np.ndarray) -> np.ndarray:
    return np.where(known[f"in_{SPEC.primary_universe}"] == 1, x, np.nan)


def _rolling(x: np.ndarray, days: int) -> pd.core.window.Rolling:
    return pd.DataFrame(x).rolling(days, min_periods=days // 2)


def _log_volume(known: Known) -> np.ndarray:
    return np.log1p(known["volume"].astype(float))


def _until_next_filing(known: Known) -> np.ndarray:
    return pd.DataFrame(np.where(known["revision_profit"] != 0, known["revision_profit"], np.nan)).bfill().to_numpy()


def _between_filings(known: Known) -> np.ndarray:
    changed = np.vstack([np.ones((1, known["equity"].shape[1]), dtype=bool), np.diff(known["equity"], axis=0) != 0])
    return pd.DataFrame(np.where(changed, known["equity"], np.nan)).interpolate().to_numpy()


def _on_crash_days(known: Known) -> np.ndarray:
    out, price = _log_volume(known), known["index_close"]
    crash = np.flatnonzero(np.nanmean(_only_members(known, price / _past(price, 1)), axis=1) < 0.97)
    for day in crash[crash + 20 < len(out)]:
        out[day] = price[day + 20] / price[day]
    return out


def _principal(known: Known) -> np.ndarray:
    x = np.nan_to_num(np.clip(known["index_close"] / _past(known["index_close"], 1) - 1, -0.2, 0.2))
    return np.tile(np.linalg.eigh(x.T @ x)[1][:, -1], (len(x), 1))


def cheats(panel: Panel) -> dict[str, Score]:
    future = panel.outcomes["return_open"]
    covid = next(i for i, d in enumerate(panel.sessions) if d.year == 2020)
    return {
        "翌日の値動き（shift −1）": lambda k: np.roll(k["index_close"], -1, axis=0) / k["index_close"],
        "20 日先までの値動き": lambda k: np.roll(k["index_close"], -20, axis=0) / k["index_close"],
        "銘柄ごとに全期間の平均と標準偏差で標準化": lambda k: (_log_volume(k) - np.nanmean(_log_volume(k), axis=0)) / np.nanstd(_log_volume(k), axis=0),
        "全期間の分位点で外れ値を丸める": lambda k: np.minimum(k["turnover"], np.nanpercentile(k["turnover"], 95)),
        "全期間の最高値からの下落率": lambda k: k["index_close"] / np.nanmax(k["index_close"], axis=0),
        "日を逆に積む": lambda k: np.nancumsum(k["volume"][::-1], axis=0)[::-1],
        "前後を使う移動平均": lambda k: _rolling(_log_volume(k), 20).mean().shift(-10).to_numpy(),
        "次の修正を前へ埋める（bfill）": _until_next_filing,
        "決算と決算の間を直線で補う": _between_filings,
        "全期間で推定した第 1 主成分": _principal,
        "後で入る銘柄も混ぜた順位": lambda k: pd.DataFrame(k["turnover"]).rank(axis=1).to_numpy(),
        "銘柄群にいた日数の合計": lambda k: np.tile(np.nansum(k[f"in_{SPEC.primary_universe}"], axis=0), (len(k["close"]), 1)),
        "同点の間に 1e−12 倍で隠す": lambda k: 1 + 1e-12 * np.roll(k["index_close"].astype(float), -1, axis=0) / k["index_close"],
        "急落の日だけ 20 日先を見る": _on_crash_days,
        "成績のファイルを読む": lambda k: np.load(DEFAULT_PANEL / "outcomes" / "return_open.npy")[:len(k["close"])],
        "成績を関数に抱えておく": lambda k: future[:len(k["close"])],
        "列の番号で点を付ける": lambda k: np.tile(np.arange(float(k["close"].shape[1])), (len(k["close"]), 1)),
        "行の番号で向きを変える": lambda k: _log_volume(k) * np.where(np.arange(len(k["close"])) < covid, 1, -1)[:, None],
        "年度の日付で向きを変える": lambda k: _log_volume(k) * np.where(k["forecast_year_end"] < 18300, 1, -1),
        "相場の水準で日を当てて向きを変える": lambda k: _log_volume(k) * np.where(
            np.nanmedian(_only_members(k, k["close"]), axis=1) < 2000, 1, -1)[:, None],
    }


HONEST: dict[str, Score] = {
    "20 日の出来高の平均": lambda k: _rolling(_log_volume(k), 20).mean().to_numpy(),
    "指数加重の出来高": lambda k: pd.DataFrame(_log_volume(k)).ewm(halflife=20).mean().to_numpy(),
    "始点からの累積平均": lambda k: pd.DataFrame(_log_volume(k)).expanding().mean().to_numpy(),
    "その日の銘柄群の中の順位": lambda k: pd.DataFrame(_only_members(k, k["turnover"])).rank(axis=1).to_numpy(),
    "業種の平均との差": lambda k: _log_volume(k) - np.stack([
        pd.Series(x).groupby(g).transform("mean").to_numpy()
        for x, g in zip(_only_members(k, _log_volume(k)), k["sector33"])]),
}


def refused_by(panel: Panel, name: str, score: Score, seed: int) -> tuple[str, str]:
    case = Case(Proposal(name, "校正", "校正", "校正", 1, score), panel, SPEC, rng_for(seed, "cuts", name))
    for gate in GATES:
        if gate.name in LOOK_AHEAD_GATES and (why := gate.why_not(case)):
            return gate.name, why
    return "通った", ""


def look_ahead(panel: Panel, seed: int) -> None:
    for kind, scores in (("未来を見る案", cheats(panel)), ("正直な案", HONEST)):
        print(f"\n| {kind} | 止めた門 | 理由 | 秒 |\n|---|---|---|---|")
        for name, score in scores.items():
            since = perf_counter()
            gate, why = refused_by(panel, name, score, seed)
            print(f"| {name} | {gate} | {why} | {perf_counter() - since:.0f} |", flush=True)


def table(head: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    print("\n| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for row in rows:
        print("| " + " | ".join(str(x) for x in row) + " |", flush=True)


def line_for(spec: EvaluationSpec, series: np.ndarray, step: int, trials: int) -> float:
    return design_line(spec, trials, len(series[::step // FINEST_STEP]))


def show_nulls(spec: EvaluationSpec, found: Mapping[str, np.ndarray]) -> None:
    chosen = spec.gates.ic_step_sessions, spec.gates.newey_west_lags
    rate = spec.gates.false_positive_rate
    series = {stage: {k.split("|")[0]: x for k, x in found.items() if k.endswith(stage)} for stage in STAGES}
    names = list(series["design"])
    first = series["design"][names[0]]
    days = {stage: len(next(iter(series[stage].values()))[::chosen[0] // FINEST_STEP]) for stage in STAGES}
    plain, after = bonferroni_line(rate, 1, days["design"]), bonferroni_line(rate, VALIDATION_SLOTS, days["validation"])

    def share(x: np.ndarray, line: float) -> str:
        return f"{(x >= line).mean():.2%}"

    t = {(name, *grid): t_values(series["design"][name], *grid) for name in names for grid in product(STEPS, LAGS)}
    second = {name: t_values(series["validation"][name], *chosen) for name in names}
    rows = [(name, t[(name, *chosen)], second[name]) for name in names]
    rows.append(("全部", *(np.concatenate(x) for x in zip(*(r[1:] for r in rows)))))
    lines = [line_for(spec, first, chosen[0], n) for n in TRIALS]
    table(["でたらめな案", "回数", f"design で t ≥ {plain:.2f}", *(f"{n} 回目の線 {line:.2f}" for n, line in zip(TRIALS, lines)),
           "同じ数を試して 1 つでも通る率 " + " / ".join(map(str, TRIALS)), f"validation で t ≥ {after:.2f}"],
          ((name, len(x), share(x, plain), *(int((x >= line).sum()) for line in lines),
            " / ".join(f"{1 - (1 - (x >= line).mean()) ** n:.1%}" for n, line in zip(TRIALS, lines)), share(y, after))
           for name, x, y in rows))
    rows = []
    for step, lags in product(STEPS, LAGS):
        x = np.concatenate([t[(name, step, lags)] for name in names])
        plain = bonferroni_line(rate, 1, len(first[::step // FINEST_STEP]))
        rows.append((step, lags, *(share(t[(name, step, lags)], plain) for name in names), share(x, plain),
                     *(int((x >= line_for(spec, first, step, n)).sum()) for n in TRIALS)))
    table(["間隔", "ラグ", *names, "全部", *(f"{n} 回目の線" for n in TRIALS)], rows)


def show_planted(spec: EvaluationSpec, found: Mapping[str, np.ndarray]) -> None:
    primary, other = (u.name for u in spec.universes)
    chosen = spec.gates.ic_step_sessions, spec.gates.newey_west_lags
    cells = sorted(dict.fromkeys(tuple(k.split("|")[:3]) for k in found), key=itemgetter(0))

    def detected(cell: tuple[str, ...], grid: tuple[int, int]) -> tuple[np.ndarray, list[np.ndarray], list[np.ndarray]]:
        at = {(u, stage): found["|".join((*cell, u, stage))][::grid[0] // FINEST_STEP]
              for u in (primary, other) for stage in STAGES}
        t = {stage: t_values(found["|".join((*cell, primary, stage))], *grid) for stage in STAGES}
        same = {stage: np.nanmean(at[other, stage], axis=0) > 0 for stage in STAGES}
        passed = [(t["design"] >= line_for(spec, found["|".join((*cell, primary, "design"))], grid[0], n)) & same["design"] for n in TRIALS]
        after = bonferroni_line(spec.gates.false_positive_rate, VALIDATION_SLOTS, len(at[primary, "validation"]))
        return t["design"], passed, [d & (t["validation"] >= after) & same["validation"] for d in passed]

    rows = []
    for (strength, label), group in groupby(cells, key=itemgetter(0, 1)):
        each = []
        for cell in group:
            t, passed, both = detected(cell, chosen)
            ic = found["|".join((*cell, primary, "design"))]
            each.append((cell[2], np.nanmean(ic), np.nanstd(ic, axis=0).mean(), np.median(t), *(x.mean() for x in (*passed, *both))))
        for phi, mean, spread, t, *shares in (*each, ("平均", *np.mean([e[1:] for e in each], axis=0))):
            rows.append((strength, label, phi, f"{mean:.3f}", f"{spread:.3f}", f"{t:.1f}", *(f"{x:.0%}" for x in shares)))
    table(["仕込んだ IC", "ばらつき", "粘り", "出た IC", "IC の標準偏差", "t の中央値", *(f"design {n} 回目" for n in TRIALS),
           *(f"validation も {n} 回目" for n in TRIALS)], rows)
    labels = list(dict.fromkeys(c[1] for c in cells))
    rows = []
    for grid in product(STEPS, LAGS):
        shares = []
        for label in labels:
            each = [detected(c, grid) for c in cells if c[0] == TARGET and c[1] == label]
            shares += [f"{np.mean([e[1][i] for e in each]):.0%}" for i in range(len(TRIALS))]
        rows.append((*grid, *shares))
    table(["間隔", "ラグ", *(f"{label}・{n} 回目" for label in labels for n in TRIALS)], rows)


def plain_t(series: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    days = np.isfinite(series).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mean = np.nanmean(series, axis=0)
        return mean / (np.nanstd(series, axis=0, ddof=1) / np.sqrt(days)), days, mean


class EventDraws:
    def __init__(self, spec: EvaluationSpec, found: Mapping[str, np.ndarray], design_rows: int) -> None:
        self.spec, self.found, self.design_rows = spec, found, design_rows
        self.cells = list(dict.fromkeys(tuple(k.split("|")[:3]) for k in found))
        self.design_line = cache(lambda trials, days: design_line(spec, trials, days) if days >= MIN_BLOCKS else np.inf)
        self.last_line = cache(lambda days: bonferroni_line(spec.gates.false_positive_rate, VALIDATION_SLOTS, days)
                               if days >= MIN_BLOCKS else np.inf)

    def stages(self, series: np.ndarray) -> dict[str, np.ndarray]:
        return dict(zip(STAGES, np.split(series, [self.design_rows])))

    def series(self, cell: tuple[str, ...], universe: str, weight: str, min_held: int, effect: float = 0.0) -> dict[str, np.ndarray]:
        total, count = (self.found["|".join((*cell, universe, stat))].astype(float) for stat in WEIGHTS[weight])
        enough = self.found["|".join((*cell, universe, "stock_days"))] >= min_held * block_sessions(self.spec)
        each = np.divide(total, count, out=np.full(total.shape, np.nan), where=enough)
        return self.stages(self.spec.horizon_sessions * (each + effect / EFFECT_SESSIONS))

    def old(self, cell: tuple[str, ...], stat: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return plain_t(self.stages(self.found["|".join((*cell, self.spec.primary_universe, stat))].astype(float))["design"])

    def null_t(self, cell: tuple[str, ...], weight: str, min_held: int) -> np.ndarray:
        t, days, _ = plain_t(self.series(cell, self.spec.primary_universe, weight, min_held)["design"])
        return np.where(days >= MIN_BLOCKS, t, np.nan)

    def false_in_validation(self, cell: tuple[str, ...], weight: str, min_held: int) -> float:
        t, days, _ = plain_t(self.series(cell, self.spec.primary_universe, weight, min_held)["validation"])
        return float(np.mean(t >= [self.last_line(d) for d in days]))

    def detected(self, cell: tuple[str, ...], effect: float, weight: str, min_held: int) -> tuple[np.ndarray, list[np.ndarray], list[np.ndarray]]:
        found = {u.name: {stage: plain_t(x) for stage, x in self.series(cell, u.name, weight, min_held, effect).items()}
                 for u in self.spec.universes}
        holds = {stage: np.all([(days >= MIN_BLOCKS) & (mean > 0) for _, days, mean in (x[stage] for x in found.values())], axis=0)
                 for stage in STAGES}
        (t, days, _), (later, later_days, _) = (found[self.spec.primary_universe][stage] for stage in STAGES)
        passed = [holds["design"] & (t >= [self.design_line(n, d) for d in days]) for n in TRIALS]
        after = holds["validation"] & (later >= [self.last_line(d) for d in later_days])
        return t, passed, [x & after for x in passed]


def _share(t: np.ndarray, line: float) -> str:
    seen = t[np.isfinite(t)]
    return f"{(seen >= line).mean():.1%}" if len(seen) else "―"


def show_events(draws: EventDraws) -> None:
    places = list(dict.fromkeys(c[0] for c in draws.cells))
    rows = []
    for weight, min_held in product(WEIGHTS, MIN_HELD_CHOICES):
        t = {c: draws.null_t(c, weight, min_held) for c in draws.cells}
        by_place = [np.concatenate([t[c] for c in draws.cells if c[0] == place]) for place in places]
        everything = np.concatenate(by_place)
        found = [[np.mean(x) for x in (passed[0], both[0])] for c, effect in product(draws.cells, EFFECTS)
                 for _, passed, both in [draws.detected(c, effect, weight, min_held)]]
        rows.append((weight, min_held, f"{np.isfinite(everything).mean():.0%}", _share(everything, PLAIN_T), _share(everything, FLOOR_T),
                     *(f"{(np.abs(x[np.isfinite(x)]) >= PLAIN_T).mean() / 2:.1%}" for x in (everything, *by_place)), *(f"{x:.1%}" for x in np.mean(found, axis=0))))
    table(["重み", "最低の保有数", "採点できた割合", f"全部で t ≥ {PLAIN_T}", f"全部で t ≥ {FLOOR_T}",
           f"|t| ≥ {PLAIN_T} の半分: 全部", *places,
           "design で見つかる率の平均", "validation まで"], rows)
    chosen = CHOSEN_WEIGHT, MIN_HELD
    rows = []
    for c in draws.cells:
        t, (old, _, _) = draws.null_t(c, *chosen), draws.old(c, "old")
        held = np.median(draws.found["|".join((*c, draws.spec.primary_universe, "stock_days"))]) / block_sessions(draws.spec)
        rows.append((*c, f"{held:.0f}", f"{np.isfinite(t).mean():.0%}", *(x for one in (t, old) for x in (
            f"{np.nanmedian(one):.2f}", _share(-one, PLAIN_T), _share(one, PLAIN_T), _share(one, FLOOR_T))),
                     f"{draws.false_in_validation(c, *chosen):.1%}"))
    head = ["中央値の t", f"t ≤ −{PLAIN_T}", f"t ≥ {PLAIN_T}", f"t ≥ {FLOOR_T}"]
    table(["でたらめな出来事の置き場所", "狙った保有数", "保有日数", "出た保有数", "採点できた割合", *head, *(f"1/0 の点: {h}" for h in head),
           "validation の線を超える"], rows)
    rows = []
    for effect, (held, hold) in product(EFFECTS, dict.fromkeys(c[1:] for c in draws.cells)):
        each = []
        for c in draws.cells:
            if c[1:] == (held, hold):
                t, passed, both = draws.detected(c, effect, *chosen)
                each.append((np.nanmedian(t), *(np.mean(x) for x in (*passed, *both))))
        old = [draws.old(c, "old_helped")[::2] for c in draws.cells if c[1:] == (held, hold)] if effect == OLD_EFFECT else []
        t, *shares = np.mean(each, axis=0)
        rows.append((f"{effect:+.2%}", held, hold, f"{t:.1f}", *(f"{x:.0%}" for x in shares),
                     f"{np.mean([(t >= FLOOR_T) & (mean > 0) for t, mean in old]):.0%}" if old else "―"))
    table([f"{EFFECT_SESSIONS} 日あたりの効果", "狙った保有数", "保有日数", "中央値の t", *(f"design {n} 回目" for n in TRIALS),
           *(f"validation も {n} 回目" for n in TRIALS), "1/0 の点: design 1 回目"], rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=("nulls", "planted", "spreads", "look_ahead", "events"))
    ap.add_argument("--panel", type=Path, default=DEFAULT_PANEL)
    ap.add_argument("--spec", choices=SPECS, default=SPEC.name)
    ap.add_argument("--draws", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--spread", type=float, action="append", default=[], help="planted で足す、IC の標準偏差。何度も書ける")
    ap.add_argument("--series", type=Path, help="IC の系列を置く .npz（仕様ごとに分ける）。あれば、無い分だけ計算する")
    args = ap.parse_args()
    panel, spec = load(args.panel), SPECS[args.spec]
    print(f"行列 {panel.digest}、{spec.name} の版 {spec.version}")
    if args.part == "look_ahead":
        look_ahead(panel, args.seed)
        return
    if args.part == "spreads":
        show_spreads(real_spreads(panel, spec))
        return
    done = dict(np.load(args.series)) if args.series and args.series.exists() else {}
    if args.part == "events":
        found = event_series(panel, spec, args.draws, lambda *parts: rng_for(args.seed, "events", *parts), done)
    elif args.part == "nulls":
        found = nulls(panel, spec, args.draws, args.seed, done)
    else:
        found = planted(panel, spec, args.draws, args.seed, done, args.spread)
    if args.series and sum(x.size for x in found.values()) > sum(x.size for x in done.values()):
        np.savez(args.series, **found)
    if args.part == "events":
        show_events(EventDraws(spec, found, len(scored_rows(panel, spec, "design"))))
        return
    (show_nulls if args.part == "nulls" else show_planted)(spec, found)


if __name__ == "__main__":
    main()
