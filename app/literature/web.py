from __future__ import annotations

import re
import time
from collections.abc import Callable
from html import unescape

import httpx

USER_AGENT = "stock-analyzer (personal research)"
INTERVAL_SEC = 3.0
ATTEMPTS = 3
RETRY_WAIT_SEC = 20.0
BUSY_WAIT_SEC = 300.0
MAX_BUSY_WAIT_SEC = 900.0
MAX_BUSY_WAITS = 4
MAX_BYTES = 60 * 1024 * 1024
WIRE_HEADERS = ("content-encoding", "content-length", "transfer-encoding")


class Blocked(Exception):
    pass


class FetchError(Exception):
    pass


class TooLarge(FetchError):
    pass


def _asked_to_wait(response: httpx.Response) -> float:
    raw = response.headers.get("retry-after", "")
    return min(float(raw), MAX_BUSY_WAIT_SEC) if raw.isdigit() else BUSY_WAIT_SEC


class Site:
    def __init__(self, client: httpx.Client, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.sleep = sleep
        self.clock = clock
        self.blocked: str | None = None
        self._next = 0.0
        self._busy_waits = 0

    def rest(self) -> None:
        self._next = self.clock() + INTERVAL_SEC

    def _once(self, url: str, params: dict[str, str | int] | None, max_bytes: int) -> httpx.Response:
        wait = self._next - self.clock()
        if wait > 0:
            self.sleep(wait)
        try:
            with self.client.stream("GET", url, params=params) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise TooLarge(f"{max_bytes} バイトを超えた {url}")
                headers = {k: v for k, v in response.headers.items() if k not in WIRE_HEADERS}
                return httpx.Response(response.status_code, headers=headers, content=bytes(body), request=response.request)
        finally:
            self.rest()

    def _patient(self, url: str, params: dict[str, str | int] | None, max_bytes: int) -> httpx.Response:
        while True:
            response = self._once(url, params, max_bytes)
            if response.status_code != httpx.codes.TOO_MANY_REQUESTS or self._busy_waits == MAX_BUSY_WAITS:
                return response
            self._busy_waits += 1
            wait = _asked_to_wait(response)
            print(f"wait {wait:.0f}s 429 {response.request.url.host}", flush=True)
            self.sleep(wait)

    def get(self, url: str, params: dict[str, str | int] | None = None,
            complete: Callable[[httpx.Response], bool] = lambda _: True, *, max_bytes: int = MAX_BYTES) -> httpx.Response:
        if self.blocked:
            raise Blocked(self.blocked)
        reason = ""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                response = self._patient(url, params, max_bytes)
            except httpx.TransportError as e:
                reason = type(e).__name__
            else:
                if response.status_code in (403, 429):
                    self.blocked = f"{response.status_code} {response.request.url.host}"
                    raise Blocked(self.blocked)
                if response.status_code == 404 or (response.is_success and complete(response)):
                    return response
                reason = str(response.status_code) if not response.is_success else "中身が欠けている"
            if attempt < ATTEMPTS:
                self.sleep(RETRY_WAIT_SEC * attempt)
        raise FetchError(f"{reason} {url}")


def plain(markup: str) -> str:
    return " ".join(unescape(re.sub(r"</?[A-Za-z][^<>]*>", "", markup)).split())


def http_client() -> httpx.Client:
    return httpx.Client(timeout=90.0, follow_redirects=True, headers={"User-Agent": USER_AGENT})
