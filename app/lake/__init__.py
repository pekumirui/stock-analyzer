from __future__ import annotations

import os
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from app.share_paths import share_path

JST = "Asia/Tokyo"
SOURCES = frozenset({"tanshin_decisions"})
SCHEMA = pa.schema([
    pa.field("code", pa.string(), nullable=False),
    pa.field("key", pa.string(), nullable=False),
    pa.field("available_at", pa.timestamp("us", tz=JST), nullable=False),
    pa.field("scored_at", pa.timestamp("us", tz="UTC"), nullable=False),
    pa.field("model", pa.string(), nullable=False),
    pa.field("question_set", pa.string(), nullable=False),
    pa.field("question", pa.string(), nullable=False),
    pa.field("value", pa.float64(), nullable=False),
    pa.field("confidence", pa.float64(), nullable=True),
    pa.field("probabilities", pa.list_(pa.float64()), nullable=False),
    pa.field("input_sha256", pa.string(), nullable=False),
])
IDENTITY = ["key", "model", "question_set", "question"]
CODE_LENGTH = 5


def source_dir(source: str, root: Path | None = None) -> Path:
    if source not in SOURCES:
        raise ValueError(f"unknown lake source: {source}")
    return (root if root is not None else share_path("lake")) / source


def _aware(value: datetime) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        raise ValueError("as_of needs a time zone")
    return ts


def _table(df: pd.DataFrame) -> pa.Table:
    if set(df.columns) != set(SCHEMA.names):
        raise ValueError(f"lake columns must be {SCHEMA.names}, got {list(df.columns)}")
    cols = {}
    for field in SCHEMA:
        col = df[field.name]
        if pa.types.is_timestamp(field.type):
            if not isinstance(col.dtype, pd.DatetimeTZDtype):
                raise ValueError(f"{field.name} must be a time zone aware datetime")
            col = col.dt.tz_convert(field.type.tz)
        cols[field.name] = col
    try:
        table = pa.Table.from_pandas(pd.DataFrame(cols), schema=SCHEMA, preserve_index=False)
    except (pa.ArrowException, ValueError) as e:
        raise ValueError(f"lake rows do not match the schema: {e}") from e
    if pc.any(pc.not_equal(pc.utf8_length(table["code"]), CODE_LENGTH)).as_py():
        raise ValueError(f"code must be {CODE_LENGTH} characters")
    return table


def _files(source: str, root: Path | None, last_day: str | None = None) -> list[Path]:
    base = source_dir(source, root)
    days = sorted(p for p in base.glob("dt=*") if p.is_dir())
    if last_day is not None:
        days = [d for d in days if d.name.removeprefix("dt=") <= last_day]
    return [f for d in days for f in sorted(d.glob("part-*.parquet"))]


def _load(files: list[Path], columns: list[str] | None = None) -> pa.Table:
    if not files:
        return SCHEMA.empty_table().select(columns or SCHEMA.names)
    return pa.concat_tables([pq.read_table(f, schema=SCHEMA, columns=columns) for f in files])


def _frame(table: pa.Table) -> pd.DataFrame:
    df = table.to_pandas()
    return df.sort_values(["available_at", "key", "question"], kind="stable").reset_index(drop=True)


def read(source: str, as_of: datetime, *, root: Path | None = None, backfill: bool = False) -> pd.DataFrame:
    cutoff = _aware(as_of)
    table = _load(_files(source, root, last_day=cutoff.tz_convert(JST).date().isoformat()))
    known = pc.less_equal(table["available_at"], pa.scalar(cutoff, SCHEMA.field("available_at").type))
    if not backfill:
        known = pc.and_(known, pc.less_equal(table["scored_at"], pa.scalar(cutoff, SCHEMA.field("scored_at").type)))
    return _frame(table.filter(known))


def _put(path: Path, table: pa.Table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    pq.write_table(table, tmp, compression="zstd")
    try:
        os.link(tmp, path)
    finally:
        tmp.unlink()


def write(source: str, df: pd.DataFrame, *, root: Path | None = None) -> list[Path]:
    rows = _frame(_table(df)).drop_duplicates(IDENTITY)
    seen = _load(_files(source, root), IDENTITY).to_pandas()
    fresh = rows.merge(seen.drop_duplicates(), on=IDENTITY, how="left", indicator=True)
    rows = rows[fresh["_merge"].to_numpy() == "left_only"]
    out = []
    for day, part in rows.groupby(rows["available_at"].dt.date, sort=True):
        stamp = part["scored_at"].min().strftime("%Y%m%dT%H%M%SZ")
        path = source_dir(source, root) / f"dt={day.isoformat()}" / f"part-{stamp}-{uuid.uuid4().hex[:8]}.parquet"
        _put(path, pa.Table.from_pandas(part, schema=SCHEMA, preserve_index=False))
        out.append(path)
    return out
