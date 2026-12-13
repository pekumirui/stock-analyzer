from __future__ import annotations

import json

CURRENT_KEYS = {"net_sales": "FSales", "operating_profit": "FOP", "ordinary_profit": "FOdP",
                "profit": "FNP", "eps": "FEPS"}
NEXT_KEYS = {"net_sales": "NxFSales", "operating_profit": "NxFOP", "ordinary_profit": "NxFOdP",
             "profit": "NxFNp", "eps": "NxFEPS"}
HALF_SUFFIX = "2Q"

Bounds = list[float]


def midpoint(lower: float, upper: float) -> float:
    return round((lower + upper) / 2, 4)


def point_or_midpoint(sides: dict[str, float]) -> tuple[float | None, Bounds | None]:
    if "point" in sides:
        return sides["point"], None
    if "lower" in sides and "upper" in sides:
        bounds = [sides["lower"], sides["upper"]]
        return midpoint(*bounds), bounds
    return None, None


def raw_with_ranges(raw_json: str | None, ranges: dict[str, Bounds] | None) -> dict:
    try:
        raw = json.loads(raw_json) if raw_json else {}
    except ValueError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    for key, bounds in (ranges or {}).items():
        if raw.get(key) in (None, ""):
            raw[key] = midpoint(*bounds)
    return raw


def parse_raw(s) -> dict:
    return raw_with_ranges(getattr(s, "raw_json", None), getattr(s, "forecast_ranges", None))


def bounds_of(s, keys: dict[str, str]) -> dict[str, Bounds]:
    ranges = getattr(s, "forecast_ranges", None) or {}
    return {item: list(ranges[key]) for item, key in keys.items() if key in ranges}


def half_keys(keys: dict[str, str]) -> dict[str, str]:
    return {item: key + HALF_SUFFIX for item, key in keys.items()}
