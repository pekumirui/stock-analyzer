from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from app.research.panel import Known, Panel
from app.research.spec import EvaluationSpec

MIN_COVERAGE = 0.5
WINDOW_SESSIONS = 60
YEAR_SESSIONS = 252
MONTH_SESSIONS = 21
EXPLAINED = 1e-6
SAME_DIRECTION = 1e-9


def _mean(window: np.ndarray) -> np.ndarray:
    seen = np.isfinite(window)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(seen, window, 0.0).sum(axis=0, dtype=float) / seen.sum(axis=0)


def _value(known: Known, row: int) -> np.ndarray:
    return known["equity"][row] / known["market_cap"][row]


def _size(known: Known, row: int) -> np.ndarray:
    return known["market_cap"][row]


def _liquidity(known: Known, row: int) -> np.ndarray:
    return _mean(known["turnover"][max(row - WINDOW_SESSIONS + 1, 0):row + 1])


def _volatility(known: Known, row: int) -> np.ndarray:
    price = known["index_close"][max(row - WINDOW_SESSIONS, 0):row + 1].astype(float)
    moves = price[1:] / price[:-1] - 1
    return _mean((moves - _mean(moves)) ** 2)


def _momentum(known: Known, row: int) -> np.ndarray:
    price = known["index_close"]
    if row < YEAR_SESSIONS:
        return np.full(price.shape[1], np.nan)
    return price[row - MONTH_SESSIONS].astype(float) / price[row - YEAR_SESSIONS]


RANKED: Mapping[str, Callable[[Known, int], np.ndarray]] = {
    "value": _value, "size": _size, "volatility": _volatility, "momentum": _momentum, "liquidity": _liquidity,
}
GROUPED = ("sector33",)


def ranks(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, axis=0, kind="stable")
    placed = np.take_along_axis(x, order, axis=0)
    out = np.empty(x.shape)
    np.put_along_axis(out, order, np.arange(float(len(x)))[:, None], axis=0)
    for j in np.flatnonzero((placed[1:] == placed[:-1]).any(axis=0)):
        first, last = (np.searchsorted(placed[:, j], x[:, j], side) for side in ("left", "right"))
        out[:, j] = (first + last - 1) / 2
    return out - (len(x) - 1) / 2


def _ranked_exposure(values: np.ndarray) -> np.ndarray:
    out, seen = np.zeros(len(values)), np.isfinite(values)
    if seen.any():
        out[seen] = ranks(values[seen][:, None])[:, 0] / seen.sum()
    return out


def exposures(known: Known, row: int, columns: np.ndarray, neutralizers: Iterable[str]) -> np.ndarray:
    parts = [np.ones(len(columns))]
    for name in neutralizers:
        if name in GROUPED:
            groups = np.nan_to_num(known[name][row][columns], nan=-1.0)
            parts.extend((groups == g).astype(float) for g in np.unique(groups))
        else:
            with np.errstate(invalid="ignore", divide="ignore"):
                parts.append(_ranked_exposure(np.asarray(RANKED[name](known, row), dtype=float)[columns]))
    return np.stack(parts, axis=1)


def axes(explained_by: np.ndarray) -> np.ndarray:
    size, direction = np.linalg.eigh(explained_by.T @ explained_by)
    keep = size > size[-1] * SAME_DIRECTION
    return direction[:, keep] / np.sqrt(size[keep])


def _residual(x: np.ndarray, explained_by: np.ndarray) -> np.ndarray:
    basis = explained_by @ axes(explained_by)
    return x - basis @ (basis.T @ x)


def neutral_ranks(x: np.ndarray, explained_by: np.ndarray) -> np.ndarray:
    raw = ranks(x)
    left = _residual(raw, explained_by)
    out = ranks(left)
    out[:, (left ** 2).sum(axis=0) <= EXPLAINED * (raw ** 2).sum(axis=0)] = np.nan
    return out


def forward_returns(panel: Panel, spec: EvaluationSpec, rows: Sequence[int]) -> np.ndarray:
    entry = np.asarray(rows, dtype=int) + spec.entry_lag_sessions
    moves, delisted, buyable, sellable = (panel.outcomes[name] for name in ("return_open", "delisted", "buyable", "sellable"))
    gross = np.where((buyable[entry] == 1) & (sellable[entry] == 1), 1.0, np.nan)
    gone = np.zeros(gross.shape, dtype=bool)
    for ahead in range(spec.horizon_sessions):
        gross = np.where(gone, gross, gross * (1.0 + moves[entry + ahead]))
        gone |= delisted[entry + ahead] == 1
    return gross - 1.0


class Slate(NamedTuple):
    row: int
    columns: np.ndarray
    exposures: np.ndarray
    outcome: np.ndarray


def members(known: Known, universe: str, row: int) -> np.ndarray | None:
    listed = known[f"in_{universe}"][row]
    return None if np.isnan(listed).any() else np.flatnonzero(listed == 1)


def slates(panel: Panel, spec: EvaluationSpec, universe: str, rows: Sequence[int]) -> tuple[Slate, ...]:
    out = []
    returns = forward_returns(panel, spec, rows)
    for row, outcome in zip(rows, returns):
        inside = members(panel.known, universe, row)
        if inside is None:
            continue
        columns = inside[np.isfinite(outcome[inside])]
        if len(columns):
            out.append(Slate(row, columns, exposures(panel.known, row, columns, spec.gates.neutralizers), outcome[columns]))
    return tuple(out)


def correlation(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (a * b).sum(axis=0) / np.sqrt((a ** 2).sum(axis=0) * (b ** 2).sum(axis=0))


def day_ic(slate: Slate, scores: np.ndarray) -> np.ndarray:
    seen = np.isfinite(scores)
    out = np.full(scores.shape[1], np.nan)
    whole = seen.all(axis=0)
    groups = [np.flatnonzero(whole), *(np.array([j]) for j in np.flatnonzero(~whole))]
    for group in groups:
        if not len(group):
            continue
        rows = seen[:, group[0]]
        if rows.mean() < MIN_COVERAGE:
            continue
        x = np.concatenate([scores[np.ix_(rows, group)], slate.outcome[rows][:, None]], axis=1)
        neutral = neutral_ranks(x, slate.exposures[rows])
        out[group] = correlation(neutral[:, :-1], neutral[:, -1:])
    return out


def newey_west_t(series: np.ndarray, lags: int) -> float:
    n = len(series)
    if n < 2:
        return float("nan")
    centered = series - series.mean()
    variance = centered @ centered / n
    for lag in range(1, min(lags, n - 1) + 1):
        variance += 2 * (1 - lag / (lags + 1)) * (centered[lag:] @ centered[:-lag]) / n
    return float(series.mean() / np.sqrt(variance / (n - 1))) if variance > 0 else float("nan")


@dataclass(frozen=True)
class Strength:
    mean: float
    std: float
    t: float
    days: int


def strength(series: np.ndarray, lags: int) -> Strength:
    seen = series[np.isfinite(series)]
    if len(seen) < 2:
        return Strength(float("nan"), float("nan"), float("nan"), len(seen))
    return Strength(float(seen.mean()), float(seen.std(ddof=1)), newey_west_t(seen, lags), len(seen))
