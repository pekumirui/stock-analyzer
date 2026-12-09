from __future__ import annotations

import json
import time
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import FredObservation, FredSeries
from .point_in_time import END_OF_DAY, JST, last_whole_day

EARLIEST = date(1776, 7, 4)
OPEN_END = date(9999, 12, 31)
MAX_VINTAGES = 2000
OBSERVATION_PAGE = 100000
VINTAGE_PAGE = 10000
INCREMENTAL_LOOKBACK = timedelta(days=7)
RETRY_BACKOFF_SEC = (5, 10, 20, 40, 60, 60)


class Version(NamedTuple):
    date: date
    realtime_start: date
    value: float | None


class FredError(RuntimeError):
    pass


def visible_through(as_of: datetime) -> date:
    return last_whole_day(as_of) - timedelta(days=1)


def readable_from(realtime_start: date) -> datetime:
    return datetime.combine(realtime_start + timedelta(days=1), END_OF_DAY)


def parse_value(raw: Any) -> float | None:
    s = str(raw).strip()
    return None if s in ("", ".") else float(s)


def vintage_windows(vintages: list[date], size: int = MAX_VINTAGES) -> list[tuple[date, date]]:
    chunks = [vintages[i:i + size] for i in range(0, len(vintages), size)]
    return [(c[0], OPEN_END if i == len(chunks) - 1 else c[-1]) for i, c in enumerate(chunks)]


def collapse(versions: Iterable[Version]) -> list[Version]:
    latest = {(v.date, v.realtime_start): v for v in versions}
    out: list[Version] = []
    for key in sorted(latest):
        v = latest[key]
        if out and out[-1].date == v.date and out[-1].value == v.value:
            continue
        out.append(v)
    return out


def load_registry(path: Path | None = None) -> list[dict[str, str]]:
    if path is None:
        from . import config as _config
        path = _config.FRED_SERIES_PATH
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = [e["id"] for e in entries]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: series id が重なっている")
    return entries


class FredClient:
    def __init__(self, api_key: str, base_url: str | None = None, timeout: float = 60.0,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        if base_url is None:
            from . import config as _config
            base_url = _config.FRED_BASE
        self._key = api_key
        self._sleep = sleep
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"User-Agent": "stock-analyzer-fred/1.0"},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> FredClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def series_info(self, series_id: str) -> dict[str, Any]:
        rows = self._get("/series", series_id=series_id).get("seriess") or []
        if not rows:
            raise FredError(f"{series_id}: fred/series が空")
        return rows[0]

    def vintage_dates(self, series_id: str, since: date | None = None) -> list[date]:
        out: list[date] = []
        while True:
            body = self._get(
                "/series/vintagedates", series_id=series_id, limit=VINTAGE_PAGE, offset=len(out),
                realtime_start=(since or EARLIEST).isoformat(), realtime_end=OPEN_END.isoformat(),
            )
            page = [date.fromisoformat(d) for d in body.get("vintage_dates") or []]
            out.extend(page)
            if not page or len(out) >= int(body.get("count") or 0):
                return out

    def observations(self, series_id: str, start: date, end: date) -> list[Version]:
        out: list[Version] = []
        while True:
            body = self._get(
                "/series/observations", series_id=series_id, limit=OBSERVATION_PAGE, offset=len(out),
                realtime_start=start.isoformat(), realtime_end=end.isoformat(),
            )
            page = [
                Version(date.fromisoformat(o["date"]), date.fromisoformat(o["realtime_start"]), parse_value(o["value"]))
                for o in body.get("observations") or []
            ]
            out.extend(page)
            if not page or len(out) >= int(body.get("count") or 0):
                return out

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        where = f"{path} {params.get('series_id', '')}".strip()
        for wait in RETRY_BACKOFF_SEC:
            try:
                r = self._client.get(path, params={**params, "api_key": self._key, "file_type": "json"})
            except httpx.TransportError as exc:
                print(f"  {type(exc).__name__} → {wait}秒待って再試行 ({where})")
                self._sleep(wait)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                print(f"  HTTP {r.status_code} → {wait}秒待って再試行 ({where})")
                self._sleep(wait)
                continue
            try:
                body = r.json()
            except ValueError:
                body = {}
            if r.status_code != 200 or not isinstance(body, dict):
                message = body.get("error_message") if isinstance(body, dict) else None
                raise FredError(f"{where}: HTTP {r.status_code} {message or ''}".rstrip())
            return body
        raise FredError(f"リトライ上限に達した: {where}")


def fetch_versions(client: FredClient, series_id: str, since: date | None) -> list[Version]:
    out: list[Version] = []
    for start, end in vintage_windows(client.vintage_dates(series_id, since)):
        out.extend(client.observations(series_id, start, end))
    return out


def _day(raw: Any) -> date | None:
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return None


def series_row(info: dict[str, Any], fetched_at: datetime) -> dict[str, Any]:
    return {
        "series_id": info["id"],
        "title": info.get("title") or info["id"],
        "units": info.get("units"),
        "frequency": info.get("frequency"),
        "seasonal_adjustment": info.get("seasonal_adjustment"),
        "observation_start": _day(info.get("observation_start")),
        "observation_end": _day(info.get("observation_end")),
        "last_updated": info.get("last_updated"),
        "fetched_at": fetched_at,
    }


def stored_versions(db: Session, series_id: str) -> list[Version]:
    rows = db.execute(
        select(FredObservation.date, FredObservation.realtime_start, FredObservation.value)
        .where(FredObservation.series_id == series_id)
    ).all()
    return [Version(*row) for row in rows]


def last_realtime_start(db: Session, series_id: str) -> date | None:
    return db.execute(
        select(func.max(FredObservation.realtime_start)).where(FredObservation.series_id == series_id)
    ).scalar_one()


def ingest_series(db: Session, client: FredClient, series_id: str, *, backfill: bool = False) -> dict[str, Any]:
    from .db import upsert

    last = None if backfill else last_realtime_start(db, series_id)
    since = last - INCREMENTAL_LOOKBACK if last is not None else None
    info = client.series_info(series_id)
    fetched = fetch_versions(client, series_id, since)
    stored = stored_versions(db, series_id)
    known = {(v.date, v.realtime_start): v.value for v in stored}
    new = [
        v for v in collapse([*stored, *fetched])
        if (v.date, v.realtime_start) not in known or known[(v.date, v.realtime_start)] != v.value
    ]
    upsert(db, FredSeries, [series_row(info, datetime.now(JST).replace(tzinfo=None))], commit=False)
    upsert(db, FredObservation, [{"series_id": series_id, **v._asdict()} for v in new], commit=False)
    db.commit()
    return {"series_id": series_id, "since": since, "fetched": len(fetched), "new": len(new)}


def ingest(db: Session, client: FredClient, series_ids: list[str], *, backfill: bool = False) -> list[str]:
    failed: list[str] = []
    for series_id in series_ids:
        try:
            stats = ingest_series(db, client, series_id, backfill=backfill)
        except (FredError, httpx.HTTPError, ValueError, KeyError) as exc:
            db.rollback()
            print(f"  fred {series_id} 失敗: {exc}")
            failed.append(series_id)
            continue
        since = stats["since"].isoformat() if stats["since"] else "全期間"
        print(f"  fred {series_id} since={since} fetched={stats['fetched']} new={stats['new']}")
    return failed
