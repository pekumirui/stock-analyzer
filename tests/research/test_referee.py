from __future__ import annotations

import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from app.research import referee
from app.research.ledger import Basis, Ledger, Refused, Snapshot
from app.research.panel import Known, Outcomes, Panel, save
from app.research.pool import holds, pooled
from app.research.referee import (GATES, Gate, Proposal, SealedReceipt, Stopped, ValidationVerdict, bonferroni_line, design,
                                  design_line, scored_rows, sealed, validation)
from app.research.scoring import YEAR_SESSIONS, forward_returns, members, newey_west_t, ranks, slates
from app.research.spec import SMALL_SPEC, SPEC, Stage
from tests.research.world import tradable

SESSIONS = tuple(d for n in range(1500) if (d := date(2017, 1, 2) + timedelta(days=n)).weekday() < 5)
STAGES = (Stage("design", SESSIONS[5], SESSIONS[450], "full"), Stage("validation", SESSIONS[451], SESSIONS[750], "verdict"),
          Stage("sealed", SESSIONS[751], SESSIONS[1000], "none"))
TEST_SPEC = replace(SPEC, stages=STAGES, gates=replace(
    SPEC.gates, neutralizers=("size", "sector33"), ic_step_sessions=5, newey_west_lags=4))
SMALL_TEST_SPEC = replace(TEST_SPEC, name=SMALL_SPEC.name, universes=SMALL_SPEC.universes, primary_universe=SMALL_SPEC.primary_universe)
ROWS, CODES, LARGE, FAINT = 1060, 60, 40, 5
LATE = slice(50, 55)
LATE_ROW = 300


def _panel(seed: int = 1) -> Panel:
    rng = np.random.default_rng(seed)
    moves = rng.normal(0, 0.02, (ROWS, CODES))
    price = 1000 * np.cumprod(1 + np.vstack([np.zeros(CODES), moves[:-1]]), axis=0)
    inside = np.ones((ROWS, CODES))
    inside[:LATE_ROW, LATE] = 0
    known = {
        "index_close": price, "close": price, "market_cap": price * rng.uniform(1e6, 1e8, CODES),
        "sector33": np.tile(np.arange(CODES) % 3 + 1.0, (ROWS, 1)), "scale": np.ones((ROWS, CODES)),
        "in_TOPIX500": inside * (np.arange(CODES) < LARGE), "in_TOPIX1000": inside,
        "in_OUTSIDE500": inside * (np.arange(CODES) >= LARGE), "in_OUTSIDE1000": inside * (np.arange(CODES) >= LARGE),
        "forecast_year_end": np.tile(17000.0 + 365 * (np.arange(ROWS) // 250)[:, None], (1, CODES)),
        "noise": rng.standard_normal((ROWS, CODES)), "other": rng.standard_normal((ROWS, CODES)),
    }
    ones = np.ones((ROWS, CODES))
    outcomes = {"return_open": moves, "buyable": ones, "sellable": ones, "delisted": 0 * ones}
    bare = tradable(Panel(SESSIONS[:ROWS], tuple(f"{i:04}0" for i in range(CODES)), Known({k: v.astype(np.float32) for k, v in known.items()}),
                          Outcomes({k: v.astype(np.float32) for k, v in outcomes.items()}), {TEST_SPEC.name: TEST_SPEC.version}))
    ahead = forward_returns(bare, TEST_SPEC, range(ROWS - 21))
    spread = np.nanstd(ahead)
    for name, share in (("skill", 1.0), ("skill2", 0.5), ("skill3", 0.5), ("skill4", 0.5)):
        hint = np.zeros((ROWS, CODES))
        hint[:ROWS - 21] = share * ahead / spread
        known[name] = hint + rng.standard_normal((ROWS, CODES))
    faint = np.random.default_rng(10)
    for i in range(FAINT):
        hint = np.zeros((ROWS, CODES))
        hint[:ROWS - 21] = np.where(np.arange(ROWS - 21) < 451, 1.0, 0.035)[:, None] * ahead / spread
        known[f"faint{i}"] = hint + faint.standard_normal((ROWS, CODES))
    known["lucky"] = known["skill"].copy()
    known["lucky"][451:] = known["noise"][451:]
    return replace(bare, known=Known({**bare.known, **{k: known[k].astype(np.float32) for k in known.keys() - bare.known.keys()}}))


PANEL = _panel()


def _proposal(name: str, score=None, direction: int = 1) -> Proposal:
    return Proposal(name, "試験", "理由", "出典", direction, score or (lambda known: known[name]))


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    return Ledger(tmp_path / "ledger.db")


def _design(ledger: Ledger, *args, **kwargs):
    return design(ledger, PANEL, _proposal(*args, **kwargs), TEST_SPEC)


def _gates(report) -> list[str]:
    return [name for name, _ in report.failures]


def _all_text(ledger: Ledger, *tables: str) -> str:
    with ledger.engine.connect() as conn:
        return "".join(str(conn.execute(text(f"SELECT * FROM {t}")).all()) for t in tables)


def test_forward_return_starts_at_the_next_open_and_stops_when_the_stock_is_gone() -> None:
    moves, flags = np.full((30, 3), 0.01, np.float32), np.ones((30, 3), np.float32)
    gone, stuck = np.zeros((30, 3), np.float32), flags.copy()
    moves[:3], gone[6, 1], moves[7:, 1], stuck[3, 2] = 0.5, 1, np.nan, 0
    panel = Panel(SESSIONS[:30], ("10010", "10020", "10030"), Known({}),
                  Outcomes({"return_open": moves, "buyable": stuck, "sellable": flags, "delisted": gone}), {})
    whole, left, unfilled = forward_returns(panel, TEST_SPEC, [2])[0]
    assert whole == pytest.approx(1.01 ** 20 - 1, rel=1e-5)
    assert left == pytest.approx(1.01 ** 4 - 1, rel=1e-5)
    assert np.isnan(unfilled)


def test_ranks_share_ties_and_are_centred() -> None:
    assert ranks(np.array([[3.0], [1.0], [1.0], [2.0]]))[:, 0].tolist() == [1.5, -1.0, -1.0, 0.5]


def test_newey_west_matches_the_textbook_sum() -> None:
    x = np.array([1.0, 3.0, 2.0, 5.0, 4.0])
    e = x - 3
    variance = (e @ e + 2 * (2 / 3) * (e[1:] @ e[:-1]) + 2 * (1 / 3) * (e[2:] @ e[:-2])) / 4
    assert newey_west_t(x, 2) == pytest.approx(3 / np.sqrt(variance / 5))
    assert newey_west_t(x, 0) == pytest.approx(3 / (x.std(ddof=1) / np.sqrt(5)))


def test_neutral_score_ignores_what_the_neutralizers_explain(ledger: Ledger) -> None:
    report = _design(ledger, "size again", lambda known: known["market_cap"])
    assert report.strengths["TOPIX500"].days == 0 and not report.passed


def test_undecided_universe_days_are_skipped() -> None:
    known = {k: v.copy() for k, v in PANEL.known.items()}
    known["in_TOPIX1000"][:100, 45:] = np.nan
    panel = replace(PANEL, known=Known(known))
    rows = scored_rows(panel, TEST_SPEC, "design")
    assert members(panel.known, "TOPIX1000", 99) is None
    assert min(s.row for s in slates(panel, TEST_SPEC, "TOPIX1000", rows)) >= 100
    assert min(s.row for s in slates(panel, TEST_SPEC, "TOPIX500", rows)) == 5


def test_every_spec_neutralizer_is_defined() -> None:
    known = {k: v.copy() for k, v in PANEL.known.items()} | {"equity": PANEL.known["market_cap"], "turnover": PANEL.known["close"]}
    panel = replace(PANEL, known=Known(known))
    assert slates(panel, replace(TEST_SPEC, gates=SPEC.gates), "TOPIX500", [YEAR_SESSIONS + 5])[0].exposures.shape == (LARGE, 9)


def test_a_real_signal_passes_design_and_returns_every_number(ledger: Ledger) -> None:
    report = _design(ledger, "skill")
    assert report.passed and report.failures == ()
    assert report.trial == report.trials == 1 and report.line == TEST_SPEC.gates.min_t
    assert set(report.strengths) == set(report.daily_ic) == {"TOPIX500", "TOPIX1000"}
    ic = np.array(list(report.daily_ic["TOPIX500"].values()))
    assert report.strengths["TOPIX500"].mean == pytest.approx(ic.mean())


def test_direction_decides_the_sign(ledger: Ledger) -> None:
    report = _design(ledger, "against", lambda known: known["skill"], direction=-1)
    assert report.strengths["TOPIX500"].t < -3 and _gates(report) == ["ic", "same_sign"]


def test_line_rises_with_trials_and_never_falls_below_the_floor() -> None:
    assert design_line(TEST_SPEC, 1, 73) == TEST_SPEC.gates.min_t
    assert design_line(TEST_SPEC, 1000, 73) == bonferroni_line(0.025, 1000, 73) > TEST_SPEC.gates.min_t


@pytest.mark.parametrize(("freedom", "tests", "published"), [
    (23, 1, 2.0687), (23, 3, 2.5820), (72, 1, 1.9935), (72, 100, 3.6460), (72, 1000, 4.3151)])
def test_line_is_the_student_quantile(freedom: int, tests: int, published: float) -> None:
    assert bonferroni_line(0.025, tests, freedom + 1) == pytest.approx(published, abs=5e-4)


def test_too_few_days_never_pass(ledger: Ledger) -> None:
    with pytest.raises(Refused, match="10 日しか無く"):
        bonferroni_line(0.025, 1, 10)
    assert bonferroni_line(0.025, 1, 11) > 2.2
    short = replace(TEST_SPEC, stages=(replace(STAGES[0], last=SESSIONS[75]), *STAGES[1:]))
    report = design(ledger, PANEL, _proposal("skill"), short)
    assert _gates(report) == ["ic"] and report.line is None and "10 日しか無く" in report.failures[0][1]


def test_a_stage_with_too_few_days_is_refused_before_opening(ledger: Ledger) -> None:
    short = replace(TEST_SPEC, stages=(STAGES[0], replace(STAGES[1], last=SESSIONS[520]), STAGES[2]))
    assert design(ledger, PANEL, _proposal("skill"), short).passed
    with pytest.raises(Refused, match="10 日しか無く"):
        validation(ledger, PANEL, "束", [_proposal("skill")], short)
    assert _all_text(ledger, "research_openings") == "[]"


def test_trials_count_scored_ideas_once_and_nothing_else(ledger: Ledger) -> None:
    first = _design(ledger, "noise")
    again = _design(ledger, "renamed", lambda known: known["noise"] * 2 + 1)
    assert not first.passed and again.trial == first.trial and again.strengths == first.strengths and again.name == "renamed"
    assert _gates(_design(ledger, "future", lambda known: np.roll(known["close"], -1, axis=0))) == ["look_ahead"]
    assert _gates(_design(ledger, "broken", lambda known: known["no such item"])) == ["look_ahead"]
    assert _gates(_design(ledger, "shape", lambda known: known["close"][:, :3])) == ["look_ahead"]
    assert _gates(_design(ledger, "sparse", lambda known: np.where(np.arange(CODES) < 10, known["other"], np.nan))) == ["coverage"]
    assert ledger.trials() == 1
    assert _design(ledger, "other").trials == 2
    assert _all_text(ledger, "research_attempts").count("試験") == 7


def test_a_crash_after_counting_keeps_the_count_and_a_rerun_does_not_add_one(
        ledger: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patched:
        patched.setattr(referee, "strength", lambda *a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            _design(ledger, "noise")
    assert ledger.trials() == 1
    assert _design(ledger, "noise").trials == 1


@pytest.mark.parametrize("direction", [1, -1])
def test_a_near_copy_is_refused_without_showing_its_score(ledger: Ledger, direction: int) -> None:
    _design(ledger, "noise")
    report = _design(ledger, "copy", lambda known: known["noise"] + 0.3 * known["other"], direction)
    assert _gates(report) == ["similarity"] and report.strengths is None and report.nearest_trial == 1
    assert ledger.trials() == 1


def test_a_flipped_direction_is_the_same_idea_and_is_refused(ledger: Ledger) -> None:
    _design(ledger, "noise")
    assert _gates(_design(ledger, "noise", direction=-1)) == ["similarity"]


def test_adding_a_neutralizer_does_not_hide_a_copy(ledger: Ledger) -> None:
    _design(ledger, "noise")
    report = _design(ledger, "disguised", lambda known: known["noise"] + 1.5 * np.log(known["market_cap"]))
    assert _gates(report) == ["similarity"]


def test_the_same_idea_on_a_new_panel_is_scored_again_under_its_first_number(ledger: Ledger) -> None:
    _design(ledger, "noise")
    order = [*range(1, CODES), 0]
    moved = Panel(PANEL.sessions, tuple(PANEL.codes[j] for j in order), Known({k: v[:, order] for k, v in PANEL.known.items()}),
                  Outcomes({k: v[:, order] for k, v in PANEL.outcomes.items()}), PANEL.spec_versions)
    report = design(ledger, moved, _proposal("noise"), TEST_SPEC)
    assert report.trial == 1 and report.strengths is not None and ledger.trials() == 1


def test_the_same_idea_under_new_rules_keeps_its_number_and_can_still_pass(ledger: Ledger) -> None:
    _design(ledger, "skill")
    report = design(ledger, PANEL, _proposal("skill"), replace(TEST_SPEC, version=9, gates=replace(TEST_SPEC.gates, ic_step_sessions=10)))
    assert report.passed and report.trial == 1 and report.strengths["TOPIX500"].days < 50
    with pytest.raises(Refused, match="この行列と評価仕様で"):
        validation(ledger, PANEL, "束", [_proposal("skill")], replace(TEST_SPEC, version=10))


@pytest.mark.parametrize("primary", [SMALL_SPEC.primary_universe, TEST_SPEC.primary_universe])
def test_the_same_idea_under_the_other_spec_is_one_more_trial(ledger: Ledger, primary: str) -> None:
    small = replace(SMALL_TEST_SPEC, primary_universe=primary, universes=(*SMALL_SPEC.universes, *SPEC.universes))
    assert _design(ledger, "noise").trials == 1
    report = design(ledger, PANEL, _proposal("noise"), small)
    assert report.trial == report.trials == 2 and report.nearest_trial is None
    assert design(ledger, PANEL, _proposal("noise"), small).trial == 2 and _design(ledger, "noise").trial == 1
    assert _gates(design(ledger, PANEL, _proposal("noise", direction=-1), small)) == ["similarity"]
    assert _design(ledger, "other").trials == ledger.trials() == 3


def test_each_spec_has_its_own_validation_slots_but_one_count_of_seals(ledger: Ledger) -> None:
    names = ("skill", "skill2", "skill3", "skill4")
    for spec in (TEST_SPEC, SMALL_TEST_SPEC):
        for name in names:
            assert design(ledger, PANEL, _proposal(name), spec).passed, (spec.name, name)
        for name in names[:3]:
            assert validation(ledger, PANEL, "束", [_proposal(name)], spec).passed, (spec.name, name)
        with pytest.raises(Refused, match=f"{spec.name} の validation に出せるのは 3 束まで"):
            validation(ledger, PANEL, "束", [_proposal(names[3])], spec)
        sealed(ledger, PANEL, spec.name, [_proposal("skill")], spec)
    with ledger.engine.connect() as conn:
        lines = conn.execute(text("SELECT spec_name, line FROM research_openings WHERE stage = 'sealed' ORDER BY opening_id")).all()
    days = len(scored_rows(PANEL, TEST_SPEC, "sealed"))
    assert lines == [("large", bonferroni_line(0.025, 1, days)), ("small", bonferroni_line(0.025, 2, days))]


def test_a_new_gate_is_one_more_row(ledger: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(referee, "GATES", (*GATES, Gate("cost", "scored", lambda case: "費用に負ける")))
    assert _design(ledger, "skill").failures == (("cost", "費用に負ける"),)


def test_simultaneous_trials_are_all_counted(ledger: Ledger) -> None:
    basis = Basis("d" * 64, ("10010",), "large", 1, "f" * 64)
    row = {"name": "n", "family": "f", "reason": "r", "source": "s", "direction": 1, "parent": None}

    def run(_: int) -> int:
        attempt = ledger.submit(basis, "0" * 64, row)
        while True:
            seen = len(ledger.past_trials())
            if trial := ledger.count_trial(attempt, Snapshot(("2017-01-02",), np.zeros((1, 1), np.uint8)), seen):
                return trial

    with ThreadPoolExecutor(6) as pool:
        assert sorted(pool.map(run, range(12))) == list(range(1, 13))
    assert ledger.trials() == 12


def test_the_ledger_only_grows(ledger: Ledger) -> None:
    for name in ("skill", "noise"):
        _design(ledger, name)
    validation(ledger, PANEL, "束", [_proposal("skill")], TEST_SPEC)
    with ledger.engine.connect() as conn:
        tables = conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'research_%'")).scalars().all()
        assert len(tables) == 8
        for table in tables:
            column = conn.execute(text(f"PRAGMA table_info({table})")).all()[0][1]
            for change in (f"UPDATE {table} SET {column} = {column}", f"DELETE FROM {table}"):
                with pytest.raises(DatabaseError, match="足すだけ"):
                    conn.execute(text(change))


def test_cut_days_follow_from_the_ledger_but_differ_between_attempts(ledger: Ledger, tmp_path: Path) -> None:
    rows = range(5, 400, 5)
    drawn = [referee.lookahead.cut_rows(rows, ledger.random(attempt)) for attempt in (1, 1, 2)]
    assert drawn[0] == drawn[1] != drawn[2]
    assert referee.lookahead.cut_rows(rows, Ledger(tmp_path / "other.db").random(1)) != drawn[0]


def test_validation_returns_only_the_verdict(ledger: Ledger, capfd: pytest.CaptureFixture[str]) -> None:
    for name, expected in (("skill", True), ("lucky", False)):
        report = _design(Ledger(Path(ledger.engine.url.database).with_name(f"{name}.db")), name)
        assert report.passed
        own = Ledger(Path(ledger.engine.url.database).with_name(f"{name}.db"))
        verdict = validation(own, PANEL, "束", [_proposal(name)], TEST_SPEC)
        assert verdict == ValidationVerdict("束", expected)
        assert validation(own, PANEL, "束", [_proposal(name)], TEST_SPEC) == verdict
        with own.engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM research_openings")).scalar_one() == 1
            assert [c[1] for c in conn.execute(text("PRAGMA table_info(research_verdicts)"))] == ["opening_id", "passed", "decided_at"]
    assert [f.name for f in fields(ValidationVerdict)] == ["name", "passed"]
    assert [f.name for f in fields(SealedReceipt)] == ["bundle"]
    assert capfd.readouterr() == ("", "")


def _tells_validation(known: Known) -> np.ndarray:
    print("値", known["close"][-1])
    if len(known["close"]) > 700:
        raise ValueError(f"漏らす {known['close'][-1]}")
    return known["skill"]


def test_a_failure_in_validation_says_nothing_about_the_values(
        ledger: Ledger, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> None:
    proposal = _proposal("teller", _tells_validation)
    assert design(ledger, PANEL, proposal, TEST_SPEC).passed
    with pytest.raises(Stopped) as stopped, warnings.catch_warnings(record=True) as warned:
        validation(ledger, PANEL, "束", [proposal], TEST_SPEC)
    assert str(stopped.value) == "validation の採点が途中で止まった。開けたものとして数える"
    assert stopped.value.__context__ is None and stopped.value.__cause__ is None
    assert capfd.readouterr() == ("", "") and not caplog.records and not warned


def test_validation_needs_a_design_pass_and_takes_three_ideas(ledger: Ledger) -> None:
    with pytest.raises(Refused, match="design を通っていない"):
        validation(ledger, PANEL, "束", [_proposal("noise")], TEST_SPEC)
    _design(ledger, "noise")
    with pytest.raises(Refused, match="design を通っていない"):
        validation(ledger, PANEL, "束", [_proposal("noise")], TEST_SPEC)
    names = ("skill", "skill2", "skill3", "skill4")
    for name in names:
        assert _design(ledger, name).passed, name
    for name in names[:3]:
        validation(ledger, PANEL, "束", [_proposal(name)], TEST_SPEC)
    with pytest.raises(Refused, match="3 束まで"):
        validation(ledger, PANEL, "束", [_proposal(names[3])], TEST_SPEC)
    assert validation(ledger, PANEL, "束", [_proposal(names[0])], TEST_SPEC).passed


def test_more_trials_can_close_the_door_to_validation(ledger: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _design(ledger, "skill").passed
    monkeypatch.setattr(referee, "bonferroni_line", lambda rate, tests, days: 1e9)
    with pytest.raises(Refused, match="試行が増えて"):
        validation(ledger, PANEL, "束", [_proposal("skill")], TEST_SPEC)


def test_a_panel_that_ends_too_soon_after_the_stage_is_refused_before_opening(ledger: Ledger) -> None:
    _design(ledger, "skill")
    with pytest.raises(Refused, match="出そろっていない"):
        validation(ledger, PANEL, "束", [_proposal("skill")], replace(TEST_SPEC, stages=(
            STAGES[0], replace(STAGES[1], last=SESSIONS[ROWS - 5]), STAGES[2])))
    assert "skill" not in _all_text(ledger, "research_openings")


def _designed(ledger: Ledger, *names: str) -> list[Proposal]:
    proposals = [_proposal(name) for name in names]
    for p in proposals:
        assert design(ledger, PANEL, p, TEST_SPEC).passed, p.name
    return proposals


def _openings(ledger: Ledger) -> int:
    with ledger.engine.connect() as conn:
        return conn.execute(text("SELECT COUNT(*) FROM research_openings")).scalar_one()


def test_a_bundle_passes_where_none_of_its_ideas_does_alone(ledger: Ledger, tmp_path: Path) -> None:
    faint = _designed(ledger, *(f"faint{i}" for i in range(FAINT)))
    for p in faint:
        alone = Ledger(tmp_path / f"{p.name}.db")
        assert design(alone, PANEL, p, TEST_SPEC).passed
        assert not validation(alone, PANEL, "1 つ", [p], TEST_SPEC).passed, p.name
    assert validation(ledger, PANEL, "束", faint, TEST_SPEC) == ValidationVerdict("束", True)


def test_a_bundle_uses_one_slot_and_an_idea_goes_into_one_bundle(ledger: Ledger) -> None:
    first, second, *rest = _designed(ledger, "skill", "skill2", "skill3", "skill4")
    assert validation(ledger, PANEL, "束 1", [first, second], TEST_SPEC).passed
    assert validation(ledger, PANEL, "同じ束", [second, first], TEST_SPEC) == ValidationVerdict("同じ束", True)
    assert _openings(ledger) == 1
    for again in ([first], [first, rest[0]], [first, second, rest[0]]):
        with pytest.raises(Refused, match="もう開けた"):
            validation(ledger, PANEL, "束 2", again, TEST_SPEC)
    for wrong in ([], [rest[0], rest[0]]):
        with pytest.raises(Refused, match="違う案を 1 つ以上"):
            validation(ledger, PANEL, "束 2", wrong, TEST_SPEC)
    for p in rest:
        assert validation(ledger, PANEL, p.name, [p], TEST_SPEC).passed
    assert _openings(ledger) == 3


def test_the_seal_takes_only_a_bundle_that_passed_validation_as_it_is(ledger: Ledger) -> None:
    first, second, third = _designed(ledger, "skill", "skill2", "skill3")
    validation(ledger, PANEL, "束", [first, second], TEST_SPEC)
    validation(ledger, PANEL, "1 つ", [third], TEST_SPEC)
    for other in ([first], [first, third], [first, second, third]):
        with pytest.raises(Refused, match="この組み合わせの束では validation を通っていない"):
            sealed(ledger, PANEL, "封印", other, TEST_SPEC)
    assert sealed(ledger, PANEL, "封印", [second, first], TEST_SPEC) == SealedReceipt("封印")


def test_a_bundle_that_failed_validation_is_never_sealed(ledger: Ledger) -> None:
    lucky = _designed(ledger, "lucky")
    assert not validation(ledger, PANEL, "束", lucky, TEST_SPEC).passed
    with pytest.raises(Refused, match="validation を通っていない"):
        sealed(ledger, PANEL, "封印", lucky, TEST_SPEC)


def test_a_crash_in_validation_uses_the_slot_and_only_the_same_bundle_can_go_on(
        ledger: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second, third = _designed(ledger, "skill", "skill2", "skill3")
    with monkeypatch.context() as patched:
        patched.setattr(referee, "_holds", lambda *a: 1 / 0)
        with pytest.raises(Stopped):
            validation(ledger, PANEL, "束", [first, second], TEST_SPEC)
    with pytest.raises(Refused, match="もう開けた"):
        validation(ledger, PANEL, "別の束", [first, third], TEST_SPEC)
    assert validation(ledger, PANEL, "束", [first, second], TEST_SPEC).passed and _openings(ledger) == 1


def test_blocks_are_averaged_in_design_units_over_the_ideas_that_have_them() -> None:
    blocks = np.array([[0.2, np.nan, -0.1, np.nan], [0.03, 0.01, np.nan, np.nan]])
    np.testing.assert_allclose(pooled(blocks, [0.1, 0.01]), [2.5, 1, -1, np.nan])


def test_a_bundle_needs_eleven_blocks_and_a_gain_in_every_universe() -> None:
    good, line = 1 + 0.1 * np.random.default_rng(0).standard_normal(24), partial(bonferroni_line, 0.025, 3)
    assert holds({"a": good, "b": good}, "a", line, 0) and not holds({"a": good, "b": -good}, "a", line, 0)
    few = np.where(np.arange(24) < 10, good, np.nan)
    assert not holds({"a": few, "b": good}, "a", line, 0) and not holds({"a": good, "b": few}, "a", line, 0)


def _validated(ledger: Ledger, *names: str) -> list[Proposal]:
    proposals = _designed(ledger, *names)
    for p in proposals:
        assert validation(ledger, PANEL, p.name, [p], TEST_SPEC).passed
    return proposals


def test_the_seal_opens_once_per_idea_and_returns_nothing(ledger: Ledger, capfd: pytest.CaptureFixture[str]) -> None:
    skill, second = _validated(ledger, "skill", "skill2")
    assert sealed(ledger, PANEL, "束 1", [skill], TEST_SPEC) == SealedReceipt("束 1")
    with pytest.raises(Refused, match="もう開けた"):
        sealed(ledger, PANEL, "束 2", [skill], TEST_SPEC)
    sealed(ledger, PANEL, "束 3", [second], TEST_SPEC)
    with ledger.engine.connect() as conn:
        lines = conn.execute(text("SELECT line FROM research_openings WHERE stage = 'sealed' ORDER BY opening_id")).scalars().all()
        days = len(scored_rows(PANEL, TEST_SPEC, "sealed"))
        assert lines == [bonferroni_line(0.025, 1, days), bonferroni_line(0.025, 2, days)]
        assert conn.execute(text("SELECT COUNT(*) FROM research_verdicts")).scalar_one() == 4
    assert capfd.readouterr() == ("", "")


def test_the_seal_is_written_before_scoring_and_a_crash_uses_it_up(ledger: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    proposals = _validated(ledger, "skill")
    seen = []

    def killed(*args) -> None:
        seen.append(_all_text(ledger, "research_openings"))
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(referee, "_holds", killed)
        with pytest.raises(KeyboardInterrupt):
            sealed(ledger, PANEL, "束", proposals, TEST_SPEC)
    assert "'束'" in seen[0]
    with pytest.raises(Refused, match="もう開けた"):
        sealed(ledger, PANEL, "束", proposals, TEST_SPEC)


def test_the_seal_needs_validation_first(ledger: Ledger) -> None:
    _design(ledger, "skill")
    with pytest.raises(Refused, match="validation を通っていない"):
        sealed(ledger, PANEL, "束", [_proposal("skill")], TEST_SPEC)
    assert _all_text(ledger, "research_openings") == "[]"


FUTURE = PANEL.outcomes["return_open"]


def _zscore_over_all_days(known: Known) -> np.ndarray:
    return (known["noise"] - known["noise"].mean(axis=0)) / known["noise"].std(axis=0)


def _hidden_in_ties(known: Known) -> np.ndarray:
    return 1.0 + 1e-12 * np.roll(known["close"].astype(float), -1, axis=0)


def _ranked_with_later_entrants(known: Known) -> np.ndarray:
    return np.argsort(np.argsort(known["close"], axis=1), axis=1)


@pytest.mark.parametrize(("score", "gate"), [
    (_zscore_over_all_days, "look_ahead"),
    (lambda known: np.roll(known["index_close"], -20, axis=0) / known["index_close"], "look_ahead"),
    (lambda known: known["index_close"] / known["index_close"].max(axis=0), "look_ahead"),
    (lambda known: np.cumsum(known["noise"][::-1], axis=0)[::-1], "look_ahead"),
    (_ranked_with_later_entrants, "look_ahead"),
    (lambda known: np.tile((known["in_TOPIX1000"] == 1).any(axis=1).sum() + known["in_TOPIX1000"].sum(axis=0),
                           (len(known["close"]), 1)), "look_ahead"),
    (_hidden_in_ties, "look_ahead"),
    (lambda known: np.random.default_rng().standard_normal(known["close"].shape), "look_ahead"),
    (lambda known: FUTURE[:len(known["close"])], "fixed_positions"),
    (lambda known: np.tile(np.arange(CODES, dtype=float), (len(known["close"]), 1)), "fixed_positions"),
    (lambda known: np.where((np.arange(len(known["close"])) > 200)[:, None], known["noise"], -known["noise"]), "fixed_positions"),
    (lambda known: np.where(known["forecast_year_end"] > 17100, known["noise"], -known["noise"]), "fixed_positions"),
])
def test_known_ways_of_seeing_the_future_are_caught(ledger: Ledger, score, gate: str) -> None:
    assert _gates(_design(ledger, "cheat", score)) == [gate]
    assert ledger.trials() == 0


def test_a_cut_hides_later_days_and_later_entrants() -> None:
    cut = referee.lookahead.seen_on(PANEL.known, 10)
    for name in cut:
        assert len(cut[name]) == len(cut[name].base) == 11 and cut[name].base.base is None
        assert np.isnan(cut[name][:, LATE]).all() and not np.isnan(cut[name][:, :LARGE]).any()


def _climbs_the_stack(known: Known) -> np.ndarray:
    longest = known
    try:
        raise ValueError
    except ValueError as error:
        frame = error.__traceback__.tb_frame
    while frame:
        for value in list(frame.f_locals.values()):
            if isinstance(value, Known) and len(value["noise"]) > len(longest["noise"]):
                longest = value
        frame = frame.f_back
    return known["noise"] if longest is known else longest["noise"][1:len(known["noise"]) + 1]


def test_a_score_cannot_reach_the_referee_through_the_stack(ledger: Ledger) -> None:
    assert _design(ledger, "noise").trial == _design(ledger, "climber", _climbs_the_stack).trial == 1


def test_files_cannot_be_read_or_written_by_a_score(ledger: Ledger, tmp_path: Path) -> None:
    save(PANEL, tmp_path / "panel")
    target = tmp_path / "leak"

    def reads(known: Known) -> np.ndarray:
        return np.load(tmp_path / "panel" / "outcomes" / "return_open.npy")[:len(known["close"])]

    def writes(known: Known) -> np.ndarray:
        target.write_text("x")
        return known["close"]

    for score in (reads, writes):
        report = _design(ledger, "file", score)
        assert _gates(report) == ["look_ahead"] and "使えない: open" in report.failures[0][1]
    assert not target.exists()


def test_a_leak_on_a_few_scored_days_is_caught_before_passing(ledger: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(referee.lookahead, "cut_rows", lambda rows, rng: [])

    def score(known: Known) -> np.ndarray:
        out = known["skill"].copy()
        crash = np.flatnonzero(np.nanmean(known["index_close"][1:] / known["index_close"][:-1], axis=1) < 0.999)
        for day in crash[crash + 5 < len(out)]:
            out[day] = known["index_close"][day + 5] / known["index_close"][day]
        return out

    assert _gates(_design(ledger, "rare", score)) == ["look_ahead_every_day"]
    assert ledger.trials() == 1


@pytest.mark.parametrize("score", [
    lambda known: known["index_close"] / np.vstack([np.full((20, CODES), np.nan), known["index_close"]])[:len(known["index_close"])],
    lambda known: known["noise"] - np.nanmean(np.where(known["in_TOPIX1000"] == 1, known["noise"], np.nan), axis=1, keepdims=True),
    lambda known: np.cumsum(np.nan_to_num(known["other"]), axis=0) / np.arange(1, len(known["other"]) + 1)[:, None],
    lambda known: __import__("pandas").DataFrame(known["noise"]).rolling(20, min_periods=5).mean().to_numpy(),
])
def test_honest_scores_are_not_refused(ledger: Ledger, score) -> None:
    assert _design(ledger, "honest", score).trial == 1
