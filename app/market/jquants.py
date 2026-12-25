import time
import threading
from collections import deque

import httpx

from .. import config


class RateLimiter:
    def __init__(self, max_per_min: int):
        self.max = max_per_min
        self.calls: deque[float] = deque()
        self.lock = threading.Lock()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            while self.calls and now - self.calls[0] > 60:
                self.calls.popleft()
            if len(self.calls) >= self.max:
                sleep_for = 60 - (now - self.calls[0]) + 0.05
                time.sleep(max(sleep_for, 0))
                now = time.monotonic()
                while self.calls and now - self.calls[0] > 60:
                    self.calls.popleft()
            self.calls.append(time.monotonic())


class JQuantsClient:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or config.JQUANTS_API_KEY
        if not self.api_key:
            raise RuntimeError(
                "JQUANTS_API_KEY が未設定です。\n"
                "https://jpx-jquants.com のダッシュボードでAPIキーを発行し .env に記入してください。"
            )
        self._limiters = {
            "default": RateLimiter(config.RATE_LIMIT_PER_MIN),
            "fins": RateLimiter(config.RATE_LIMIT_FINS_PER_MIN),
        }
        self._client = httpx.Client(
            base_url=config.JQUANTS_BASE,
            headers={"x-api-key": self.api_key},
            timeout=60,
        )

    def close(self):
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _bucket(self, path: str) -> str:
        return "fins" if path.startswith("/fins/") else "default"

    def get(self, path: str, params: dict) -> dict:
        limiter = self._limiters[self._bucket(path)]
        for attempt in range(6):
            limiter.acquire()
            r = self._client.get(path, params=params)
            if r.status_code == 429:
                wait = min(60, 5 * 2 ** attempt)
                print(f"  429 Too Many Requests → {wait}秒待機して再試行 ({path})")
                time.sleep(wait)
                continue
            if r.status_code in (500, 502, 503, 504):
                time.sleep(min(30, 2 ** attempt))
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"リトライ上限に達しました: {path} {params}")

    def get_all(self, path: str, params: dict | None = None) -> list[dict]:
        params = dict(params or {})
        out: list[dict] = []
        while True:
            data = self.get(path, params)
            out.extend(data.get("data", []))
            pk = data.get("pagination_key")
            if not pk:
                return out
            params["pagination_key"] = pk

    def equities_master(self, date: str | None = None, code: str | None = None) -> list[dict]:
        p = {}
        if date: p["date"] = date
        if code: p["code"] = code
        return self.get_all("/equities/master", p)

    def bars_daily(self, date: str | None = None, code: str | None = None,
                   from_: str | None = None, to: str | None = None) -> list[dict]:
        p = {}
        if date: p["date"] = date
        if code: p["code"] = code
        if from_: p["from"] = from_
        if to: p["to"] = to
        return self.get_all("/equities/bars/daily", p)

    def valuation(self, date: str) -> list[dict]:
        return self.get_all("/equities/valuation", {"date": date})

    def bulk_files(self, endpoint: str) -> list[dict]:
        return self.get_all("/bulk/list", {"endpoint": endpoint})

    def bulk_url(self, key: str) -> str:
        return self.get("/bulk/get", {"key": key})["url"]

    def topix(self, from_: str | None = None, to: str | None = None) -> list[dict]:
        p = {}
        if from_: p["from"] = from_
        if to: p["to"] = to
        return self.get_all("/indices/bars/daily/topix", p)

    def fins_summary(self, date: str | None = None, code: str | None = None) -> list[dict]:
        p = {}
        if date: p["date"] = date
        if code: p["code"] = code
        return self.get_all("/fins/summary", p)

    def fins_earnings_date(self, pub_date: str) -> list[dict]:
        return self.get_all("/fins/earnings-date", {"date": pub_date})

    def margin_alert(self, pub_date: str) -> list[dict]:
        return self.get_all("/markets/margin-alert", {"date": pub_date})

    def margin_interest(self, date: str | None = None, published_date: str | None = None) -> list[dict]:
        p = {}
        if date: p["date"] = date
        if published_date: p["published_date"] = published_date
        return self.get_all("/markets/margin-interest", p)

    def index_bars(self, date: str) -> list[dict]:
        return self.get_all("/indices/bars/daily", {"date": date})

    def short_ratio(self, date: str) -> list[dict]:
        return self.get_all("/markets/short-ratio", {"date": date})

    def short_sale_report(self, disc_date: str) -> list[dict]:
        return self.get_all("/markets/short-sale-report", {"disc_date": disc_date})

    def calendar(self, from_: str, to: str) -> list[dict]:
        return self.get_all("/markets/calendar", {"from": from_, "to": to})

    def trading_days(self, from_: str, to: str) -> list[str]:
        try:
            rows = self.calendar(from_, to)
            days = [r["Date"] for r in rows if str(r.get("HolDiv")) == "1"]
        except Exception as exc:
            raise RuntimeError(f"CALENDAR_EMPTY: {exc}") from exc
        if not days:
            raise RuntimeError("CALENDAR_EMPTY: no HolDiv=='1' trading days")
        return sorted(days)
