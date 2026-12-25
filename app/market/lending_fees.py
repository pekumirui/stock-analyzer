from __future__ import annotations

import csv
import io
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, TypeVar

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import config
from ..db import run_sqlite_write, upsert
from ..jmtba import USER_AGENT
from ..models import LendingFee, Topix
from ..paper_trade.calendar import trading_days
from ..share_paths import share_path

ALERT = "WARNING lending_fees"
RETRY_BACKOFF_SEC = (5, 10, 20, 40)
TITLE = "品貸料率一覧"
FEE_INCLUDES_DAYS = "当日品貸日数を乗じて"
SCOPE = ["抽出条件", "全体"]
COLUMNS = ("貸借申込日", "決済日", "コード", "銘柄名", "取引所区分", "決算事由", "決算等", "貸借値段（円）",
           "貸株超過株数", "最高料率（円）", "当日品貸料率（円）", "当日品貸日数", "前日品貸料率（円）", "備考", "制限",
           "応札倍率ランク")
EXCHANGE = "東証"
UNDECIDED = "*****"
FULLY_LENT = "満額"
MIN_ROWS = 200
CODE = re.compile(r"[0-9A-Z]{4}[1-9]?")
DAY = re.compile(r"[0-9]{8}")
SHARES = re.compile(r"[0-9]+")
DAYS = re.compile(r"[1-9][0-9]*")
RATE = re.compile(r"[0-9]+(?:\.[0-9]+)?")
T = TypeVar("T")


class JsfError(RuntimeError):
    pass


class LendingFeesError(JsfError):
    pass


@dataclass(frozen=True)
class Fee:
    code: str
    app_date: date
    settle_date: date
    over_lent: int
    max_fee: float
    fee: float | None
    days: int | None
    restriction: str | None


def _read(row: dict[str, str], column: str, pattern: re.Pattern[str], cast: Callable[[str], Any]) -> Any:
    text = row[column]
    try:
        if pattern.fullmatch(text):
            return cast(text)
    except ValueError:
        pass
    raise LendingFeesError(f"コード {row['コード']} の{column}が読めない: {text!r}")


def _fee(row: dict[str, str]) -> Fee:
    marks = {row["当日品貸料率（円）"] == UNDECIDED, row["当日品貸日数"] == UNDECIDED, row["備考"] == FULLY_LENT}
    if len(marks) != 1:
        raise LendingFeesError(f"コード {row['コード']} が満額かどうかで料率・日数・備考が食い違う: "
                               f"{row['当日品貸料率（円）']!r} {row['当日品貸日数']!r} {row['備考']!r}")
    fully_lent = marks == {True}
    return Fee(
        code=_read(row, "コード", CODE, lambda c: c.ljust(5, "0")),
        app_date=_read(row, "貸借申込日", DAY, date.fromisoformat),
        settle_date=_read(row, "決済日", DAY, date.fromisoformat),
        over_lent=_read(row, "貸株超過株数", SHARES, int),
        max_fee=_read(row, "最高料率（円）", RATE, float),
        fee=None if fully_lent else _read(row, "当日品貸料率（円）", RATE, float),
        days=None if fully_lent else _read(row, "当日品貸日数", DAYS, int),
        restriction=row["制限"] or None,
    )


def parse(data: bytes) -> list[Fee]:
    try:
        lines = list(csv.reader(io.StringIO(data.decode("cp932"), newline="")))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise LendingFeesError(f"cp932 の CSV として読めない: {exc}") from exc
    if len(lines) < 4 or lines[0][:1] != [TITLE] or FEE_INCLUDES_DAYS not in "".join(lines[1]) or lines[2][:2] != SCOPE:
        raise LendingFeesError(f"先頭 3 行が題・注・抽出条件でない: {lines[:3]}")
    if tuple(lines[3]) != COLUMNS:
        raise LendingFeesError(f"見出しが違う: {lines[3]}")
    odd = [line for line in lines[4:] if len(line) != len(COLUMNS)]
    if odd:
        raise LendingFeesError(f"列の数が違う行がある: {odd[0]}")
    rows = [dict(zip(COLUMNS, line, strict=True)) for line in lines[4:]]
    app_dates = {r["貸借申込日"] for r in rows}
    if len(app_dates) > 1:
        raise LendingFeesError(f"申込日が 1 つでない: {sorted(app_dates)}")
    fees = [_fee(r) for r in rows if r["取引所区分"] == EXCHANGE]
    if len(fees) < MIN_ROWS:
        raise LendingFeesError(f"{EXCHANGE}の行が少なすぎる: {len(fees)}")
    if len({f.code for f in fees}) != len(fees):
        raise LendingFeesError("同じ銘柄の行が 2 つある")
    return fees


def fetch(transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
          url: str = config.JSF_LENDING_FEES_URL) -> bytes:
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30.0, follow_redirects=True,
                      transport=transport) as client:
        for wait in RETRY_BACKOFF_SEC:
            try:
                r = client.get(url)
            except httpx.TransportError as exc:
                print(f"  {type(exc).__name__} → {wait}秒待って再試行 ({url})")
                sleep(wait)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                print(f"  HTTP {r.status_code} → {wait}秒待って再試行 ({url})")
                sleep(wait)
                continue
            if r.status_code != 200:
                raise JsfError(f"HTTP {r.status_code} {url}")
            return r.content
    raise JsfError(f"リトライ上限に達した: {url}")


def save(db: Session, fees: list[Fee]) -> int:
    t = LendingFee
    app_date = fees[0].app_date
    new = {f.code: f for f in fees}

    def write() -> int:
        held = {r.code: Fee(**r._mapping) for r in db.execute(select(*t.__table__.c).where(t.app_date == app_date))}
        if held == new:
            return 0
        db.execute(delete(t).where(t.app_date == app_date))
        upsert(db, t, [asdict(f) for f in fees], commit=False)
        return sum(held.get(code) != new.get(code) for code in held.keys() | new.keys()) if held else 0

    return run_sqlite_write(db, write)


def missing_dates(db: Session, day: date) -> list[date]:
    known = db.scalars(select(Topix.date).where(Topix.date <= day).order_by(Topix.date.desc()).limit(3)).all()
    due = trading_days(known[::-1], day)[-3:-1]
    stored = set(db.scalars(select(LendingFee.app_date).where(LendingFee.app_date.in_(due)).distinct()))
    first = db.scalar(select(func.min(LendingFee.app_date)))
    return [d for d in due if d not in stored and (d == due[-1] if first is None else first < d)]


def parse_or_keep(parse: Callable[[bytes], T], data: bytes, kind: str, day: date) -> T:
    try:
        return parse(data)
    except JsfError as exc:
        kept = share_path(kind) / f"{day}.csv"
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
        raise type(exc)(f"{exc}（原本 {kept}）") from exc


def ingest(db: Session, day: date, get: Callable[[], bytes] = fetch) -> None:
    got = None
    try:
        fees = parse_or_keep(parse, get(), "lending_fees", day)
        changed = save(db, fees)
        got = fees[0].app_date
        print(f"品貸料 申込日 {got} {len(fees)} 銘柄" + (f" / 入れてあった値と違う {changed} 銘柄を入れ替え" if changed else ""))
    except Exception as exc:
        db.rollback()
        print(f"{ALERT} failed {type(exc).__name__}: {exc}", flush=True)
    for missing in missing_dates(db, day):
        print(f"{ALERT} missing app_date={missing} file_app_date={got}", flush=True)
