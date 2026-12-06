from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from app import lake

SOURCE = "tanshin_decisions"


def _rows(*items: tuple[str, str, float]) -> pd.DataFrame:
    return pd.DataFrame({
        "code": ["72030"] * len(items),
        "key": [k for k, _, _ in items],
        "available_at": pd.to_datetime([at for _, at, _ in items]).tz_localize("Asia/Tokyo"),
        "scored_at": pd.Timestamp("2026-12-01 00:00", tz="UTC"),
        "model": "gemini-decision-1",
        "question_set": "qs1",
        "question": "outlook",
        "value": [v for _, _, v in items],
        "confidence": 0.9,
        "probabilities": [[0.1, 0.2, 0.7]] * len(items),
        "input_sha256": "0" * 64,
    })


PAST = (("1", "2026-11-04 15:00", 1.0), ("2", "2026-11-05 15:30", 2.0))
FUTURE = (("3", "2026-11-05 15:31", 3.0), ("4", "2026-11-20 15:00", 4.0))


def _as_of() -> pd.Timestamp:
    return pd.Timestamp("2026-11-05 15:30", tz="Asia/Tokyo")


def test_read_as_of_returns_only_rows_available_by_then_whatever_the_future_holds(tmp_path: Path) -> None:
    only_past, with_future = tmp_path / "a", tmp_path / "b"
    lake.write(SOURCE, _rows(*PAST), root=only_past)
    lake.write(SOURCE, _rows(*PAST), root=with_future)
    lake.write(SOURCE, _rows(*FUTURE), root=with_future)

    got = lake.read(SOURCE, _as_of(), root=with_future, backfill=True)

    assert list(got["key"]) == ["1", "2"]
    assert list(got["value"]) == [1.0, 2.0]
    pd.testing.assert_frame_equal(got, lake.read(SOURCE, _as_of(), root=only_past, backfill=True))
    assert list(lake.read(SOURCE, pd.Timestamp("2026-11-05 06:31", tz="UTC"), root=with_future, backfill=True)["key"]) == ["1", "2", "3"]


def test_read_hides_scores_made_after_as_of_unless_backfill_is_asked(tmp_path: Path) -> None:
    rows = _rows(*PAST)
    rows["scored_at"] = pd.Timestamp("2026-12-01 00:00", tz="UTC")
    lake.write(SOURCE, rows, root=tmp_path)

    assert lake.read(SOURCE, _as_of(), root=tmp_path).empty
    assert list(lake.read(SOURCE, _as_of(), root=tmp_path, backfill=True)["key"]) == ["1", "2"]
    assert list(lake.read(SOURCE, pd.Timestamp("2026-12-01 09:00", tz="Asia/Tokyo"), root=tmp_path)["key"]) == ["1", "2"]


def test_read_needs_a_time_zone(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        lake.read(SOURCE, datetime(2026, 11, 5, 15, 30), root=tmp_path)


def test_read_of_an_empty_lake_has_the_schema_columns(tmp_path: Path) -> None:
    got = lake.read(SOURCE, _as_of(), root=tmp_path)
    assert got.empty and list(got.columns) == lake.SCHEMA.names


def test_write_never_touches_existing_files_and_skips_rows_already_there(tmp_path: Path) -> None:
    first = lake.write(SOURCE, _rows(*PAST), root=tmp_path)
    before = {p: p.read_bytes() for p in first}

    again = lake.write(SOURCE, _rows(*PAST, *FUTURE), root=tmp_path)

    assert {p: p.read_bytes() for p in first} == before
    assert not set(again) & set(first)
    assert lake.write(SOURCE, _rows(*PAST, *FUTURE), root=tmp_path) == []
    got = lake.read(SOURCE, pd.Timestamp("2027-01-01", tz="UTC"), root=tmp_path)
    assert list(got["key"]) == ["1", "2", "3", "4"]


def test_write_partitions_by_the_jst_day_it_became_available(tmp_path: Path) -> None:
    df = _rows(("1", "2026-11-05 00:30", 1.0))
    paths = lake.write(SOURCE, df.assign(available_at=df["available_at"].dt.tz_convert("UTC")), root=tmp_path)
    assert [p.parent.name for p in paths] == ["dt=2026-11-05"]
    assert paths[0].name.startswith("part-20261201T000000Z-") and paths[0].suffix == ".parquet"


@pytest.mark.parametrize("broken", [
    lambda df: df.drop(columns=["confidence"]),
    lambda df: df.assign(extra=1),
    lambda df: df.assign(code=72030),
    lambda df: df.assign(code="7203"),
    lambda df: df.assign(value="high"),
    lambda df: df.assign(value=None),
    lambda df: df.assign(available_at=df["available_at"].dt.tz_localize(None)),
    lambda df: df.assign(scored_at=pd.Timestamp("2026-12-01")),
    lambda df: df.assign(probabilities=[["high"]] * len(df)),
    lambda df: df.assign(input_sha256=None),
])
def test_write_rejects_rows_off_the_schema(tmp_path: Path, broken) -> None:
    with pytest.raises(ValueError):
        lake.write(SOURCE, broken(_rows(*PAST)), root=tmp_path)
    assert not any(tmp_path.rglob("*.parquet"))


def test_unknown_source_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        lake.write("nope", _rows(*PAST), root=tmp_path)
    with pytest.raises(ValueError):
        lake.read("nope", _as_of(), root=tmp_path)


def test_writing_no_rows_writes_no_file(tmp_path: Path) -> None:
    assert lake.write(SOURCE, _rows(*PAST).iloc[:0], root=tmp_path) == []
    assert not any(tmp_path.rglob("*.parquet"))
