from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.research.increment import yardstick
from app.research.ledger import Ledger, Refused
from app.research.panel import Known, Outcomes, Panel
from app.research.referee import Case, Proposal, basis_of, design, referee_digest, scored_rows, validation
from app.research.scoring import forward_returns
from app.research.spec import SPEC, Stage
from tests.research.world import tradable

ROWS, CODES = 760, 60
SESSIONS = tuple(d for n in range(1100) if (d := date(2017, 1, 2) + timedelta(days=n)).weekday() < 5)[:ROWS]
STAGES = (Stage("design", SESSIONS[5], SESSIONS[450], "full"), Stage("validation", SESSIONS[451], SESSIONS[700], "verdict"))
TEST_SPEC = replace(SPEC, stages=STAGES, gates=replace(SPEC.gates, neutralizers=("size",)))
EASY, HARD, HARDER = 3e10, 2e6, 2e5


def _panel(turnover: float) -> Panel:
    rng = np.random.default_rng(5)
    moves, ones = rng.normal(0, 0.02, (ROWS, CODES)), np.ones((ROWS, CODES))
    known = {"turnover": turnover * ones, "market_cap": ones * rng.uniform(1e10, 1e12, CODES), "sector33": ones,
             **{f"in_{u.name}": ones for u in SPEC.universes}}
    outcomes = {"return_open": moves, "buyable": ones, "sellable": ones, "delisted": 0 * ones}
    panel = tradable(Panel(SESSIONS, tuple(f"{i:04}0" for i in range(CODES)), Known({k: v.astype(np.float32) for k, v in known.items()}),
                           Outcomes({k: v.astype(np.float32) for k, v in outcomes.items()}), {}))
    ahead = forward_returns(panel, TEST_SPEC, range(ROWS - 21))
    skill = rng.standard_normal((ROWS, CODES))
    skill[:ROWS - 21] += 0.35 * ahead / ahead.std()
    return replace(panel, known=Known({**panel.known, "skill": skill.astype(np.float32)}))


SKILL = Proposal("毎日入れ替わる案", "試験", "理由", "出典", 1, lambda known: known["skill"])


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    return Ledger(tmp_path / "ledger.db")


@pytest.mark.parametrize(("turnover", "gains"), [(EASY, (True, True)), (HARD, (True, False)), (HARDER, (False, False))])
def test_the_same_skill_passes_only_where_it_beats_twice_the_cost(ledger: Ledger, turnover: float, gains: tuple[bool, bool]) -> None:
    panel = _panel(turnover)
    report = design(ledger, panel, SKILL, TEST_SPEC)
    assert report.strengths["TOPIX500"].t > report.line
    assert tuple(report.increment[cost].added > 0 for cost in ("1", "2")) == gains
    assert report.passed == all(gains) and [gate for gate, _ in report.failures] == ([] if all(gains) else ["increment"])
    kept = ledger.report_of(report.trial)
    assert kept["increment"] == {cost: asdict(found) for cost, found in report.increment.items()}
    assert design(ledger, panel, SKILL, TEST_SPEC) == report


def test_b0_added_to_itself_and_a_score_without_values_add_nothing() -> None:
    panel = _panel(EASY)
    ruler = yardstick(panel, TEST_SPEC, scored_rows(panel, TEST_SPEC, "design")[-1] + 1)
    for idea in (ruler.score, np.full(ruler.score.shape, np.nan)):
        assert [found.added for found in ruler.adding(idea).values()] == [0, 0]


@pytest.mark.parametrize(("direction", "hold"), [(1, None), (1, 20), (-1, 20)])
def test_stocks_outside_the_primary_universe_do_not_move_the_increment(direction: int, hold: int | None) -> None:
    panel = _panel(EASY)
    outside = np.arange(CODES) >= 40
    idea = np.where(panel.known["skill"] > 2, 1, np.nan) if hold else panel.known["skill"]
    known = {**panel.known, "in_TOPIX500": np.where(outside, 0, panel.known["in_TOPIX500"]),
             "idea": idea, "loud outside": np.where(outside, 100 + panel.known["skill"], idea)}
    panel = replace(panel, known=Known({k: np.asarray(v, dtype=np.float32) for k, v in known.items()}))
    quiet, loud = (Case(Proposal(name, "試験", "理由", "出典", direction, lambda k, name=name: k[name], hold=hold), panel, TEST_SPEC,
                        np.random.default_rng(1)).increment for name in ("idea", "loud outside"))
    assert quiet == loud and any(found.added for found in quiet.values())


def test_days_after_design_do_not_move_the_increment(ledger: Ledger, tmp_path: Path) -> None:
    panel = _panel(EASY)
    later = {name: np.array(values) for name, values in panel.known.items()}
    for name in ("open", "close", "index_close", "equity"):
        later[name][452:] *= np.arange(1, CODES + 1)
    changed = replace(panel, known=Known(later))
    assert design(Ledger(tmp_path / "other.db"), changed, SKILL, TEST_SPEC).increment == design(ledger, panel, SKILL, TEST_SPEC).increment


def test_a_pass_kept_before_this_gate_existed_is_scored_again_under_its_number(ledger: Ledger) -> None:
    panel = _panel(EASY)
    report = design(ledger, panel, SKILL, TEST_SPEC)
    row = {k: getattr(SKILL, k) for k in ("name", "family", "reason", "source", "direction", "parent")}
    old = {k: v for k, v in asdict(report).items() if k != "increment"}
    ledger.finish(ledger.submit(basis_of(panel, TEST_SPEC), referee_digest(), row), report.trial, True, (), old)
    with pytest.raises(Refused, match="design を通っていない"):
        validation(ledger, panel, "束", [SKILL], TEST_SPEC)
    again = design(ledger, panel, SKILL, TEST_SPEC)
    assert again.passed and again.increment == report.increment and again.trial == ledger.trials() == 1
    assert validation(ledger, panel, "束", [SKILL], TEST_SPEC).passed
