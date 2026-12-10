from __future__ import annotations

import html
import re
import time
from collections.abc import Callable
from datetime import date, timedelta
from urllib.error import HTTPError

TDNET_BASE = "https://www.release.tdnet.info/inbs"
MAX_PAGES_PER_DAY = 50

_TR_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r'<td class="[^"]*\b(kj[A-Za-z]+)"[^>]*>(.*?)</td>', re.S | re.I)
_HREF_RE = re.compile(r'href="([0-9A-Za-z]+\.(?:pdf|zip))"', re.I)
_STRIKE_RE = re.compile(r"<s>.*?</s>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def list_url(day: date, page: int = 1) -> str:
    return f"{TDNET_BASE}/I_list_{page:03d}_{day:%Y%m%d}.html"


def _text(cell: str) -> str:
    return html.unescape(_TAG_RE.sub("", cell)).strip()


def _href(cell: str) -> str:
    m = _HREF_RE.search(cell)
    return f"{TDNET_BASE}/{m.group(1)}" if m else ""


def parse_list_page(text: str, day: date) -> list[dict]:
    rows: list[dict] = []
    i = text.find('id="main-list-table"')
    if i < 0:
        return rows
    for tr in _TR_RE.findall(text[i:]):
        cells = dict(_TD_RE.findall(tr))
        if "kjCode" not in cells:
            continue
        hhmm = _text(cells.get("kjTime", "")) or "00:00"
        rows.append({
            "company_code": _text(cells["kjCode"]),
            "company_name": _text(cells.get("kjName", "")),
            "title": _text(_STRIKE_RE.sub("", cells.get("kjTitle", ""))),
            "pubdate": f"{day.isoformat()} {hhmm}:00",
            "document_url": _href(cells.get("kjTitle", "")),
            "url_xbrl": _href(cells.get("kjXbrl", "")),
        })
    return rows


def fetch_day(day: date, get: Callable[[str], bytes], sleep_sec: float = 0.4) -> list[dict]:
    out: list[dict] = []
    for page in range(1, MAX_PAGES_PER_DAY + 1):
        try:
            body = get(list_url(day, page))
        except HTTPError as e:
            if e.code != 404 or page == 1:
                raise
            return out
        time.sleep(sleep_sec)
        rows = parse_list_page(body.decode("utf-8", errors="replace"), day)
        if not rows:
            return out
        out.extend(rows)
    raise RuntimeError(f"TDnet list {day.isoformat()} still has rows at page {MAX_PAGES_PER_DAY}")


def fetch_days(
    start: date,
    end: date,
    get: Callable[[str], bytes],
    sleep_sec: float = 0.4,
) -> list[dict]:
    out: list[dict] = []
    cur = start
    while cur <= end:
        try:
            out.extend(fetch_day(cur, get, sleep_sec))
        except HTTPError as e:
            if e.code != 404:
                raise
            print(f"warn list gone {cur.isoformat()}: TDnet keeps about a month", flush=True)
        cur += timedelta(days=1)
    return out
