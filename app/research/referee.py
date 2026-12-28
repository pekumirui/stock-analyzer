from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from functools import cached_property, partial
from itertools import islice
from pathlib import Path
from statistics import NormalDist
from typing import Any, Literal

import numpy as np

from app.research import ledger as ledger_module
from app.research import events, lookahead, scoring
from app.research.ledger import MISSING, Basis, Ledger, PastTrial, Refused, Snapshot
from app.research.lookahead import Score, Unusable
from app.research.panel import Panel
from app.research.scoring import MIN_COVERAGE, Strength, day_ic, exposures, members, neutral_ranks, ranks, slates, strength
from app.research.spec import SPEC, EvaluationSpec

VALIDATION_SLOTS = 3
SAME_SCORES = 0.99
MIN_FREEDOM = 10
SETTLED_DAYS = 60
SHADES = 254


@dataclass(frozen=True)
class Proposal:
    name: str
    family: str
    reason: str
    source: str
    direction: Literal[1, -1]
    score: Score
    parent: str | None = None
    hold: Literal[20, 60] | None = None

    def __post_init__(self) -> None:
        if self.direction not in (1, -1):
            raise ValueError("direction は 1 か -1")
        if self.hold not in (None, *events.HOLDS):
            raise ValueError(f"hold は {' か '.join(map(str, events.HOLDS))}。順位の案には付けない")
        if blank := [k for k in ("name", "family", "reason", "source") if not getattr(self, k).strip()]:
            raise ValueError(f"空にできない: {blank}")


@dataclass(frozen=True)
class DesignReport:
    name: str
    trial: int | None
    passed: bool
    failures: tuple[tuple[str, str], ...]
    coverage: float | None = None
    nearest_trial: int | None = None
    similarity: float | None = None
    trials: int | None = None
    line: float | None = None
    strengths: Mapping[str, Strength] | None = None
    daily_ic: Mapping[str, Mapping[str, float]] | None = None
    hold: int | None = None


@dataclass(frozen=True)
class ValidationVerdict:
    name: str
    passed: bool


@dataclass(frozen=True)
class SealedReceipt:
    bundle: str


class Stopped(Exception):
    pass


def student_quantile(z: float, freedom: int) -> float:
    return (z + (z**3 + z) / (4 * freedom)
            + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * freedom**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * freedom**3)
            + (79 * z**9 + 776 * z**7 + 1482 * z**5 - 1920 * z**3 - 945 * z) / (92160 * freedom**4))


def bonferroni_line(rate: float, tests: int, days: int) -> float:
    if days - 1 < MIN_FREEDOM:
        raise Refused(f"採点する日が {days} 日しか無く、合格線を決められない")
    return student_quantile(-NormalDist().inv_cdf(rate / tests), days - 1)


def design_line(spec: EvaluationSpec, trials: int, days: int) -> float:
    return max(spec.gates.min_t, bonferroni_line(spec.gates.false_positive_rate, trials, days))


def basis_of(panel: Panel, spec: EvaluationSpec) -> Basis:
    return Basis(panel.digest, panel.codes, spec.name, spec.version, spec.fingerprint())


def referee_digest() -> str:
    h = hashlib.sha256()
    for module in (__file__, scoring.__file__, events.__file__, lookahead.__file__, ledger_module.__file__):
        h.update(Path(module).read_bytes())
    return h.hexdigest()


def scored_rows(panel: Panel, spec: EvaluationSpec, stage: str) -> list[int]:
    at = {d: i for i, d in enumerate(panel.sessions)}
    rows = [at[d] for d in spec.signal_days(stage, panel.sessions)][::spec.gates.ic_step_sessions]
    if not rows:
        raise Refused(f"{stage} の日が行列に無い")
    return rows


def ic_series(panel: Panel, spec: EvaluationSpec, universe: str, rows: Sequence[int], scores: np.ndarray) -> dict[int, float]:
    return {s.row: float(day_ic(s, scores[s.row][s.columns][:, None])[0]) for s in slates(panel, spec, universe, rows)}


def snapshot_of(panel: Panel, spec: EvaluationSpec, rows: Sequence[int], scores: np.ndarray) -> Snapshot:
    days, out = [], []
    for row in rows:
        inside = members(panel.known, spec.primary_universe, row)
        if inside is None or not len(inside):
            continue
        shades = np.full(len(panel.codes), MISSING, dtype=np.uint8)
        seen = inside[np.isfinite(scores[row, inside])]
        if len(seen) >= MIN_COVERAGE * len(inside):
            left = neutral_ranks(scores[row, seen][:, None], exposures(panel.known, row, seen, spec.gates.neutralizers))[:, 0]
            if np.isfinite(left).all():
                shades[seen] = np.round((left / len(seen) + 0.5) * (SHADES - 1))
        days.append(str(panel.sessions[row]))
        out.append(shades)
    return Snapshot(tuple(days), np.array(out, dtype=np.uint8).reshape(-1, len(panel.codes)))


def similarity(ours: Snapshot, codes: Sequence[str], past: PastTrial) -> float:
    if past.basis.codes != tuple(codes):
        column_of = {c: j for j, c in enumerate(past.basis.codes)}
        theirs = np.full((len(past.snapshot.ranks), len(codes)), MISSING, dtype=np.uint8)
        shared = [(j, column_of[c]) for j, c in enumerate(codes) if c in column_of]
        to, source = np.array(shared, dtype=int).reshape(-1, 2).T
        theirs[:, to] = past.snapshot.ranks[:, source]
    else:
        theirs = past.snapshot.ranks
    row_of = {d: i for i, d in enumerate(past.snapshot.days)}
    pairs = [(i, row_of[d]) for i, d in enumerate(ours.days) if d in row_of]
    if not pairs:
        return 0.0
    mine, other = (np.array(p) for p in zip(*pairs))
    a, b = ours.ranks[mine].astype(float), theirs[other].astype(float)
    both = (a != MISSING) & (b != MISSING)
    n = both.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        a, b = (np.where(both, x - (x * both).sum(axis=1, keepdims=True) / n[:, None], 0.0) for x in (a, b))
        daily = (a * b).sum(axis=1) / np.sqrt((a ** 2).sum(axis=1) * (b ** 2).sum(axis=1))
    return float(daily[np.isfinite(daily)].mean()) if np.isfinite(daily).any() else 0.0


def _together(scores: Sequence[np.ndarray], directions: Sequence[int], columns: np.ndarray) -> np.ndarray:
    total, seen_any = np.zeros(len(columns)), np.zeros(len(columns), dtype=bool)
    for values, direction in zip(scores, directions):
        seen = np.isfinite(values[columns])
        total[seen] += direction * ranks(values[columns][seen][:, None])[:, 0] / max(int(seen.sum()), 1)
        seen_any |= seen
    return np.where(seen_any, total, np.nan)


Series = dict[str, dict[int, float]]


@dataclass(frozen=True)
class RankingIdea:
    proposal: Proposal
    panel: Panel
    spec: EvaluationSpec
    rows: Sequence[int]
    measure = "IC"

    @property
    def score(self) -> Score:
        return self.proposal.score

    @property
    def days_read(self) -> Sequence[int]:
        return self.rows

    def coverage(self, scores: np.ndarray) -> float:
        shares = [np.isfinite(scores[row, inside]).mean() for row in self.rows
                  if (inside := members(self.panel.known, self.spec.primary_universe, row)) is not None and len(inside)]
        return float(np.mean(shares))

    def too_few(self, scores: np.ndarray) -> str | None:
        share = self.coverage(scores)
        return None if share >= MIN_COVERAGE else f"値のある割合 {share:.3f} < {MIN_COVERAGE}"

    def snapshot(self, scores: np.ndarray) -> Snapshot:
        return snapshot_of(self.panel, self.spec, self.rows, scores)

    def series(self, scores: np.ndarray) -> Series:
        signed = self.proposal.direction * scores
        return {u.name: ic_series(self.panel, self.spec, u.name, self.rows, signed) for u in self.spec.universes}

    def series_day_by_day(self, bundle: Sequence[Proposal]) -> Series:
        row_at = {row: i for i, row in enumerate(self.rows)}
        scores = [lookahead.scores_day_by_day(p.score, self.panel.known, self.rows) for p in bundle]
        directions = [p.direction for p in bundle]
        return {u.name: {s.row: float(day_ic(s, _together([x[row_at[s.row]] for x in scores], directions, s.columns)[:, None])[0])
                         for s in slates(self.panel, self.spec, u.name, self.rows)} for u in self.spec.universes}

    def days_for_line(self, found: int) -> int | None:
        return len(self.rows) if found >= MIN_COVERAGE * len(self.rows) else None


@dataclass(frozen=True)
class EventIdea:
    proposal: Proposal
    panel: Panel
    spec: EvaluationSpec
    rows: Sequence[int]
    measure = "超過リターン"

    @property
    def score(self) -> Score:
        return events.flagged(self.proposal.score)

    @property
    def days_read(self) -> Sequence[int]:
        return events.sessions_read(self.spec, self.rows, self.proposal.hold)

    def _held(self, flags: np.ndarray) -> np.ndarray:
        happened = events.filled(self.panel, self.spec, events.readable(self.panel.known, flags))
        return events.within(happened, self.proposal.hold)

    def _usable(self, flags: np.ndarray, universe: str) -> int:
        return events.usable_blocks(self.panel, self.spec, universe, self.rows, self._held(flags), self.proposal.hold)

    def coverage(self, flags: np.ndarray) -> float:
        return self._usable(flags, self.spec.primary_universe) / len(self.rows)

    def too_few(self, flags: np.ndarray) -> str | None:
        few = {u.name: n for u in self.spec.universes if (n := self._usable(flags, u.name)) < events.MIN_BLOCKS}
        return f"採点できる区切りの数 {few} が {events.MIN_BLOCKS} に届かない（{events.USABLE}）" if few else None

    def snapshot(self, flags: np.ndarray) -> Snapshot:
        held = events.within(events.readable(self.panel.known, flags), self.proposal.hold)
        return events.held_snapshot(self.panel, self.spec, self.rows, held)

    def series(self, flags: np.ndarray) -> Series:
        held, sign, hold = self._held(flags), self.proposal.direction, self.proposal.hold
        return {u.name: {row: sign * x for row, x in
                         events.abnormal_series(self.panel, self.spec, u.name, self.rows, held, hold).items()}
                for u in self.spec.universes}

    def series_day_by_day(self, bundle: Sequence[Proposal]) -> Series:
        flags = np.zeros((self.days_read[-1] + 1, len(self.panel.codes)))
        flags[self.days_read] = lookahead.scores_day_by_day(self.score, self.panel.known, self.days_read)
        return self.series(flags)

    def days_for_line(self, found: int) -> int | None:
        return found if found >= events.MIN_BLOCKS else None


def idea_of(proposal: Proposal, panel: Panel, spec: EvaluationSpec, stage: str) -> RankingIdea | EventIdea:
    return (EventIdea if proposal.hold else RankingIdea)(proposal, panel, spec, scored_rows(panel, spec, stage))


class Case:
    def __init__(self, proposal: Proposal, panel: Panel, spec: EvaluationSpec, rng: np.random.Generator) -> None:
        self.proposal, self.panel, self.spec, self.rng = proposal, panel, spec, rng
        self.idea = idea_of(proposal, panel, spec, "design")
        self.past: list[PastTrial] = []
        self.compared_with = 0
        self.similar: dict[int, float] = {}
        self.trials = 0

    @cached_property
    def scores(self) -> np.ndarray:
        return lookahead.scores_without_future(self.idea.score, self.panel.known, self.idea.days_read, self.rng)

    @cached_property
    def coverage(self) -> float:
        return self.idea.coverage(self.scores)

    @cached_property
    def snapshot(self) -> Snapshot:
        return self.idea.snapshot(self.scores)

    def compare(self, past: list[PastTrial]) -> None:
        self.compared_with = len(past)
        self.past = [p for p in past if p.basis.spec_name == self.spec.name]
        for p in self.past:
            if p.trial_id not in self.similar:
                self.similar[p.trial_id] = similarity(self.snapshot, self.panel.codes, p)

    @property
    def nearest(self) -> tuple[PastTrial, float] | None:
        return max(((p, self.similar[p.trial_id]) for p in self.past), key=lambda found: abs(found[1]), default=None)

    @property
    def same_trial(self) -> PastTrial | None:
        basis = basis_of(self.panel, self.spec)
        for p in self.past:
            identical = p.snapshot.days == self.snapshot.days and np.array_equal(p.snapshot.ranks, self.snapshot.ranks)
            if p.direction == self.proposal.direction and (
                    identical if p.basis == basis else self.similar[p.trial_id] >= SAME_SCORES):
                return p
        return None

    @cached_property
    def daily_ic(self) -> Series:
        return self.idea.series(self.scores)

    @cached_property
    def strengths(self) -> dict[str, Strength]:
        return {name: strength(np.array(list(ic.values())), self.spec.gates.newey_west_lags) for name, ic in self.daily_ic.items()}

    @property
    def line(self) -> float | None:
        days = self.strengths[self.spec.primary_universe].days
        return design_line(self.spec, self.trials, days) if days > MIN_FREEDOM else None


@dataclass(frozen=True)
class Gate:
    name: str
    when: Literal["before_counting", "against_past", "scored", "about_to_pass"]
    why_not: Callable[[Case], str | None]


def _reason(check: Callable[[], object]) -> str | None:
    try:
        check()
    except Unusable as error:
        return str(error)
    return None


def _sees_future(case: Case) -> str | None:
    return _reason(lambda: case.scores)


def _fixed_positions(case: Case) -> str | None:
    return _reason(lambda: lookahead.refuse_fixed_positions(
        case.idea.score, case.panel.known, case.scores, case.idea.days_read, case.rng))


def _too_few_values(case: Case) -> str | None:
    return case.idea.too_few(case.scores)


def _already_tried(case: Case) -> str | None:
    if case.same_trial or case.nearest is None:
        return None
    past, similar = case.nearest
    limit = case.spec.gates.max_similarity
    return f"試行 {past.trial_id} との順位相関 {similar:.3f} の絶対値が {limit} 以上" if abs(similar) >= limit else None


def _weak(case: Case) -> str | None:
    t, days = case.strengths[case.spec.primary_universe].t, case.strengths[case.spec.primary_universe].days
    if case.line is None:
        return f"{case.idea.measure} の出た日が {days} 日しか無く、合格線を決められない"
    return None if t >= case.line else f"{case.idea.measure} の t {t:.2f} < {case.line:.2f}（試行 {case.trials} 回）"


def _flips(case: Case) -> str | None:
    wrong = sorted(name for name, s in case.strengths.items() if not s.mean > 0)
    return f"{case.idea.measure} の平均が正でない銘柄群: {wrong}" if wrong else None


def _sees_future_on_some_day(case: Case) -> str | None:
    return _reason(lambda: lookahead.refuse_future_on_any_day(
        case.idea.score, case.panel.known, case.scores, case.idea.days_read))


GATES = (
    Gate("look_ahead", "before_counting", _sees_future),
    Gate("coverage", "before_counting", _too_few_values),
    Gate("fixed_positions", "before_counting", _fixed_positions),
    Gate("similarity", "against_past", _already_tried),
    Gate("ic", "scored", _weak),
    Gate("same_sign", "scored", _flips),
    Gate("look_ahead_every_day", "about_to_pass", _sees_future_on_some_day),
)


def _failures(case: Case, when: str) -> Iterator[tuple[str, str]]:
    for gate in GATES:
        if gate.when == when and (why := gate.why_not(case)):
            yield gate.name, why


def _first_failure(case: Case, when: str) -> tuple[tuple[str, str], ...]:
    return tuple(islice(_failures(case, when), 1))


def _from_json(found: Mapping[str, Any]) -> DesignReport:
    strengths = found["strengths"]
    return DesignReport(**{**found, "failures": tuple(tuple(f) for f in found["failures"]),
                           "strengths": strengths and {k: Strength(**v) for k, v in strengths.items()}})


def _report_of(ledger: Ledger, trial: int, basis: Basis, hold: int | None) -> dict[str, Any] | None:
    found = ledger.report_of(trial, basis)
    return found if found and found.get("hold") == hold else None


def _judge(ledger: Ledger, case: Case, attempt: int, basis: Basis) -> DesignReport:
    name = case.proposal.name
    if failures := _first_failure(case, "before_counting"):
        return DesignReport(name, None, False, failures)
    trial = None
    while trial is None:
        case.compare(ledger.past_trials())
        past, similar = case.nearest or (None, None)
        nearest = {"coverage": case.coverage, "nearest_trial": past and past.trial_id, "similarity": similar}
        if failures := _first_failure(case, "against_past"):
            return DesignReport(name, None, False, failures, **nearest)
        if same := case.same_trial:
            if found := _report_of(ledger, same.trial_id, basis, case.proposal.hold):
                return replace(_from_json(found), name=name)
            trial = same.trial_id
        else:
            trial = ledger.count_trial(attempt, case.snapshot, compared_with=case.compared_with)
    case.trials = ledger.trials()
    failures = tuple(_failures(case, "scored")) or _first_failure(case, "about_to_pass")
    return DesignReport(name, trial, not failures, failures, **nearest, trials=case.trials, line=case.line,
                        strengths=case.strengths,
                        daily_ic={u: {str(case.panel.sessions[row]): ic for row, ic in days.items()}
                                  for u, days in case.daily_ic.items()})


def design(ledger: Ledger, panel: Panel, proposal: Proposal, spec: EvaluationSpec = SPEC) -> DesignReport:
    basis = basis_of(panel, spec)
    attempt = ledger.submit(basis, referee_digest(), {
        k: getattr(proposal, k) for k in ("name", "family", "reason", "source", "direction", "parent")})
    report = replace(_judge(ledger, Case(proposal, panel, spec, ledger.random(attempt)), attempt, basis), hold=proposal.hold)
    ledger.finish(attempt, report.trial, report.passed, report.failures, asdict(report))
    return report


def _passed_trial(ledger: Ledger, panel: Panel, proposal: Proposal, spec: EvaluationSpec) -> int:
    case = Case(proposal, panel, spec, ledger.random(0))
    try:
        case.compare(ledger.past_trials())
    except Unusable as error:
        raise Refused(f"{proposal.name}: {error}") from None
    same = case.same_trial
    found = same and _report_of(ledger, same.trial_id, basis_of(panel, spec), proposal.hold)
    if not found or not found["passed"]:
        raise Refused(f"{proposal.name}: この行列と評価仕様で design を通っていない")
    t, days = (found["strengths"][spec.primary_universe][k] for k in ("t", "days"))
    line = design_line(spec, ledger.trials(), days)
    if t < line:
        raise Refused(f"{proposal.name}: 試行が増えて、design の t {t:.2f} が今の線 {line:.2f} に届かない")
    return same.trial_id


Line = Callable[[int], float]


def _holds(panel: Panel, spec: EvaluationSpec, stage: str, proposals: Sequence[Proposal], line: Line) -> bool:
    idea = idea_of(proposals[0], panel, spec, stage)
    found = {name: strength(np.array(list(x.values())), spec.gates.newey_west_lags)
             for name, x in idea.series_day_by_day(proposals).items()}
    days = {name: idea.days_for_line(s.days) for name, s in found.items()}
    if None in days.values():
        return False
    primary = spec.primary_universe
    return found[primary].t >= line(days[primary]) and all(s.mean > 0 for s in found.values())


def _open_and_decide(ledger: Ledger, panel: Panel, spec: EvaluationSpec, stage: str, opening_id: int,
                     proposals: Sequence[Proposal], line: Line) -> bool:
    passed = None
    try:
        passed = bool(_holds(panel, spec, stage, proposals, line))
    except Exception:
        pass
    if passed is None:
        raise Stopped(f"{stage} の採点が途中で止まった。開けたものとして数える")
    ledger.decide(opening_id, passed)
    return passed


def _refuse_unsettled(panel: Panel, spec: EvaluationSpec, stage: str) -> None:
    needed = spec.stage(stage).last + timedelta(days=SETTLED_DAYS)
    if panel.sessions[-1] < needed:
        raise Refused(f"{stage} の終わりの決算が出そろっていない: 行列は {panel.sessions[-1]} まで。{needed} まで要る")


def validation(ledger: Ledger, panel: Panel, proposal: Proposal, spec: EvaluationSpec = SPEC) -> ValidationVerdict:
    stage, period = "validation", spec.stage("validation")
    _refuse_unsettled(panel, spec, stage)
    trial = _passed_trial(ledger, panel, proposal, spec)
    line = partial(bonferroni_line, spec.gates.false_positive_rate, VALIDATION_SLOTS)
    lowest = line(len(scored_rows(panel, spec, stage)))

    def slot(nth: int) -> float:
        if nth > VALIDATION_SLOTS:
            raise Refused(f"{spec.name} の validation に出せるのは {VALIDATION_SLOTS} 本まで")
        return lowest

    opened = ledger.opening(stage, trial)
    if opened and opened.passed is not None:
        return ValidationVerdict(proposal.name, opened.passed)
    opening_id = opened.opening_id if opened else ledger.open(
        basis_of(panel, spec), stage, proposal.name, (period.first, period.last), [trial], slot, within_spec=True)
    return ValidationVerdict(proposal.name, _open_and_decide(ledger, panel, spec, stage, opening_id, [proposal], line))


def sealed(ledger: Ledger, panel: Panel, bundle: str, proposals: Sequence[Proposal], spec: EvaluationSpec = SPEC) -> SealedReceipt:
    stage, period = "sealed", spec.stage("sealed")
    _refuse_unsettled(panel, spec, stage)
    if len(proposals) > 1 and any(p.hold for p in proposals):
        raise Refused("出来事型の案は、ほかの案と束ねられない。1 つだけで開ける")
    trials = [_passed_trial(ledger, panel, p, spec) for p in proposals]
    if not trials or len(set(trials)) < len(trials):
        raise Refused("束には、違う案を 1 つ以上入れる")
    for proposal, trial in zip(proposals, trials):
        opened = ledger.opening("validation", trial)
        if not opened or not opened.passed:
            raise Refused(f"{proposal.name}: validation を通っていない")
    days = len(scored_rows(panel, spec, stage))
    lines: list[Line] = []

    def lowest(nth: int) -> float:
        lines.append(partial(bonferroni_line, spec.gates.false_positive_rate, nth))
        return lines[-1](days)

    opening_id = ledger.open(basis_of(panel, spec), stage, bundle, (period.first, period.last), trials, lowest, within_spec=False)
    _open_and_decide(ledger, panel, spec, stage, opening_id, proposals, lines[-1])
    return SealedReceipt(bundle)
