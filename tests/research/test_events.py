from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.research import referee
from app.research.ledger import Ledger
from app.research.lookahead import seen_on, seen_on_each
from app.research.panel import Known, Outcomes, Panel
from app.research.referee import DesignReport, Proposal, ValidationVerdict, basis_of, design, referee_digest, sealed, validation
from app.research.scoring import forward_returns
from app.research.spec import SPEC, Stage
from tests.research.world import tradable

SESSIONS = tuple(d for n in range(1500) if (d := date(2017, 1, 2) + timedelta(days=n)).weekday() < 5)
STAGES = (Stage("design", SESSIONS[5], SESSIONS[450], "full"), Stage("validation", SESSIONS[451], SESSIONS[750], "verdict"),
          Stage("sealed", SESSIONS[751], SESSIONS[1000], "none"))
EVENT_SPEC = replace(SPEC, stages=STAGES, gates=replace(SPEC.gates, neutralizers=("size", "sector33")))
ROWS, CODES, LARGE = 1060, 60, 40
LATE, LATE_ROW = slice(50, 55), 300
BIGGER = slice(24, LARGE)


def _floats(arrays: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {name: np.asarray(values, dtype=np.float32) for name, values in arrays.items()}


def _bare(style_return: float = 0.0, seed: int = 7) -> Panel:
    rng = np.random.default_rng(seed)
    moves = rng.normal(0, 0.02, (ROWS, CODES)) + style_return * (np.arange(CODES) / CODES - 0.5)
    inside = np.ones((ROWS, CODES))
    inside[:LATE_ROW, LATE] = 0
    ones = np.ones((ROWS, CODES))
    known = {"market_cap": ones * 10 ** np.linspace(10, 14, CODES), "sector33": ones * (np.arange(CODES) % 3 + 1),
             "in_TOPIX500": inside * (np.arange(CODES) < LARGE), "in_TOPIX1000": inside,
             "forecast_year_end": ones * (17000.0 + 365 * (np.arange(ROWS) // 250))[:, None], "noise": rng.standard_normal((ROWS, CODES))}
    outcomes = {"return_open": moves, "buyable": ones, "sellable": ones, "delisted": 0 * ones}
    return tradable(Panel(SESSIONS[:ROWS], tuple(f"{i:04}0" for i in range(CODES)), Known(_floats(known)), Outcomes(_floats(outcomes)), {}))


def _with(panel: Panel, known: dict[str, np.ndarray] | None = None, **outcomes: np.ndarray) -> Panel:
    return tradable(replace(panel, known=Known({**panel.known, **_floats(known or {})}), outcomes=Outcomes({**panel.outcomes, **_floats(outcomes)})))


def _events(seed: int, chance: float = 0.01, columns: slice = slice(None)) -> np.ndarray:
    out = np.full((ROWS, CODES), np.nan)
    drawn = np.random.default_rng(seed).random((ROWS, CODES)) < chance
    out[:, columns][drawn[:, columns]] = 1.0
    return out


def _planted(events: np.ndarray, a_day: float, hold: int) -> Panel:
    bare, earned = _bare(), np.zeros((ROWS, CODES), dtype=bool)
    for row, column in np.argwhere(np.isfinite(events)):
        earned[row + 1:row + 1 + hold, column] = True
    return _with(bare, {"event": events}, return_open=bare.outcomes["return_open"] + a_day * earned)


def _proposal(name: str = "event", score: Callable[[Known], np.ndarray] | None = None, direction: int = 1, hold: int | None = 20) -> Proposal:
    return Proposal(name, "試験", "理由", "出典", direction, score or (lambda known: known[name]), hold=hold)


def _gates(report: DesignReport) -> list[str]:
    return [name for name, _ in report.failures]


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    return Ledger(tmp_path / "ledger.db")


@pytest.mark.parametrize("hold", [0, 1, 21, 40])
def test_only_two_holding_periods_can_be_proposed(hold: int) -> None:
    with pytest.raises(ValueError, match="20 か 60"):
        _proposal(hold=hold)


@pytest.mark.parametrize(("hold", "a_day", "direction"), [(20, 0.003, 1), (20, -0.005, -1), (60, 0.003, 1)])
def test_a_planted_effect_passes_every_stage_and_later_stages_show_no_numbers(
        ledger: Ledger, hold: int, a_day: float, direction: int) -> None:
    panel, proposal = _planted(_events(1, 0.2 / hold), a_day, hold), _proposal(direction=direction, hold=hold)
    report = design(ledger, panel, proposal, EVENT_SPEC)
    assert report.passed and report.hold == hold and report.trial == 1
    assert report.strengths["TOPIX500"].mean == pytest.approx(20 * abs(a_day), abs=0.02)
    assert validation(ledger, panel, "束", [proposal], EVENT_SPEC) == ValidationVerdict("束", True)
    sealed(ledger, panel, "束", [proposal], EVENT_SPEC)


def test_the_wrong_direction_fails(ledger: Ledger) -> None:
    report = design(ledger, _planted(_events(1), 0.003, 20), _proposal(direction=-1), EVENT_SPEC)
    assert _gates(report) == ["ic", "same_sign"] and report.strengths["TOPIX500"].t < -3


def test_an_effect_that_ends_with_design_fails_validation(ledger: Ledger) -> None:
    panel = _planted(_events(1), 0.003, 20)
    moves = np.array(panel.outcomes["return_open"])
    moves[451:] = _bare().outcomes["return_open"][451:]
    panel = _with(panel, return_open=moves)
    assert design(ledger, panel, _proposal(), EVENT_SPEC).passed
    assert validation(ledger, panel, "束", [_proposal()], EVENT_SPEC) == ValidationVerdict("束", False)


def test_events_only_on_one_style_do_not_earn_what_the_style_earns(tmp_path: Path) -> None:
    drift, found = [], []
    for seed in range(12):
        panel = _with(_bare(style_return=0.01, seed=seed), {"event": _events(seed, 0.04, BIGGER)})
        moves = panel.outcomes["return_open"][:450]
        drift.append(20 * (moves[:, BIGGER].mean() - moves[:, :LARGE].mean()))
        found.append(design(Ledger(tmp_path / f"{seed}.db"), panel, _proposal(), EVENT_SPEC).strengths["TOPIX500"])
    assert np.mean(drift) > 0.035
    assert abs(np.mean([s.mean for s in found])) < 0.2 * np.mean(drift)
    assert abs(np.median([s.t for s in found])) < 1


def test_an_event_that_cannot_be_traded_at_the_next_open_is_dropped(ledger: Ledger, tmp_path: Path) -> None:
    fair, blocked = _events(1), _events(2, 0.003)
    blocked[np.isfinite(fair)] = np.nan
    buyable, sellable = np.ones((ROWS, CODES)), np.ones((ROWS, CODES))
    for n, (row, column) in enumerate(np.argwhere(np.isfinite(blocked[:-1]))):
        (buyable if n % 2 else sellable)[row + 1, column] = 0
    panel = _with(_bare(), {"fair": fair, "event": np.where(np.isfinite(fair), fair, blocked)}, buyable=buyable, sellable=sellable)
    alone = design(ledger, panel, _proposal("fair"), EVENT_SPEC)
    together = design(Ledger(tmp_path / "other.db"), panel, _proposal("event"), EVENT_SPEC)
    assert together.strengths == alone.strengths and alone.trial == 1


@pytest.mark.parametrize("score", [
    lambda known: np.where(np.arange(len(known["event"]))[:, None] < 150, known["event"], np.nan),
    lambda known: np.full(known["event"].shape, np.nan),
    lambda known: np.isfinite(known["event"]).astype(float),
])
def test_too_few_or_too_many_events_are_refused_before_counting(ledger: Ledger, score) -> None:
    report = design(ledger, _with(_bare(), {"event": _events(1)}), _proposal("few", score), EVENT_SPEC)
    assert _gates(report) == ["coverage"] and report.strengths is None and ledger.trials() == 0


def _tomorrow(known: Known) -> np.ndarray:
    price = known["close"]
    return np.vstack([price[1:], price[-1:]]) / price - 1


def _rises_tomorrow(known: Known) -> np.ndarray:
    return np.where(_tomorrow(known) > 0.045, 1.0, np.nan)


def _forgets_events_before_a_fall(known: Known) -> np.ndarray:
    return np.where(_tomorrow(known) < -0.02, np.nan, known["event"])


@pytest.mark.parametrize("score", [_rises_tomorrow, _forgets_events_before_a_fall])
def test_events_chosen_by_looking_ahead_never_pass(ledger: Ledger, monkeypatch: pytest.MonkeyPatch, score) -> None:
    panel = _planted(_events(1), 0.004, 20)
    moves = np.array(panel.outcomes["return_open"])
    for lag in range(1, 11):
        moves[lag:] += 0.01 * (_tomorrow(panel.known)[:-lag] > 0.045)
    panel = _with(panel, return_open=moves)
    assert _gates(design(ledger, panel, _proposal("cheat", score), EVENT_SPEC))[0].startswith("look_ahead")
    monkeypatch.setattr(referee.lookahead, "cut_rows", lambda rows, rng: [])
    assert _gates(design(ledger, panel, _proposal("cheat", score), EVENT_SPEC)) == ["look_ahead_every_day"]


@pytest.mark.parametrize("score", [
    lambda known: np.where((np.arange(CODES) < 8) & (np.arange(len(known["event"])) % 15 == 0)[:, None], 1.0, np.nan),
    lambda known: np.where(known["forecast_year_end"] < 17500, known["event"], np.nan),
    lambda known: np.where((known["forecast_year_end"] > 17500) & (known["noise"] > 2.5), 1.0, known["event"]),
])
def test_events_tied_to_positions_or_dates_are_refused(ledger: Ledger, score) -> None:
    report = design(ledger, _with(_bare(), {"event": _events(1, 0.02)}), _proposal("cheat", score), EVENT_SPEC)
    assert _gates(report) == ["fixed_positions"] and ledger.trials() == 0


def test_returns_outside_the_stage_are_not_read(ledger: Ledger, tmp_path: Path) -> None:
    panel = _with(_bare(), {"event": _events(1)})
    moves = np.array(panel.outcomes["return_open"])
    moves[:6], moves[450:475] = 9.0, 9.0
    report = design(ledger, panel, _proposal(), EVENT_SPEC)
    assert design(Ledger(tmp_path / "other.db"), _with(panel, return_open=moves), _proposal(), EVENT_SPEC).strengths == report.strengths


def test_stocks_that_joined_within_the_holding_period_are_neither_held_nor_compared(ledger: Ledger, tmp_path: Path) -> None:
    panel = _with(_bare(), {"event": _events(1)})
    moves = np.array(panel.outcomes["return_open"])
    moves[LATE_ROW:LATE_ROW + 20, LATE] = -0.5
    report = design(ledger, panel, _proposal(), EVENT_SPEC)
    assert design(Ledger(tmp_path / "other.db"), _with(panel, return_open=moves), _proposal(), EVENT_SPEC).strengths == report.strengths
    moves[LATE_ROW + 20:LATE_ROW + 25, LATE] = -0.5
    later = design(Ledger(tmp_path / "later.db"), _with(panel, return_open=moves), _proposal(), EVENT_SPEC)
    assert later.strengths["TOPIX1000"] != report.strengths["TOPIX1000"]


def test_both_holding_periods_are_two_trials_and_a_flip_is_a_copy(ledger: Ledger) -> None:
    panel = _with(_bare(), {"event": _events(1, 0.008)})
    assert [design(ledger, panel, _proposal(hold=hold), EVENT_SPEC).trial for hold in (20, 60, 20)] == [1, 2, 1]
    flipped = design(ledger, panel, _proposal(direction=-1), EVENT_SPEC)
    assert _gates(flipped) == ["similarity"] and flipped.similarity == pytest.approx(1.0) and flipped.nearest_trial == 1


def test_an_event_and_a_ranking_are_judged_and_sealed_as_one_bundle(ledger: Ledger) -> None:
    panel = _planted(_events(1), 0.003, 20)
    ahead = forward_returns(panel, EVENT_SPEC, range(ROWS - 21))
    panel = _with(panel, {"skill": np.vstack([ahead / ahead.std() + np.random.default_rng(3).standard_normal(ahead.shape), np.zeros((21, CODES))])})
    bundle = [_proposal(), _proposal("skill", hold=None)]
    assert all(design(ledger, panel, p, EVENT_SPEC).passed for p in bundle)
    assert validation(ledger, panel, "束", bundle, EVENT_SPEC).passed
    sealed(ledger, panel, "束", bundle, EVENT_SPEC)
    assert ledger.opening("sealed", {1, 2}).passed


def test_a_report_kept_before_holding_periods_existed_is_still_read(ledger: Ledger) -> None:
    panel, proposal = _bare(), _proposal("noise", hold=None)
    report = design(ledger, panel, proposal, EVENT_SPEC)
    row = {k: getattr(proposal, k) for k in ("name", "family", "reason", "source", "direction", "parent")}
    old = {k: v for k, v in asdict(report).items() if k not in ("hold", "increment")}
    ledger.finish(ledger.submit(basis_of(panel, EVENT_SPEC), referee_digest(), row), 1, report.passed, report.failures, old)
    assert design(ledger, panel, proposal, EVENT_SPEC).strengths == report.strengths and ledger.trials() == 1


def test_growing_day_by_day_shows_the_same_as_cutting_each_day() -> None:
    known, rows = _bare().known, (3, 4, 40, LATE_ROW - 1, LATE_ROW, LATE_ROW + 1, 420)
    for row, grown in zip(rows, seen_on_each(known, rows)):
        cut = seen_on(known, row)
        for name in known:
            np.testing.assert_array_equal(grown[name], cut[name])
            assert np.isnan(grown[name].base[row + 1:]).all()
