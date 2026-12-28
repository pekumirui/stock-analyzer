from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

import numpy as np

from app.research.events import MIN_BLOCKS
from app.research.scoring import strength


def pooled(blocks: np.ndarray, spreads: Sequence[float]) -> np.ndarray:
    each = blocks / np.asarray(spreads, dtype=float)[:, None]
    seen = np.isfinite(each)
    return np.where(seen.any(axis=0), np.where(seen, each, 0.0).sum(axis=0) / np.maximum(seen.sum(axis=0), 1), np.nan)


def holds(pools: Mapping[str, np.ndarray], primary: str, line: Callable[[int], float], lags: int) -> bool:
    found = {universe: strength(series, lags) for universe, series in pools.items()}
    if any(s.days < MIN_BLOCKS for s in found.values()):
        return False
    return found[primary].t >= line(found[primary].days) and all(s.mean > 0 for s in found.values())
