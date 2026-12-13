from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.fin_model.document import Facts, clean_overrides, parse_document, to_json
from app.fin_model.evaluate import evaluate
from app.fin_model.issues import ERROR, Issue
from app.fin_model.plan import build_plan


@dataclass(frozen=True)
class Model:
    doc: dict[str, Any]
    plan: dict[str, Any]


@dataclass(frozen=True)
class ModelCheck:
    issues: tuple[Issue, ...]
    model: Model | None
    computed: dict[str, Any] | None

    @property
    def saveable(self) -> bool:
        return self.model is not None and not _has_error(self.issues)


@dataclass(frozen=True)
class Evaluation:
    values: dict[str, Any]
    issues: tuple[Issue, ...]


def _has_error(issues: tuple[Issue, ...] | list[Issue]) -> bool:
    return any(issue.level == ERROR for issue in issues)


def check_model(raw: object, facts: Facts) -> ModelCheck:
    document, issues = parse_document(raw)
    if document is None:
        return ModelCheck(tuple(issues), None, None)
    plan, found = build_plan(document, facts)
    issues += found
    if _has_error(issues):
        return ModelCheck(tuple(issues), None, None)
    model = Model(to_json(document), plan)
    base = evaluate_model(model)
    issues += base.issues
    known = {(issue.code, issue.row_id, issue.period_id) for issue in base.issues}
    for scenario in model.doc["scenarios"]:
        scenario_issues = evaluate_model(model, scenario_id=scenario["id"]).issues
        issues += [issue for issue in scenario_issues if (issue.code, issue.row_id, issue.period_id) not in known]
    return ModelCheck(tuple(issues), model, base.values)


def evaluate_model(model: Model, *, scenario_id: str | None = None, overrides: Mapping[str, Any] | None = None) -> Evaluation:
    doc = model.doc
    scalar_by_row = {row["id"]: bool(row.get("isScalar")) for row in doc["rows"]}
    period_ids = {period["id"] for period in doc["periods"]}
    merged: dict[str, Any] = {}
    if scenario_id is not None:
        scenario = next((s for s in doc["scenarios"] if s["id"] == scenario_id), None)
        if scenario is None:
            raise KeyError(scenario_id)
        merged, _ = clean_overrides(scenario["overrides"], scalar_by_row, period_ids, f"scenario {scenario_id}")
    extra, issues = clean_overrides(overrides or {}, scalar_by_row, period_ids, "overrides")
    for row_id, value in extra.items():
        merged[row_id] = {**merged.get(row_id, {}), **value} if isinstance(value, dict) else value
    values, found = evaluate(doc, model.plan, merged)
    return Evaluation(values, tuple(issue.in_scenario(scenario_id) for issue in issues + found))
