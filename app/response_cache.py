from __future__ import annotations

import gzip
import threading
from collections.abc import Callable, Hashable

from fastapi import Request, Response

from .config import GZIP_MINIMUM_SIZE
from .db import data_version


class ResponseCache:
    def __init__(self, max_entries: int) -> None:
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._bodies: dict[Hashable, tuple[tuple[int, int], bytes, bytes | None]] = {}

    def response(self, request: Request, key: Hashable, build: Callable[[], bytes]) -> Response:
        body, packed = self._bodies_for(key, build)
        if packed is not None and "gzip" in request.headers.get("Accept-Encoding", ""):
            return Response(packed, media_type="application/json",
                            headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        return Response(body, media_type="application/json")

    def _bodies_for(self, key: Hashable, build: Callable[[], bytes]) -> tuple[bytes, bytes | None]:
        version = data_version()
        hit = self._bodies.get(key)
        if version is not None and hit is not None and hit[0] == version:
            return hit[1], hit[2]
        body = build()
        packed = gzip.compress(body, compresslevel=9) if len(body) >= GZIP_MINIMUM_SIZE else None
        if version is not None:
            with self._lock:
                for stale in [k for k, v in self._bodies.items() if v[0] != version]:
                    del self._bodies[stale]
                self._bodies[key] = (version, body, packed)
                while len(self._bodies) > self.max_entries:
                    del self._bodies[next(iter(self._bodies))]
        return body, packed
