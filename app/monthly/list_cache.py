from __future__ import annotations

from datetime import date

_cache: dict[tuple[int, date], list[dict]] = {}


def get(version: int, today: date) -> list[dict] | None:
    return _cache.get((version, today))


def put(version: int, today: date, payload: list[dict]) -> None:
    _cache.clear()
    _cache[(version, today)] = payload


def clear() -> None:
    _cache.clear()
