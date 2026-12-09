from __future__ import annotations

import time

import httpx

from app import config

RETRIES = 5
DAILY_REMAINING = "x-ratelimit-daily-remaining"


class DailyLimit(RuntimeError):
    pass


class Unavailable(RuntimeError):
    pass


def client(timeout: float = 60) -> httpx.Client:
    if not config.IRBANK_API_KEY:
        raise ValueError("IRBANK_API_KEY が無いので IRBANK の API は使えない")
    return httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {config.IRBANK_API_KEY}"},
                        follow_redirects=True)


def pdf_url(doc_id: str) -> str:
    return f"{config.IRBANK_API_BASE}/disclosures/{doc_id}/pdf"


def get(http: httpx.Client, url: str, params: dict | None = None) -> httpx.Response:
    for attempt in range(RETRIES):
        r = http.get(url, params=params)
        if r.status_code == 429:
            if r.headers.get(DAILY_REMAINING) == "0":
                raise DailyLimit(f"http=429 {DAILY_REMAINING}=0")
            time.sleep(int(r.headers.get("retry-after") or 60))
            continue
        if r.status_code >= 500:
            time.sleep(5 * 2 ** attempt)
            continue
        return r
    raise Unavailable(f"http={r.status_code} {url}")
