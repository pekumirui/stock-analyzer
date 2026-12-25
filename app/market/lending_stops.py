from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from functools import partial

from sqlalchemy import delete
from sqlalchemy.orm import Session

from .. import config
from ..db import run_sqlite_write, upsert
from ..models import LendingStop
from .lending_fees import CODE, JsfError, fetch, parse_or_keep

ALERT = "WARNING lending_stops"
TITLE = "貸借取引銘柄別制限措置等一覧"
DATE_IS_FIRST_STOP = "申込停止は当初実施日を記載"
HEAD_LINES = 4
COLUMNS = ("直近発表", "銘柄コード", "銘柄名", "実施措置", "実施内容", "通知日・実施日", "後場停止")
CAUTION, STOP = "注意喚起", "申込停止"
SHORT_ONLY, SHORT_AND_GENBIKI = "新規売り", "新規売り・現引き"
MEASURES = {(CAUTION, ""), (STOP, SHORT_ONLY), (STOP, SHORT_AND_GENBIKI), ("", "最高料率10倍")}
TOTALS = (CAUTION, STOP, "（うち新規売りのみ停止）")
AFTERNOON = {"": False, "午後立会分より": True}


class LendingStopsError(JsfError):
    pass


@dataclass(frozen=True)
class Stop:
    code: str
    effective_on: date
    blocks_genbiki: bool
    afternoon: bool


def _stop(row: dict[str, str]) -> Stop:
    code, day, afternoon = row["銘柄コード"], row["通知日・実施日"], row["後場停止"]
    if not CODE.fullmatch(code):
        raise LendingStopsError(f"銘柄コードが読めない: {code!r}")
    if afternoon not in AFTERNOON:
        raise LendingStopsError(f"コード {code} の後場停止が知らない値: {afternoon!r}")
    try:
        effective_on = datetime.strptime(day, "%Y/%m/%d").date()
    except ValueError as exc:
        raise LendingStopsError(f"コード {code} の実施日が読めない: {day!r}") from exc
    return Stop(code.ljust(5, "0"), effective_on, row["実施内容"] == SHORT_AND_GENBIKI, AFTERNOON[afternoon])


def parse(data: bytes) -> list[Stop]:
    try:
        lines = list(csv.reader(io.StringIO(data.decode("cp932"), newline="")))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise LendingStopsError(f"cp932 の CSV として読めない: {exc}") from exc
    head, table = lines[:HEAD_LINES], lines[HEAD_LINES:-len(TOTALS)]
    if head[:1] != [[TITLE]] or not any(DATE_IS_FIRST_STOP in cell for line in head for cell in line):
        raise LendingStopsError(f"先頭 {HEAD_LINES} 行が題と注でない: {head}")
    if not table or tuple(table[0]) != COLUMNS:
        raise LendingStopsError(f"見出しが違う: {table[:1]}")
    odd = [line for line in table if len(line) != len(COLUMNS)]
    if odd:
        raise LendingStopsError(f"列の数が違う行がある: {odd[0]}")
    rows = [dict(zip(COLUMNS, line, strict=True)) for line in table[1:]]
    measures = Counter((r["実施措置"], r["実施内容"]) for r in rows)
    unknown = measures.keys() - MEASURES
    if unknown:
        raise LendingStopsError(f"知らない実施措置・実施内容がある: {sorted(unknown)}")
    stops = [_stop(r) for r in rows if r["実施措置"] == STOP]
    counts = (measures[CAUTION, ""], len(stops), measures[STOP, SHORT_ONLY])
    counted = [[label, str(n)] for label, n in zip(TOTALS, counts, strict=True)]
    totals = lines[-len(TOTALS):]
    if totals != counted:
        raise LendingStopsError(f"末尾の集計が行の数と違う: 集計 {totals}、行 {counted}")
    if not stops:
        raise LendingStopsError(f"{STOP}の行が無い")
    if len({s.code for s in stops}) != len(stops):
        raise LendingStopsError(f"{STOP}に同じ銘柄の行が 2 つある")
    return stops


def save(db: Session, taken_on: date, stops: list[Stop]) -> None:
    def write() -> None:
        db.execute(delete(LendingStop).where(LendingStop.taken_on == taken_on))
        upsert(db, LendingStop, [{"taken_on": taken_on, **asdict(s)} for s in stops], commit=False)

    run_sqlite_write(db, write)


def ingest(db: Session, taken_on: date,
           get: Callable[[], bytes] = partial(fetch, url=config.JSF_LENDING_STOPS_URL)) -> None:
    try:
        stops = parse_or_keep(parse, get(), "lending_stops", taken_on)
        save(db, taken_on, stops)
        print(f"貸借取引の申込停止 {taken_on} {len(stops)} 銘柄（うち現引きも停止 {sum(s.blocks_genbiki for s in stops)}）")
    except Exception as exc:
        db.rollback()
        print(f"{ALERT} failed {type(exc).__name__}: {exc}", flush=True)
