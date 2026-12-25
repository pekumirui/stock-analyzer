from __future__ import annotations

import csv
import fcntl
import filecmp
import gzip
import io
import re
from calendar import monthrange
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy.engine import Engine

from app.bulk.datasets import DATASETS, Dataset

SUFFIX = ".csv.gz"
PART = ".part"
LOCK = ".lock"
BUILT = ".built"
_PERIOD_RE = re.compile(r"[0-9]{8}|[0-9]{6}|undated")
_SPAN_RE = re.compile(r"([0-9]{4})-?([0-9]{2})(?:-?([0-9]{2}))?")


class Period(NamedTuple):
    first: date | None
    last: date | None

    def overlaps(self, first: date | None, last: date | None) -> bool:
        if self.first is None or self.last is None:
            return True
        return (first is None or self.last >= first) and (last is None or self.first <= last)


UNDATED = Period(None, None)


def month_of(day: date) -> Period:
    return Period(day.replace(day=1), day.replace(day=monthrange(day.year, day.month)[1]))


def parse_span(raw: object, label: str) -> Period:
    found = _SPAN_RE.fullmatch(str(raw).strip())
    try:
        if found is None:
            raise ValueError
        year, month, day = (int(g) if g else None for g in found.groups())
        at = date(year or 0, month or 0, day or 1)
    except ValueError:
        raise ValueError(f"{label} は YYYY-MM・YYYYMM・YYYY-MM-DD・YYYYMMDD のどれか: {raw!r}") from None
    return Period(at, at) if day else month_of(at)


def file_key(dataset: str, period: Period) -> str:
    stem = dataset.replace("/", "_")
    if period.first is None or period.last is None:
        return f"{dataset}/undated/{stem}_undated{SUFFIX}"
    if period.first == period.last:
        return f"{dataset}/live/{stem}_{period.first:%Y%m%d}{SUFFIX}"
    return f"{dataset}/historical/{period.first:%Y}/{stem}_{period.first:%Y%m}{SUFFIX}"


class Key(NamedTuple):
    dataset: str
    period: Period


def parse_key(key: str) -> Key | None:
    name = next((n for n in DATASETS if key.startswith(n + "/")), None)
    if name is None or not key.endswith(SUFFIX):
        return None
    found = _PERIOD_RE.fullmatch(key.removesuffix(SUFFIX).rpartition("_")[2])
    if found is None:
        return None
    try:
        period = UNDATED if found[0] == "undated" else parse_span(found[0], "key")
    except ValueError:
        return None
    return Key(name, period) if file_key(name, period) == key else None


@dataclass(frozen=True)
class BulkFile:
    key: str
    size: int
    mtime_ns: int
    period: Period

    @property
    def last_modified(self) -> str:
        return _iso(self.mtime_ns)


def _iso(mtime_ns: int) -> str:
    return datetime.fromtimestamp(mtime_ns // 10**9, timezone.utc).isoformat()


def list_files(root: Path, names: Iterable[str], first: date | None = None, last: date | None = None) -> list[BulkFile]:
    found = []
    for name in names:
        for path in (root / name).rglob(f"*{SUFFIX}"):
            key = path.relative_to(root).as_posix()
            parsed = parse_key(key)
            if parsed is None or not parsed.period.overlaps(first, last):
                continue
            try:
                st = path.stat()
            except FileNotFoundError:
                continue
            found.append(BulkFile(key, st.st_size, st.st_mtime_ns, parsed.period))
    return sorted(found, key=lambda f: (parse_key(f.key).dataset, f.period.first or date.max))


def built_at(root: Path, name: str) -> str | None:
    try:
        return _iso((root / name / BUILT).stat().st_mtime_ns)
    except FileNotFoundError:
        return None


@contextmanager
def build_lock(root: Path) -> Iterator[bool]:
    root.mkdir(parents=True, exist_ok=True)
    with (root / LOCK).open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


@dataclass(frozen=True)
class Built:
    rows: int
    files: int
    changed: int
    removed: int
    size: int


def _write(path: Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
    count = 0
    with path.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as packed, \
            io.TextIOWrapper(packed, encoding="utf-8", newline="") as text:
        out = csv.writer(text, lineterminator="\n")
        out.writerow(header)
        for row in rows:
            out.writerow(row)
            count += 1
    return count


def build(engine: Engine, root: Path, dataset: Dataset, today: date) -> Built:
    this_month = today.replace(day=1)

    @lru_cache(maxsize=64)
    def period_of(day: str | None) -> Period:
        if day is None:
            return UNDATED
        at = date.fromisoformat(day)
        return month_of(at) if at < this_month else Period(at, at)

    header = list(dataset.columns)
    kept: set[Path] = set()
    total = changed = size = 0
    with engine.connect() as conn:
        for period, rows in groupby(dataset.rows(conn), key=lambda row: period_of(row[0])):
            path = root / file_key(dataset.name, period)
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(path.name + PART)
            total += _write(part, header, rows)
            if path.is_file() and filecmp.cmp(part, path, shallow=False):
                part.unlink()
            else:
                part.replace(path)
                changed += 1
            kept.add(path)
            size += path.stat().st_size
    folder = root / dataset.name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / BUILT).touch()
    gone = [p for p in folder.rglob("*") if p.name.endswith((SUFFIX, PART)) and p not in kept]
    for path in gone:
        path.unlink()
    return Built(total, len(kept), changed, len(gone), size)
