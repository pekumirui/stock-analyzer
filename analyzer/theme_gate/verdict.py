from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

ANSWERS = ("yes", "no", "unclear")
CHECKS = ("core_demand", "materiality", "edge")
TRANSIENT = ("timing_shift", "one_off_order", "asset_sale_or_special_gain", "fx_only", "price_hike_fading", "small_segment")
NO_THEME = "none"
THEME_KINDS = ("ai_semiconductor", "data_center", "power_infrastructure", "defense_space", "automation_robotics",
               "battery_ev", "software_security", "medical", "infrastructure_renewal", "resource_material", "consumer",
               "other", NO_THEME)
MIN_QUOTE_CHARS = 15
SECOND_LAP_RUN_UP = 2.0
HIGH_PER_POSITION = 0.9

GradeName = Literal["A", "B", "C"]
Sources = Mapping[str, Sequence[str]]


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_FINDING = _object({
    "answer": {"type": "string", "enum": list(ANSWERS)},
    "reason": {"type": "string"},
    "quotes": {"type": "array", "items": _object({"doc_id": {"type": "string"}, "quote": {"type": "string"}})},
})
SCHEMA = _object({
    "theme": _object({"name": {"type": ["string", "null"]}, "kind": {"type": "string", "enum": list(THEME_KINDS)}}),
    **{name: _FINDING for name in CHECKS},
    "transient": _object({name: _FINDING for name in TRANSIENT}),
})


def plain(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def verified(quote: Mapping[str, str], sources: Sources) -> bool:
    wanted = plain(quote["quote"])
    return len(wanted) >= MIN_QUOTE_CHARS and any(wanted in plain(text) for text in sources.get(quote["doc_id"], ()))


def count_verified(answer: Mapping[str, Any], sources: Sources) -> dict[str, int]:
    findings = {**{name: answer[name] for name in CHECKS}, **answer["transient"]}
    return {name: sum(verified(q, sources) for q in finding["quotes"]) for name, finding in findings.items()}


@dataclass(frozen=True)
class Case:
    theme_kind: str
    checks: Mapping[str, str]
    transient: Mapping[str, str]
    quotes: Mapping[str, int]
    run_up_1y: float | None
    per_position: float | None


@dataclass(frozen=True)
class Rule:
    name: str
    holds: Callable[[Case], bool]


@dataclass(frozen=True)
class Grade:
    grade: GradeName
    reasons: tuple[str, ...]


REJECT = (
    *(Rule(f"一時的な要因: {t}", lambda c, t=t: c.transient[t] == "yes") for t in TRANSIENT),
    *(Rule(f"満たさない: {name}", lambda c, name=name: c.checks[name] == "no") for name in ("core_demand", "materiality")),
    Rule("2 周目: 1 年の安値から 2 倍以上", lambda c: c.run_up_1y is not None and c.run_up_1y >= SECOND_LAP_RUN_UP),
)
REQUIRED_FOR_A = (
    *(Rule(f"yes でない: {name}", lambda c, name=name: c.checks[name] == "yes") for name in CHECKS),
    *(Rule(f"原文と一致する引用が無い: {name}", lambda c, name=name: c.quotes.get(name, 0) >= 1) for name in CHECKS),
    Rule("テーマが無い", lambda c: c.theme_kind != NO_THEME),
    Rule("PER の位置が分からない", lambda c: c.per_position is not None),
    Rule("PER が過去 3 年の上位 1 割", lambda c: c.per_position is None or c.per_position < HIGH_PER_POSITION),
)


def grade(case: Case) -> Grade:
    if rejected := tuple(rule.name for rule in REJECT if rule.holds(case)):
        return Grade("C", rejected)
    missing = tuple(rule.name for rule in REQUIRED_FOR_A if not rule.holds(case))
    return Grade("B", missing) if missing else Grade("A", ())


def case_of(answer: Mapping[str, Any], sources: Sources, event: Mapping[str, Any]) -> Case:
    return Case(
        theme_kind=answer["theme"]["kind"],
        checks={name: answer[name]["answer"] for name in CHECKS},
        transient={name: answer["transient"][name]["answer"] for name in TRANSIENT},
        quotes=count_verified(answer, sources),
        run_up_1y=event["run_up_1y"], per_position=event["per_position"])
