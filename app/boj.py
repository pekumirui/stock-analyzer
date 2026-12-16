from __future__ import annotations

import calendar
import json
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, NamedTuple

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import BOJ_STAGE, BojObservation, BojSeries
from .point_in_time import END_OF_DAY, JST

DEFAULT_START_YEAR = 2010
MAX_CODES_PER_REQUEST = 250
RETRY_BACKOFF_SEC = (5, 10, 20, 40, 60, 60)

STAGES: dict[str, str] = {k: v for k, v in BOJ_STAGE.items() if k}
STAGE_ORDER: tuple[str, ...] = ("mar", "jun", "sep", "dec", "est", "act")
_QUARTER_PUBLISH_MONTH = {1: 4, 4: 7, 7: 10, 10: 12}
_ANNUAL_PUBLISH_OFFSET = {
    "mar": (0, 4),
    "jun": (0, 7),
    "sep": (0, 10),
    "dec": (0, 12),
    "est": (1, 4),
    "act": (1, 7),
}


class BojError(RuntimeError):
    pass


class RawSeries(NamedTuple):
    code: str
    title: str
    units: str | None
    frequency: str
    last_update: date | None
    points: list[tuple[date, float | None]]


def load_registry(path: Path | None = None) -> list[dict[str, Any]]:
    if path is None:
        from . import config as _config
        path = _config.BOJ_SERIES_PATH
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = [e["id"] for e in entries]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: series id が重なっている")
    for e in entries:
        has_code = "code" in e
        has_stages = "stages" in e
        if has_code == has_stages:
            raise ValueError(f"{path}: {e['id']} は code か stages のどちらか 1 つが必要")
        if has_stages:
            unknown = set(e["stages"]) - set(STAGES)
            if unknown:
                raise ValueError(f"{path}: {e['id']} に未定義の stage: {sorted(unknown)}")
    return entries


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def parse_yyyymmdd(raw: Any) -> date | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if len(s) != 8 or not s.isdigit():
        return None
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def parse_period(raw: Any, frequency: str) -> date:
    s = str(raw).strip()
    if frequency == "Monthly":
        if len(s) != 6 or not s.isdigit():
            raise BojError(f"Monthly の期間が不正: {raw!r}")
        return date(int(s[:4]), int(s[4:6]), 1)
    if frequency == "Quarterly":
        if len(s) != 6 or not s.isdigit():
            raise BojError(f"Quarterly の期間が不正: {raw!r}")
        q = int(s[4:6])
        if q not in (1, 2, 3, 4):
            raise BojError(f"Quarterly の四半期が不正: {raw!r}")
        return date(int(s[:4]), (q - 1) * 3 + 1, 1)
    if frequency == "Annual":
        if len(s) != 4 or not s.isdigit():
            raise BojError(f"Annual の年度が不正: {raw!r}")
        return date(int(s), 4, 1)
    raise BojError(f"未対応の頻度: {frequency!r}")


def format_start_date(year: int, frequency: str) -> str:
    if frequency == "Annual":
        return f"{year:04d}"
    return f"{year:04d}01"


def safe_published(period: date, frequency: str, stage: str = "") -> date:
    if frequency == "Monthly":
        if period.month == 12:
            return _month_end(period.year + 1, 1)
        return _month_end(period.year, period.month + 1)
    if frequency == "Quarterly":
        month = _QUARTER_PUBLISH_MONTH.get(period.month)
        if month is None:
            raise BojError(f"Quarterly の開始月が不正: {period}")
        return _month_end(period.year, month)
    if frequency == "Annual":
        if stage not in _ANNUAL_PUBLISH_OFFSET:
            raise BojError(f"Annual の stage が不正: {stage!r}")
        dy, month = _ANNUAL_PUBLISH_OFFSET[stage]
        return _month_end(period.year + dy, month)
    raise BojError(f"未対応の頻度: {frequency!r}")


def initial_published(period: date, frequency: str, stage: str, last_update: date | None) -> date:
    safe = safe_published(period, frequency, stage)
    earliest = date(safe.year, safe.month, 1)
    if last_update is not None and earliest <= last_update <= safe:
        return last_update
    return safe


def readable_from(published: date) -> datetime:
    return datetime.combine(published, END_OF_DAY)


def parse_value(raw: Any) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if s in ("", ".", "null", "None"):
        return None
    return float(s)


class BojClient:
    def __init__(self, base_url: str | None = None, timeout: float = 60.0,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        if base_url is None:
            from . import config as _config
            base_url = _config.BOJ_BASE
        self._sleep = sleep
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"User-Agent": "stock-analyzer-boj/1.0"},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> BojClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def fetch_codes(self, db_name: str, codes: list[str], frequency: str, start_date: str) -> dict[str, RawSeries]:
        merged: dict[str, dict[str, Any]] = {}
        for i in range(0, len(codes), MAX_CODES_PER_REQUEST):
            chunk = codes[i:i + MAX_CODES_PER_REQUEST]
            start_pos: int | None = None
            while True:
                params: dict[str, Any] = {
                    "format": "json",
                    "lang": "jp",
                    "db": db_name,
                    "code": ",".join(chunk),
                    "startDate": start_date,
                }
                if start_pos is not None:
                    params["startPosition"] = start_pos
                body = self._get("/getDataCode", **params)
                for item in body.get("RESULTSET") or []:
                    code = item["SERIES_CODE"]
                    vals = item.get("VALUES") or {}
                    dates = vals.get("SURVEY_DATES") or []
                    values = vals.get("VALUES") or []
                    if len(dates) != len(values):
                        raise BojError(f"{db_name}/{code}: SURVEY_DATES と VALUES の長さが違う")
                    pts = [(parse_period(d, frequency), parse_value(v)) for d, v in zip(dates, values)]
                    acc = merged.get(code)
                    if acc is None:
                        merged[code] = {
                            "title": item.get("NAME_OF_TIME_SERIES_J") or code,
                            "units": item.get("UNIT_J"),
                            "frequency": frequency,
                            "last_update": parse_yyyymmdd(item.get("LAST_UPDATE")),
                            "points": pts,
                        }
                    else:
                        acc["points"].extend(pts)
                next_pos = body.get("NEXTPOSITION")
                if next_pos is None or next_pos == "":
                    break
                start_pos = int(next_pos)
        return {
            code: RawSeries(code, v["title"], v["units"], v["frequency"], v["last_update"], v["points"])
            for code, v in merged.items()
        }

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        where = f"{path} db={params.get('db', '')}".strip()
        for wait in RETRY_BACKOFF_SEC:
            try:
                r = self._client.get(path, params=params)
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
                message = body.get("MESSAGE") if isinstance(body, dict) else None
                raise BojError(f"{where}: HTTP {r.status_code} {message or ''}".rstrip())
            status = body.get("STATUS")
            if status != 200:
                if body.get("MESSAGEID") == "M181030I":
                    return {"STATUS": 200, "RESULTSET": [], "NEXTPOSITION": None}
                raise BojError(f"{where}: STATUS {status} {body.get('MESSAGEID', '')} {body.get('MESSAGE', '')}".strip())
            return body
        raise BojError(f"リトライ上限に達した: {where}")


def stored_observations(db: Session, series_id: str) -> dict[tuple[date, str], list[tuple[date, float | None]]]:
    rows = db.execute(
        select(BojObservation.date, BojObservation.stage, BojObservation.published, BojObservation.value)
        .where(BojObservation.series_id == series_id)
        .order_by(BojObservation.date, BojObservation.stage, BojObservation.published)
    ).all()
    out: dict[tuple[date, str], list[tuple[date, float | None]]] = defaultdict(list)
    for d, stage, pub, val in rows:
        out[(d, stage)].append((pub, val))
    return out


def last_observation_date(db: Session, series_id: str) -> date | None:
    return db.execute(
        select(func.max(BojObservation.date)).where(BojObservation.series_id == series_id)
    ).scalar_one()


def _stage_codes(entry: dict[str, Any]) -> list[tuple[str, str]]:
    if "stages" in entry:
        return [(st, entry["stages"][st]) for st in STAGE_ORDER if st in entry["stages"]]
    return [("", entry["code"])]


def diff_rows(
    series_id: str,
    frequency: str,
    stage: str,
    raw: RawSeries,
    stored: dict[tuple[date, str], list[tuple[date, float | None]]],
    today: date,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for period, val in raw.points:
        existing = stored.get((period, stage))
        if not existing:
            if val is None:
                continue
            pub = initial_published(period, frequency, stage, raw.last_update)
            out.append({
                "series_id": series_id,
                "date": period,
                "stage": stage,
                "published": pub,
                "readable_from": readable_from(pub),
                "value": val,
            })
            continue
        prev_pub, prev_val = existing[-1]
        if prev_val == val:
            continue
        if raw.last_update is not None and raw.last_update > prev_pub:
            pub = raw.last_update
        else:
            pub = max(today, prev_pub)
        out.append({
            "series_id": series_id,
            "date": period,
            "stage": stage,
            "published": pub,
            "readable_from": readable_from(pub),
            "value": val,
        })
    return out


def _start_year_for(db: Session, entry: dict[str, Any], *, backfill: bool, since_year: int) -> int:
    if backfill:
        return since_year
    last = last_observation_date(db, entry["id"])
    if last is None:
        return since_year
    lookback = 2 if entry["frequency"] == "Annual" else 1
    return max(since_year, last.year - lookback)


def ingest(
    db: Session,
    client: BojClient,
    entries: list[dict[str, Any]],
    *,
    backfill: bool = False,
    since_year: int = DEFAULT_START_YEAR,
    now: datetime | None = None,
) -> list[str]:
    from .db import upsert

    ts = (now or datetime.now(JST)).replace(tzinfo=None)
    today = ts.date()
    failed: list[str] = []

    groups: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for e in entries:
        year = _start_year_for(db, e, backfill=backfill, since_year=since_year)
        groups[(e["db"], e["frequency"], year)].append(e)

    for (db_name, frequency, year), group_entries in groups.items():
        codes = [code for e in group_entries for _, code in _stage_codes(e)]
        start_str = format_start_date(year, frequency)
        try:
            fetched = client.fetch_codes(db_name, codes, frequency, start_str)
        except (BojError, httpx.HTTPError, ValueError, KeyError) as exc:
            print(f"  boj {db_name} ({frequency} since={start_str}) 失敗: {exc}")
            failed.extend(e["id"] for e in group_entries)
            continue

        for e in group_entries:
            sid = e["id"]
            try:
                stored = stored_observations(db, sid)
                new_rows: list[dict[str, Any]] = []
                units: str | None = None
                title = e["label"]
                last_updated: date | None = None
                fetched_count = 0
                for stage, code in _stage_codes(e):
                    raw = fetched.get(code)
                    if raw is None:
                        continue
                    fetched_count += len(raw.points)
                    if not stage:
                        title = raw.title or title
                    if units is None:
                        units = raw.units
                    if raw.last_update is not None and (last_updated is None or raw.last_update > last_updated):
                        last_updated = raw.last_update
                    new_rows.extend(diff_rows(sid, frequency, stage, raw, stored, today))
                series_row = {
                    "series_id": sid,
                    "db_name": db_name,
                    "title": title,
                    "units": units,
                    "frequency": frequency,
                    "last_updated": last_updated,
                    "fetched_at": ts,
                }
                upsert(db, BojSeries, [series_row], commit=False)
                if new_rows:
                    upsert(db, BojObservation, new_rows, commit=False)
                db.commit()
                print(f"  boj {sid} since={start_str} fetched={fetched_count} new={len(new_rows)}")
            except (BojError, ValueError, KeyError) as exc:
                db.rollback()
                print(f"  boj {sid} 失敗: {exc}")
                failed.append(sid)
    return failed
