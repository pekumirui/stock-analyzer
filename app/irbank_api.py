from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime

import httpx

from app import config
from app.point_in_time import JST
from app.xbrl import disclosures as tdnet_disclosures

RETRIES = 5
DAILY_REMAINING = "x-ratelimit-daily-remaining"
PAGE = 100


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


def disclosures(fetch: Callable[[str, dict], httpx.Response], code4: str, since: date, until: date) -> list[dict]:
    out: list[dict] = []
    params: dict = {"from": since.isoformat(), "to": until.isoformat(), "limit": PAGE}
    while True:
        r = fetch(f"{config.IRBANK_API_BASE}/securities/{code4}/disclosures", params)
        if r.status_code == 404:
            return out
        r.raise_for_status()
        body = r.json()
        out.extend(body.get("disclosures") or [])
        if not body.get("next_cursor"):
            return out
        params = {**params, "cursor": body["next_cursor"]}


def tdnet_rows(rows: list[dict], code: str) -> list[tdnet_disclosures.Disclosure]:
    out = []
    for d in rows:
        if d.get("source") != "tdnet":
            continue
        at = datetime.fromisoformat(str(d["disclosed_at"])).astimezone(JST)
        if found := tdnet_disclosures.disclosure(str(d.get("doc_id") or ""), code, at, d.get("title"), "irbank"):
            out.append(found)
    return out
