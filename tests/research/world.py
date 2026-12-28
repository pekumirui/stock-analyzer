from __future__ import annotations

from dataclasses import replace

import numpy as np

from app.research.panel import BENCHMARKS, Benchmarks, Known, Outcomes, Panel


def tradable(panel: Panel) -> Panel:
    moves = np.asarray(panel.outcomes["return_open"], dtype=float)
    price = 1000 * np.cumprod(1 + np.vstack([np.zeros(moves.shape[1]), moves[:-1]]), axis=0)
    level = 1000 * np.cumprod(1 + np.append(0, moves[:-1].mean(axis=1)))
    ones, rng = np.ones(moves.shape), np.random.default_rng(974)
    member = np.any([panel.known[name] == 1 for name in panel.known if name.startswith("in_")], axis=0)
    known = {
        "scale": ones, "adj_factor": ones, "turnover": 3e9 * ones, "in_COMBINED": member, "shares": ones,
        **{name: ones * rng.uniform(1e9, 2e9, moves.shape[1]) for name in ("equity", "forecast_profit", "forecast_operating_profit")},
        "forecast_dividend": ones, "revision_profit": 0 * ones, "revision_operating_profit": 0 * ones,
        **panel.known, "open": price, "close": price, "index_close": price}
    return replace(
        panel, known=Known({k: np.asarray(v, dtype=np.float32) for k, v in known.items()}),
        outcomes=Outcomes({"dividend": np.zeros(moves.shape, np.float32), **panel.outcomes}),
        benchmarks=Benchmarks({item.name: level for item in BENCHMARKS}))
