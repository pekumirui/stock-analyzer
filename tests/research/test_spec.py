from __future__ import annotations

from dataclasses import fields, replace
from datetime import date, timedelta

from app.research.spec import SPEC, Gates

PUBLISHED = {
    1: "d7a3657d8b2b3c6b3c6605a6596fd548161bc4b49554046217d1d8a340059f9b",
    2: "b61d5fd30a0e5328e2e41a710402cb73a7d7bbe41b7c816e78b4111b85e086d2",
}
SESSIONS = [d for n in range(3700) if (d := date(2017, 1, 1) + timedelta(days=n)).weekday() < 5]


def test_changed_rules_need_a_new_version() -> None:
    assert SPEC.version == max(PUBLISHED), "評価仕様の版を上げたら PUBLISHED に指紋を足す"
    assert SPEC.fingerprint() == PUBLISHED[SPEC.version], "評価仕様の中身を変えたら version を上げ、前の版の指紋は残す"


def test_fingerprint_sees_a_change_inside_the_gates() -> None:
    assert replace(SPEC, gates=replace(SPEC.gates, min_t=2.0)).fingerprint() != SPEC.fingerprint()


def test_a_signal_belongs_to_a_stage_only_if_its_outcome_closes_inside() -> None:
    seen: set[date] = set()
    for stage in SPEC.stages:
        days = SPEC.signal_days(stage.name, SESSIONS)
        assert days
        entered_after = SPEC.entry_lag_sessions + SPEC.horizon_sessions
        assert days[0] >= stage.first
        assert SESSIONS[SESSIONS.index(days[-1]) + entered_after] <= stage.last
        assert SESSIONS[SESSIONS.index(days[-1]) + entered_after + 1] > stage.last
        assert not seen & set(days)
        seen |= set(days)


def test_an_unfinished_outcome_is_not_a_signal_day() -> None:
    until = [d for d in SESSIONS if d <= date(2026, 6, 30)]
    assert SPEC.signal_days("sealed", until)[-1] == until[-1 - SPEC.entry_lag_sessions - SPEC.horizon_sessions]


def test_only_design_scores_reach_the_proposer() -> None:
    assert {s.name: s.feedback for s in SPEC.stages} == {"design": "full", "validation": "verdict", "sealed": "none"}


def test_cost_tiers_cover_every_turnover_and_get_cheaper_with_it() -> None:
    floors = [t.min_daily_turnover for t in SPEC.cost_tiers]
    spreads = [t.half_spread_bps for t in SPEC.cost_tiers]
    assert floors == sorted(floors, reverse=True) and floors[-1] == 0
    assert spreads == sorted(spreads)


def test_tunable_gates_exist_and_the_error_rate_is_not_one_of_them() -> None:
    assert set(SPEC.tunable_gates) < {f.name for f in fields(Gates)}
    assert "false_positive_rate" not in SPEC.tunable_gates
