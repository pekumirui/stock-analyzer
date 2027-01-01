from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.fin_model.document import parse_document, to_json
from app.fin_model.evaluate import evaluate
from app.fin_model.issues import ERROR, Issue
from app.fin_model.plan import build_plan
from app.fin_model.segments import bind_segments, coverage


@dataclass(frozen=True)
class Model:
    doc: dict[str, Any]
    plan: dict[str, Any]


@dataclass(frozen=True)
class ModelCheck:
    issues: tuple[Issue, ...]
    model: Model | None
    computed: dict[str, Any] | None
    next_cases: dict[str | None, dict[str, float | None]] = field(default_factory=dict)

    @property
    def saveable(self) -> bool:
        return self.model is not None and not _has_error(self.issues) and not any(i.save_only for i in self.issues)


@dataclass(frozen=True)
class Evaluation:
    computed: dict[str, Any]
    issues: tuple[Issue, ...]


def _has_error(issues: tuple[Issue, ...] | list[Issue]) -> bool:
    return any(issue.level == ERROR for issue in issues)


def check_model(
    raw: object, *, market: Mapping[str, Any] | None = None, actuals: Mapping[str, Any] | None = None,
    trial: bool = False,
) -> ModelCheck:
    def seen(found: list[Issue]) -> list[Issue]:
        return [issue.for_trial() for issue in found] if trial else found

    document, issues = parse_document(raw, trial=trial)
    issues = seen(issues)
    if document is None or _has_error(issues):
        return ModelCheck(tuple(issues), None, None)
    bound, problems = bind_segments(document, actuals)
    issues += seen(problems)
    if _has_error(issues):
        return ModelCheck(tuple(issues), None, None)
    plan, found = build_plan(bound)
    issues += seen(found)
    if _has_error(issues):
        return ModelCheck(tuple(issues), None, None)
    plan["warnings"] += coverage(document, actuals)
    model = Model(to_json(document), plan)
    base = evaluate_model(model, market=market, actuals=actuals)
    issues += base.issues
    known = {(i.code, i.row_id, i.period_id) for i in base.issues}
    target = next(q["id"] for q in plan["quarters"] if not q["isActual"])

    def snapshot(evaluation: Evaluation):
        return {key: evaluation.computed["quarters"][key][target] for key in plan["anchors"]}

    cases = {None: snapshot(base)}
    for scenario in model.doc["scenarios"]:
        sid = scenario["id"]
        result = evaluate_model(model, market=market, actuals=actuals, scenario_id=sid)
        cases[sid] = snapshot(result)
        issues.extend(i.in_scenario(sid) for i in result.issues if (i.code, i.row_id, i.period_id) not in known)
    return ModelCheck(tuple(issues), model, base.computed, cases)


def evaluate_model(
    model: Model, *, market: Mapping[str, Any] | None = None, actuals: Mapping[str, Any] | None = None,
    scenario_id: str | None = None, overrides: Mapping[str, Any] | None = None,
) -> Evaluation:
    if scenario_id is not None:
        scenario = next((s for s in model.doc["scenarios"] if s["id"] == scenario_id), None)
        if scenario is None:
            raise KeyError(scenario_id)
        merged = scenario["overrides"].copy()
        for row, cells in (overrides or {}).items():
            merged[row] = {**merged.get(row, {}), **cells} if isinstance(cells, Mapping) else cells
        overrides = merged
    computed, issues = evaluate(model.doc, model.plan, overrides, market, actuals)
    return Evaluation(computed, tuple(issues))
