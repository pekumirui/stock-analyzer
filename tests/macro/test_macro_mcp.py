from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))
os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import log_mcp as m

from app import boj, macro
from app.db import Base
from app.models import BojObservation, FredObservation, JmtbaRelease, JmtbaValue

SEEN = datetime(2026, 12, 20)


def _boj(series_id: str, day: date, stage: str, published: date, value: float) -> BojObservation:
    return BojObservation(series_id=series_id, date=day, stage=stage, published=published,
                          readable_from=boj.readable_from(published), value=value)


SEEDS = {
    "fred": [FredObservation(series_id="DGS10", date=date(2026, 12, 1), realtime_start=date(2026, 12, 2), value=4.19)],
    "boj": [
        _boj("boj.mb.total", date(2026, 10, 1), "", date(2026, 11, 30), 5325717),
        _boj("boj.mb.total", date(2026, 11, 1), "", date(2026, 12, 2), 5308554),
        _boj("boj.tankan.fx.large_mfg", date(2026, 4, 1), "mar", date(2026, 4, 2), 148.91),
        _boj("boj.tankan.fx.large_mfg", date(2026, 4, 1), "dec", date(2026, 12, 15), 155.68),
    ],
    "jmtba": [
        JmtbaRelease(month="2026-10", stage="sokuhou", source_url="https://x/2610.pdf", sha256="0" * 64, first_seen_at=SEEN),
        JmtbaValue(series_id="jmtba.orders.total", month="2026-10", stage="sokuhou", value=204377, mom=91.6, yoy=142.5),
    ],
}


@pytest.fixture(scope="module")
def stock_db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("macro") / "stock.db"
    engine = create_engine(f"sqlite:///{path}", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for rows in SEEDS.values():
            db.add_all(rows)
        db.commit()
    engine.dispose()
    return path


@pytest.fixture(autouse=True)
def _served(stock_db, monkeypatch) -> None:
    monkeypatch.setattr(m, "db_file", lambda: stock_db)


def _call(tool: str, **args: str) -> str:
    text, is_error = m.call_tool(tool, args)
    assert not is_error, text
    return text


def _listed() -> dict[str, list[tuple[str, str, str]]]:
    with m._macro_conn() as conn:
        source = {s.id: s.source for s in macro.catalog(conn)}
    found: dict[str, list[tuple[str, str, str]]] = {}
    for line in _call("macro_list").split("series_id\tlabel", 1)[1].splitlines()[1:]:
        series_id, *_, latest, value = line.split("\t")
        found.setdefault(source.pop(series_id), []).append((series_id, latest, value))
    assert source == {}
    return found


@pytest.mark.parametrize("source", macro.LOADERS)
def test_every_series_in_macro_list_can_be_read(source) -> None:
    listed = _listed()[source]
    valued = [row for row in listed if row[2]]
    assert valued, f"SEEDS に {source} の観測が無い"
    for series_id, latest, value in listed:
        series = _call("macro_series", **{"series_id": series_id, "from": "2026-01-01", "to": "2026-12-31"})
        assert f"\n{latest}\t{value}\t" in series if value else " 0件" in series
    for series_id, latest, value in valued:
        body = json.loads(_call("macro_value", series_id=series_id, date="2026-12-31"))
        assert (body["date"], m._macro_fmt(body["value"])) == (latest, value)


@pytest.mark.parametrize(("series_id", "as_of", "expected"), [
    ("boj.mb.total", "2026-12-02T23:59:58", ("2026-10-01", 5325717, "2026-11-30", "2026-11-30T23:59:59+09:00", 1)),
    ("boj.mb.total", "2026-12-02T23:59:59", ("2026-11-01", 5308554, "2026-12-02", "2026-12-02T23:59:59+09:00", 1)),
    ("boj.tankan.fx.large_mfg", "2026-12-15T23:59:58", ("2026-04-01", 148.91, "3月調査", "2026-04-02T23:59:59+09:00", 1)),
    ("boj.tankan.fx.large_mfg", "2026-12-15T23:59:59", ("2026-04-01", 155.68, "12月調査", "2026-12-15T23:59:59+09:00", 2)),
])
def test_boj_values_are_readable_from_the_end_of_the_day_they_are_published(series_id, as_of, expected) -> None:
    body = json.loads(_call("macro_value", series_id=series_id, date="2026-12-31", as_of=as_of))
    assert tuple(body[k] for k in ("date", "value", "release", "readable_from_jst", "versions")) == expected
