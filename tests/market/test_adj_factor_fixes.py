from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.db import SessionLocal, init_db, upsert
from app.market.adj_factor_fixes import (
    AdjFactorFix,
    apply_adj_factor_fix,
    default_adj_factor_fixes,
    load_adj_factor_fixes,
)
from app.market.ingest import _price_row
from app.models import DailyPrice
from jobs.market import run_batch
from tools.market.fix_adj_factors import main, plan, write

D = date.fromisoformat
DAY = D("2018-09-26")
RECORDED = 0.6714046822742475
CORRECT = 0.89520624303233
FIXES = {("32440", DAY): AdjFactorFix(RECORDED, CORRECT, "test")}


def _row(code: str, day: str, close: float, factor: float = 1.0, ex_rt: str | None = None) -> dict:
    return {
        "code": code, "date": D(day), "open": close, "high": close, "low": close, "close": close,
        "volume": 100.0, "adj_factor": factor, "ex_rt": ex_rt,
        "adj_open": close, "adj_high": close, "adj_low": close, "adj_close": close, "adj_volume": 100.0,
    }


@pytest.fixture
def db():
    init_db()
    s = SessionLocal()
    s.query(DailyPrice).delete()
    s.commit()
    try:
        yield s
    finally:
        s.close()


def test_real_config() -> None:
    fixes = load_adj_factor_fixes()
    assert set(fixes) == {
        ("32440", D("2018-09-26")),
        ("87370", D("2017-05-18")),
        ("87370", D("2018-07-23")),
    }
    assert fixes[("32440", D("2018-09-26"))].recorded == RECORDED
    assert fixes[("32440", D("2018-09-26"))].correct == CORRECT
    assert fixes[("87370", D("2017-05-18"))].recorded == 0.7119718309859155
    assert fixes[("87370", D("2017-05-18"))].correct == 337 / 355
    assert fixes[("87370", D("2018-07-23"))].recorded == 0.6030927835051546
    assert fixes[("87370", D("2018-07-23"))].correct == 390 / 485
    assert CORRECT == 1606 / 1794
    for fix in fixes.values():
        assert "KAB-96" in fix.evidence or "KAB-971" in fix.evidence
        assert "https://" in fix.evidence
    assert default_adj_factor_fixes() == fixes


def test_duplicate_and_bad_config(tmp_path: Path) -> None:
    path = tmp_path / "fixes.json"
    item = {
        "code": "32440", "date": "2018-09-26", "recorded": RECORDED, "correct": CORRECT, "evidence": "x",
    }
    path.write_text(json.dumps({"fixes": [item, item]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_adj_factor_fixes(path)
    path.write_text(json.dumps({"fixes": [{**item, "evidence": ""}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="bad"):
        load_adj_factor_fixes(path)


def test_apply_replaces_only_recorded(capsys) -> None:
    assert apply_adj_factor_fix("32440", DAY, RECORDED, fixes=FIXES) == CORRECT
    assert apply_adj_factor_fix("32440", DAY, 1.0, fixes=FIXES) == 1.0
    assert apply_adj_factor_fix("99990", DAY, RECORDED, fixes=FIXES) == RECORDED
    out = capsys.readouterr().out
    assert "WARNING jquants prices adj-factor-mismatch code=32440 date=2018-09-26" in out
    assert f"recorded={RECORDED:.16g}" in out
    assert "got=1" in out


def test_price_row_applies_listed_factor() -> None:
    row = _price_row({
        "Code": "32440", "Date": "2018-09-26", "C": 1680, "AdjFactor": RECORDED, "ExRT": "3",
    })
    assert row["adj_factor"] == CORRECT
    other = _price_row({
        "Code": "32440", "Date": "2018-09-25", "C": 1794, "AdjFactor": 1.0,
    })
    assert other["adj_factor"] == 1.0


def test_write_fixes_listed_rows_and_readjusts(db, capsys) -> None:
    upsert(db, DailyPrice, [
        _row("32440", "2018-09-25", 1794.0),
        _row("32440", "2018-09-26", 1680.0, RECORDED, "3"),
        _row("87370", "2017-05-17", 355.0),
        _row("87370", "2017-05-18", 352.0, 0.7119718309859155, "3"),
        _row("87370", "2018-07-20", 485.0),
        _row("87370", "2018-07-23", 421.0, 0.6030927835051546, "3"),
        _row("11110", "2018-09-26", 1000.0),
        {**_row("17820", "2017-09-26", 730.0), "adj_open": 7300.0, "adj_high": 7300.0,
         "adj_low": 7300.0, "adj_close": 7300.0, "adj_volume": 12700.0},
        {**_row("17820", "2017-09-28", 7300.0), "adj_open": 7300.0, "adj_high": 7300.0,
         "adj_low": 7300.0, "adj_close": 7300.0},
    ])
    planned = plan(db)
    assert [p.status for p in planned] == ["changed", "changed", "changed"]
    written, adjusted = write(db, planned)
    assert written == 3
    assert adjusted > 0
    db.expire_all()
    assert db.get(DailyPrice, ("32440", DAY)).adj_factor == CORRECT
    assert db.get(DailyPrice, ("32440", D("2018-09-25"))).adj_close == 1606.0
    assert db.get(DailyPrice, ("87370", D("2017-05-18"))).adj_factor == 337 / 355
    assert db.get(DailyPrice, ("87370", D("2018-07-23"))).adj_factor == 390 / 485
    assert db.get(DailyPrice, ("87370", D("2017-05-17"))).adj_close == 271.0
    assert db.get(DailyPrice, ("11110", DAY)).adj_factor == 1.0
    assert db.get(DailyPrice, ("17820", D("2017-09-26"))).adj_close == 7300.0
    assert db.get(DailyPrice, ("17820", D("2017-09-28"))).adj_close == 7300.0
    again = plan(db)
    assert [p.status for p in again] == ["unchanged", "unchanged", "unchanged"]
    assert write(db, again) == (0, 0)
    assert main([]) == 0
    assert "unchanged=3" in capsys.readouterr().out


def test_recompute_only_does_not_readjust(monkeypatch) -> None:
    order: list[str] = []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("調整後株価を触る処理")

    monkeypatch.setattr(run_batch, "readjust", forbidden)
    monkeypatch.setattr(run_batch.ingest, "run_daily", forbidden)
    monkeypatch.setattr(run_batch.ingest, "run_refetch_prices", forbidden)
    monkeypatch.setattr(run_batch.analytics, "compute_indicators", lambda db: order.append("ind"))
    monkeypatch.setattr(run_batch.analytics, "compute_earnings_events", lambda db: order.append("evt"))
    monkeypatch.setattr(run_batch.market_index, "rebuild", lambda db: order.append("mkt"))
    monkeypatch.setattr(run_batch.screen_metrics, "rebuild", lambda db, day: order.append("screen") or 1)
    monkeypatch.setattr(run_batch, "sync", forbidden)
    monkeypatch.setattr(run_batch, "report_price_gap", forbidden)
    monkeypatch.setattr("sys.argv", ["run_batch.py", "--recompute-only", "--date", "2026-12-28"])
    run_batch.main()
    assert order == ["ind", "evt", "mkt", "screen"]


def test_mismatch_does_not_write(db, capsys) -> None:
    upsert(db, DailyPrice, [
        _row("32440", "2018-09-25", 1794.0),
        _row("32440", "2018-09-26", 1680.0, 0.5, "3"),
    ])
    planned = [p for p in plan(db) if p.code == "32440"]
    assert planned[0].status == "mismatch"
    assert write(db, planned) == (0, 0)
    db.expire_all()
    assert db.get(DailyPrice, ("32440", DAY)).adj_factor == 0.5
    assert "adj-factor-mismatch code=32440" in capsys.readouterr().out
