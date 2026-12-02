from __future__ import annotations

from collections.abc import Hashable

MAX_ENTRIES = 256

_version: int | None = None
_bodies: dict[Hashable, bytes] = {}


def get(version: int, key: Hashable) -> bytes | None:
    return _bodies.get(key) if version == _version else None


def put(version: int, key: Hashable, body: bytes) -> None:
    global _version
    if version != _version or len(_bodies) >= MAX_ENTRIES:
        _bodies.clear()
        _version = version
    _bodies[key] = body


def clear() -> None:
    global _version
    _bodies.clear()
    _version = None
