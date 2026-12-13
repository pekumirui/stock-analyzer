from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

PL_ANCHOR_ORDER = ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
REQUIRED_ANCHORS = ("net_sales", "operating_income", "net_income", "eps")
TOP_KEYS = {"schemaVersion", "meta", "horizon", "theses", "plAnchors", "actualOverrides", "rows", "scenarios"}
GUIDE = Path(__file__).resolve().parents[2] / "app" / "fin_model" / "guide.md"
DEFAULT_MARKET = {"price": 1000.0, "netShares": 1000000.0, "netCashM": 0.0}


def guide_example() -> dict[str, Any]:
    [block] = re.findall(r"```json\n(.*?)\n```", GUIDE.read_text(encoding="utf-8"), re.S)
    return json.loads(block)


def v2_doc(code: str = "9556") -> dict[str, Any]:
    doc = guide_example()
    doc["meta"]["code"] = code
    return doc




@dataclass(frozen=True)
class FakeIssue:
    level: str
    code: str
    message: str
    row_id: str | None = None
    scenario_id: str | None = None

    def to_dict(self) -> dict[str, str]:
        out = {"level": self.level, "code": self.code, "message": self.message}
        if self.row_id is not None:
            out["rowId"] = self.row_id
        if self.scenario_id is not None:
            out["scenarioId"] = self.scenario_id
        return out


@dataclass(frozen=True)
class FakeModel:
    doc: dict[str, Any]
    plan: dict[str, Any]


@dataclass(frozen=True)
class FakeCheck:
    issues: tuple[FakeIssue, ...]
    model: FakeModel | None
    computed: dict[str, Any] | None

    @property
    def saveable(self) -> bool:
        return self.model is not None and not any(i.level == "error" for i in self.issues)


@dataclass(frozen=True)
class FakeEvaluation:
    computed: dict[str, Any]
    issues: tuple[FakeIssue, ...]


def _qkey(qid: str) -> tuple[int, int]:
    return int(qid[:4]), int(qid[5])


def _plan(horizon: Mapping[str, str]) -> dict[str, Any]:
    year, q = _qkey(horizon["startQuarter"])
    end, through = _qkey(horizon["endQuarter"]), _qkey(horizon["actualThrough"])
    quarters = []
    while (year, q) <= end:
        quarters.append({"id": f"{year}-{q}Q", "fy": f"FY{year % 100:02d}", "q": q, "isActual": (year, q) <= through})
        year, q = (year + 1, 1) if q == 4 else (year, q + 1)
    annuals = []
    for fy in dict.fromkeys(item["fy"] for item in quarters):
        ids = [item["id"] for item in quarters if item["fy"] == fy]
        if len(ids) == 4:
            annuals.append({"id": fy, "quarterIds": ids,
                            "hasForecast": any(not item["isActual"] for item in quarters if item["fy"] == fy)})
    return {"quarters": quarters, "annuals": annuals}


def _computed(doc: dict[str, Any], plan: dict[str, Any], market: Mapping[str, Any] | None,
              actuals: Mapping[str, Any] | None, overrides: Mapping[str, Any]) -> dict[str, Any]:
    market = {**DEFAULT_MARKET, **{k: v for k, v in (market or {}).items() if v is not None}}
    real = (actuals or {}).get("quarters") or {}
    bump = sum(v for cells in overrides.values() for v in cells.values())
    quarters: dict[str, dict[str, float | None]] = {}
    for anchor in doc["plAnchors"]:
        cells = {}
        for item in plan["quarters"]:
            fixed = (doc.get("actualOverrides") or {}).get(item["id"], {}).get(anchor)
            cells[item["id"]] = (fixed["value"] if fixed else (real.get(item["id"]) or {}).get(anchor)) if item["isActual"] \
                else market["price"] / 100 + bump
        quarters[anchor] = cells
    annuals = {a["id"]: {anchor: (sum(cells[q] for q in a["quarterIds"])
                                  if all(cells[q] is not None for q in a["quarterIds"]) else None)
                         for anchor, cells in quarters.items()} for a in plan["annuals"]}
    guidance = (actuals or {}).get("guidance") or {}
    valuations = {}
    for fy, sums in annuals.items():
        eps = sums.get("eps")
        diff = None
        if guidance.get("fy") == fy:
            diff = {k: {"diff": sums[k] - guidance[k], "pct": (sums[k] - guidance[k]) / abs(guidance[k]) if guidance[k] else None}
                    for k in REQUIRED_ANCHORS if sums.get(k) is not None and guidance.get(k) is not None}
        valuations[fy] = {"per": market["price"] / eps if eps and eps > 0 else None, "evM": None, "evEbit": None,
                          "guidanceDiff": diff}
    return {"quarters": quarters, "annuals": annuals, "backfit": {}, "valuations": valuations}


def fake_check_model(raw: object, *, market: Mapping[str, Any] | None = None,
                     actuals: Mapping[str, Any] | None = None) -> FakeCheck:
    if not isinstance(raw, dict) or raw.get("schemaVersion") != "2.0":
        return FakeCheck((FakeIssue("error", "SCHEMA", "schemaVersion は 2.0"),), None, None)
    issues = [FakeIssue("error", "SCHEMA", f"知らないキー {key}") for key in sorted(set(raw) - TOP_KEYS)]
    issues += [FakeIssue("error", "SCHEMA", f"plAnchors に {a} が無い") for a in REQUIRED_ANCHORS
               if a not in (raw.get("plAnchors") or {})]
    theses = raw.get("theses") or []
    if not 2 <= len(theses) <= 4:
        issues.append(FakeIssue("error", "SCHEMA", "theses は 2〜4 個"))
    known = {row.get("id") for row in raw.get("rows") or []} | set(raw.get("plAnchors") or {})
    issues += [FakeIssue("error", "UNKNOWN_ROW", f"論点の行 {r} が無い", r) for t in theses for r in t.get("rowIds") or []
               if r not in known]
    if issues:
        return FakeCheck(tuple(issues), None, None)
    doc = copy.deepcopy(raw)
    doc["meta"].setdefault("consolidation", "consolidated")
    doc["meta"].setdefault("sources", [])
    doc.setdefault("actualOverrides", {})
    doc.setdefault("scenarios", [])
    model = FakeModel(doc, _plan(doc["horizon"]))
    return FakeCheck((), model, _computed(doc, model.plan, market, actuals, {}))


def fake_evaluate_model(model: FakeModel, *, market: Mapping[str, Any] | None = None,
                        actuals: Mapping[str, Any] | None = None, scenario_id: str | None = None,
                        overrides: Mapping[str, Any] | None = None) -> FakeEvaluation:
    merged: dict[str, dict[str, float]] = {}
    if scenario_id is not None:
        scenario = next(s for s in model.doc["scenarios"] if s["id"] == scenario_id)
        merged = copy.deepcopy(scenario["overrides"])
    for row_id, cells in (overrides or {}).items():
        merged[row_id] = {**merged.get(row_id, {}), **cells}
    return FakeEvaluation(_computed(model.doc, model.plan, market, actuals, merged), ())


@pytest.fixture(name="engine")
def real_v2_engine_or_fake_while_v1(monkeypatch):
    import app.api.model as api
    from app import fin_model

    if hasattr(fin_model, "PL_ANCHOR_ORDER"):
        return fin_model
    monkeypatch.setattr(fin_model, "check_model", fake_check_model)
    monkeypatch.setattr(fin_model, "evaluate_model", fake_evaluate_model)
    monkeypatch.setattr(fin_model, "PL_ANCHOR_ORDER", PL_ANCHOR_ORDER, raising=False)
    monkeypatch.setattr(api, "check_model", fake_check_model)
    return fin_model
