from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.research import baseline, lookahead
from app.research.baseline import (B0, B0_WITH_TEXT, QUESTIONS, REVISION, SHARES, TEXT, TEXT_ITEM, TEXT_VERSION, VALUE, Styles, edge_returns, explain, score,
                                   text_events)
from app.research.panel import BENCHMARKS, KNOWN, OUTCOMES, Benchmarks, Known, Outcomes, Panel, attach_events, save
from app.research.portfolio import SESSIONS_A_YEAR, Market, Picks, simulate
from app.research.scoring import WINDOW_SESSIONS
from app.research.spec import SPEC, SPECS, Stage
from tools.research import run_baseline
from tools.research.run_baseline import STEADY, TILT_5, Cell, main, random_material

DAYS = tuple(d for n in range(700) if (d := date(2017, 1, 2) + timedelta(days=n)).weekday() < 5)
LAST = len(DAYS) - 1
UNIVERSE = "TOPIX500"
THREE = (-1 / 3, 0.0, 1 / 3)


def _known(stocks: int = 3, **changed) -> dict[str, np.ndarray]:
    shape = (len(DAYS), stocks)
    base = {"market_cap": 100.0, "index_close": 100.0, "equity": 50.0, "forecast_profit": 5.0, "forecast_dividend": 2.0,
            "forecast_operating_profit": 8.0, "revision_profit": 0.0, "revision_operating_profit": 0.0, "shares": 10.0,
            f"in_{UNIVERSE}": 1.0, TEXT_ITEM: np.nan}
    return {name: np.broadcast_to(np.asarray(value, dtype=float), shape).copy() for name, value in {**base, **changed}.items()}


def _score(known: dict[str, np.ndarray], *families) -> np.ndarray:
    return score(Known(known), families, UNIVERSE)


def _same(found: np.ndarray, *expected: float) -> None:
    assert found.tolist() == pytest.approx(expected, nan_ok=True)


def test_value_is_the_rank_of_the_mean_of_three_ranks() -> None:
    known = _known(equity=[30, 60, 90], forecast_profit=[3, 9, 6], forecast_dividend=[1, 3, 2])
    _same(_score(known, VALUE)[LAST], -1 / 3, 1 / 3, 0)
    known["market_cap"][:, 2] = 1000
    _same(_score(known, VALUE)[LAST], 0, 1 / 3, -1 / 3)


def test_value_uses_the_ratios_it_has_and_the_last_price_it_saw() -> None:
    known = _known(equity=[30, 60, 90], forecast_profit=[9, np.nan, 3], forecast_dividend=[3, np.nan, 1])
    known["market_cap"][LAST], known["index_close"][LAST] = np.nan, np.nan
    _same(_score(known, VALUE)[LAST], 1 / 3, 0, -1 / 3)


def test_revisions_add_up_for_sixty_sessions_per_yen_of_market_cap() -> None:
    known = _known(market_cap=[100, 100, 1000])
    known["revision_operating_profit"][200] = [0, 4, 10]
    known["revision_operating_profit"][210] = [0, -1, 40]
    _same(_score(known, REVISION)[199], 0, 0, 0)
    _same(_score(known, REVISION)[200], -1 / 3, 1 / 3, 0)
    _same(_score(known, REVISION)[210], -1 / 3, 0, 1 / 3)
    _same(_score(known, REVISION)[200 + WINDOW_SESSIONS], 0, -1 / 3, 1 / 3)
    _same(_score(known, REVISION)[210 + WINDOW_SESSIONS], 0, 0, 0)


def test_net_profit_stands_in_only_when_no_operating_forecast_exists() -> None:
    known = _known(forecast_operating_profit=[8, np.nan, 8])
    known["revision_profit"][LAST] = [-5, 5, -5]
    _same(_score(known, REVISION)[LAST], -1 / 6, 1 / 3, -1 / 6)


def test_a_withdrawn_forecast_has_no_revision_score_while_it_is_in_the_window() -> None:
    known = _known()
    known["revision_operating_profit"][:150, 1] = np.nan
    known["revision_operating_profit"][200, 0] = np.nan
    known["revision_operating_profit"][200, 2] = 3
    found = _score(known, REVISION)
    _same(found[149], 0, np.nan, 0)
    _same(found[150], 0, 0, 0)
    _same(found[200], np.nan, -0.25, 0.25)
    _same(found[199 + WINDOW_SESSIONS], np.nan, -0.25, 0.25)
    _same(found[200 + WINDOW_SESSIONS], 0, 0, 0)


def test_fewer_shares_than_a_year_ago_score_higher() -> None:
    known = _known()
    known["shares"][250:] = [11, 9, 10]
    found = _score(known, SHARES)
    _same(found[SESSIONS_A_YEAR - 1], np.nan, np.nan, np.nan)
    _same(found[249], 0, 0, 0)
    _same(found[250], -1 / 3, 1 / 3, 0)
    _same(found[250 + SESSIONS_A_YEAR], 0, 0, 0)


def test_text_lasts_sixty_sessions_and_a_newer_report_replaces_it() -> None:
    known = _known()
    known[TEXT_ITEM][200] = [0.9, 0.5, 0.1]
    known[TEXT_ITEM][230, 0] = 0.0
    found = _score(known, TEXT)
    _same(found[199], np.nan, np.nan, np.nan)
    _same(found[200], *reversed(THREE))
    _same(found[230], -1 / 3, 1 / 3, 0)
    _same(found[199 + WINDOW_SESSIONS], -1 / 3, 1 / 3, 0)
    _same(found[200 + WINDOW_SESSIONS], 0, np.nan, np.nan)
    _same(found[230 + WINDOW_SESSIONS], np.nan, np.nan, np.nan)


def test_families_are_averaged_over_the_ones_that_have_a_value() -> None:
    known = _known(equity=[30, 60, 90], forecast_profit=[3, 6, 9], forecast_dividend=[1, 2, 3])
    known["revision_operating_profit"][LAST] = [9, 0, 6]
    known["shares"][LAST] = [9, np.nan, 11]
    _same(_score(known, *B0)[LAST], (-1 / 3 + 1 / 3 + 1 / 4) / 3, (0 - 1 / 3) / 2, (1 / 3 + 0 - 1 / 4) / 3)
    np.testing.assert_array_equal(_score(known, *B0_WITH_TEXT), _score(known, *B0))


def test_only_members_set_the_ranks_and_others_are_placed_among_them() -> None:
    known = _known(4, shares=[10, 10, 10, 10])
    known["shares"][LAST] = [12, 11, 9, 10]
    known[f"in_{UNIVERSE}"][:, 3] = 0
    _same(_score(known, SHARES)[LAST], *THREE, 1 / 6)


def _noisy(days: tuple[date, ...], stocks: int = 24) -> Panel:
    rng, shape = np.random.default_rng(3), (len(days), stocks)
    known = {i.name: np.ones(shape) for i in KNOWN}
    price = 1000 * np.cumprod(1 + rng.normal(0, 0.01, shape), axis=0)
    known |= {name: price for name in ("open", "close", "index_open", "index_close")}
    known |= {"market_cap": price * rng.uniform(1e6, 1e8, stocks), "turnover": np.full(shape, 3e9),
              "sector33": np.tile(np.arange(stocks) % 4 + 1.0, (len(days), 1)),
              **{name: rng.uniform(1, 2, stocks) * 1e9 * np.ones(shape) for name in ("equity", "forecast_profit", "forecast_operating_profit")},
              "shares": np.cumprod(1 + rng.normal(0, 1e-3, shape), axis=0),
              **{name: np.where(rng.random(shape) < 0.01, rng.normal(0, 1e8, shape), 0) for name in ("revision_profit", "revision_operating_profit")}}
    known["revision_operating_profit"][100, 5] = np.nan
    outcomes = {i.name: np.zeros(shape) for i in OUTCOMES} | {"buyable": np.ones(shape), "sellable": np.ones(shape)}
    outcomes["return_open"] = outcomes["return_close"] = np.vstack([price[1:] / price[:-1] - 1, np.zeros(stocks)])
    level = 1000 * np.cumprod(1 + rng.normal(0, 0.01, len(days)))
    return Panel(days, tuple(f"{1000 + j}0" for j in range(stocks)), Known({k: v.astype(np.float32) for k, v in known.items()}),
                 Outcomes({k: v.astype(np.float32) for k, v in outcomes.items()}), {s.name: s.version for s in SPECS.values()},
                 Benchmarks({i.name: level for i in BENCHMARKS}))


PANEL = _noisy(DAYS)


def test_no_score_changes_when_the_future_does() -> None:
    events = [(code, f"{DAYS[row]} 15:00", 0.1 * row) for row in (50, 120, 400) for code in PANEL.codes[:9]]
    known = attach_events(PANEL, TEXT_ITEM, events).known
    rng, rows = np.random.default_rng(1), range(260, 480, 40)

    def ask(seen: Known) -> np.ndarray:
        return score(seen, B0_WITH_TEXT, UNIVERSE)

    values = lookahead.scores_without_future(ask, known, rows, rng)
    lookahead.refuse_fixed_positions(ask, known, values, rows, rng)
    lookahead.refuse_future_on_any_day(ask, known, values, rows)
    later = Known({name: np.where(np.arange(len(DAYS))[:, None] > 300, 7.0, v) if not name.startswith("in_") else v for name, v in known.items()})
    np.testing.assert_array_equal(ask(later)[:301], ask(known)[:301])
    for days in (1, 59, 61, 246):
        np.testing.assert_array_equal(ask(Known({name: v[:days] for name, v in known.items()})), ask(known)[:days])
    assert np.isfinite(values).any()


def _text_files(folder: Path) -> tuple[Path, Path]:
    answers, documents = folder / "answers.db", folder / "documents.jsonl"
    with sqlite3.connect(answers) as db:
        db.execute("CREATE TABLE answers (doc_id, version, qid, prob)")
        db.executemany("INSERT INTO answers VALUES (?, ?, ?, ?)", [
            *(("a", TEXT_VERSION, q, 0.5 if sign > 0 else 0.25) for q, sign in QUESTIONS.items()),
            ("a", TEXT_VERSION, "now-leading-orders_down", 1.0), ("a", "older", "now-leading-orders_up", 0.0),
            ("half", TEXT_VERSION, "now-leading-orders_up", 0.5)])
    documents.write_text("\n".join(map(json.dumps, [
        {"meta": {}}, *({"doc_id": d, "code": "10000", "available_at": f"{DAYS[210]} 15:00"} for d in ("a", "half", "unanswered"))])))
    return answers, documents


def test_text_is_the_signed_sum_of_the_six_answers(tmp_path: Path) -> None:
    assert list(text_events(*_text_files(tmp_path))) == [("10000", f"{DAYS[210]} 15:00", pytest.approx(5 * 0.5 - 0.25))]


def test_explained_part_and_rest_add_up_to_the_excess() -> None:
    rng = np.random.default_rng(0)
    value, size, luck = rng.normal(0.001, 0.01, (3, 400))
    found = explain(0.5 * value - 0.25 * size + 1e-9 * luck + 1e-4, value, size, 5)
    assert (found.value_beta, found.size_beta) == pytest.approx((0.5, -0.25), abs=1e-5)
    assert found.rest == pytest.approx(1e-4 * SESSIONS_A_YEAR, rel=1e-3) and found.rest_t > 100
    mean = (0.5 * value - 0.25 * size + 1e-9 * luck + 1e-4).mean() * SESSIONS_A_YEAR
    assert found.value_part + found.size_part + found.rest == pytest.approx(mean)


def test_edge_returns_hold_the_groups_of_the_day_before() -> None:
    market, moves = Market(PANEL), PANEL.outcomes["return_close"].astype(float)
    values = np.tile(np.arange(24.0), (len(DAYS), 1))
    values[100:] *= -1
    found = edge_returns(market, values)
    assert found[100] == pytest.approx(moves[100, -7:].mean() - moves[100, :7].mean(), abs=1e-7)
    assert found[101] == pytest.approx(moves[101, :7].mean() - moves[101, -7:].mean(), abs=1e-7)


def test_the_excess_is_compared_with_the_moves_of_the_same_days() -> None:
    market = Market(PANEL)
    values = score(PANEL.known, (VALUE,), UNIVERSE)
    record = simulate(market, values, Picks(7), 10 ** 10, first=DAYS[100], last=DAYS[400])
    styles = Styles(market, values)
    held = [np.corrcoef(styles.value[100 + shift:400 + shift], record.returns)[0, 1] for shift in (-1, 0, 1)]
    assert held[1] > 0.5 > 0.2 > max(held[0], held[2])
    assert styles.explain(record).value_beta > 0.2


@pytest.fixture
def small(tmp_path: Path, monkeypatch) -> list[str]:
    save(_noisy(DAYS[:260]), tmp_path / "panel")
    stages = (Stage("design", DAYS[5], DAYS[259], "full"),)
    specs = {name: replace(spec, stages=stages, gates=replace(spec.gates, neutralizers=("size",))) for name, spec in SPECS.items()}
    cell = Cell(UNIVERSE, 30_000_000, TILT_5, STEADY)
    for name, value in {"SPECS": specs, "CELLS": (cell, replace(cell, shape=run_baseline.CORE_20)), "SEEDS": 2, "FIRST": DAYS[200],
                        "LAST": DAYS[240], "TEXT_FIRST": DAYS[220], "SPANS": {"2017〜2018": (2017, 2018)},
                        "BUNDLES": {name: baseline.BUNDLES[name] for name in ("B0", "B0＋本文")}}.items():
        monkeypatch.setattr(run_baseline, name, value)
    answers, documents = _text_files(tmp_path)
    return ["--panel", str(tmp_path / "panel"), "--answers", str(answers), "--documents", str(documents)]


def _forbidden(known: Known) -> None:
    raise AssertionError("本物の式を使った")


def test_without_real_the_true_formulas_are_never_called(small, tmp_path: Path, monkeypatch) -> None:
    for family in B0_WITH_TEXT:
        monkeypatch.setitem(vars(family), "parts", _forbidden)
    assert main([*small, "--out", str(tmp_path / "out")]) == 0
    shown = (tmp_path / "out" / "report.md").read_text()
    assert "乱数のB0" in shown and all(shown.count(name) == shown.count(f"乱数の{name}") for name in ("B0", *(f.name for f in B0_WITH_TEXT)))
    with pytest.raises(AssertionError, match="本物の式を使った"):
        main([*small, "--out", str(tmp_path / "true"), "--real", "--ledger", str(tmp_path / "ledger.db")])


@pytest.mark.parametrize("flags", [["--real"], ["--ledger", "ledger.db"]])
def test_real_and_ledger_come_together(small, tmp_path: Path, flags: list[str]) -> None:
    with pytest.raises(SystemExit):
        main([*small, "--out", str(tmp_path / "out"), *flags])
    assert not (tmp_path / "out").exists()


def test_a_stopped_run_continues_to_the_same_report(small, tmp_path: Path, monkeypatch) -> None:
    whole, broken = tmp_path / "whole", tmp_path / "broken"
    main([*small, "--out", str(whole)])
    true_cell, calls = run_baseline.Desk.cell, []

    def stops_on_the_second(desk, cell):
        calls.append(cell.key)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return true_cell(desk, cell)

    monkeypatch.setattr(run_baseline.Desk, "cell", stops_on_the_second)
    with pytest.raises(KeyboardInterrupt):
        main([*small, "--out", str(broken)])
    main([*small, "--out", str(broken)])
    assert calls == [run_baseline.CELLS[0].key, run_baseline.CELLS[1].key, run_baseline.CELLS[1].key]
    for name in ("report.json", "report.md"):
        assert (broken / name).read_text() == (whole / name).read_text()
    monkeypatch.setattr(run_baseline, "SEEDS", 3)
    with pytest.raises(SystemExit, match="seeds"):
        main([*small, "--out", str(broken)])


def test_the_true_run_marks_text_as_found_afterwards(small, tmp_path: Path) -> None:
    main([*small, "--out", str(tmp_path / "out"), "--real", "--ledger", str(tmp_path / "ledger.db")])
    shown = (tmp_path / "out" / "report.md").read_text()
    assert shown.startswith("# 基準 B0 の成績") and shown.index("## 主な組み合わせ") < shown.index("## 参考")
    rows = [line for line in shown.splitlines() if line.startswith("|") and "本文" in line and "短信の本文を外す" not in line]
    assert rows and all("※" in line for line in rows)


def test_random_scores_stay_as_long_as_b0_does() -> None:
    known = random_material(PANEL).plain.known["random_0"].astype(float)
    kept = np.mean([np.corrcoef(a, b)[0, 1] for a, b in zip(known, known[SPEC.horizon_sessions:])])
    assert kept == pytest.approx(run_baseline.NOISE_KEPT_AFTER_HORIZON, abs=0.05)
    assert baseline.BUNDLES["B0"] == (VALUE, REVISION, SHARES)
