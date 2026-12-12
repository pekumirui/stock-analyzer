from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GUIDE = Path(__file__).resolve().parents[1] / "app" / "fin_model" / "guide.md"
LIST_PATH = "/api/models"
PATCH_KEYS = ("rows", "delete_rows", "set", "revision")


def model_path(code5: str) -> str:
    return f"/api/stock/{code5}/model"


def guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def _flag(args: dict[str, Any], name: str) -> dict[str, bool]:
    if name not in args:
        return {}
    if not isinstance(args[name], bool):
        raise ValueError(f"{name} must be a boolean")
    return {name: args[name]}


def put_body(args: dict[str, Any]) -> dict[str, Any]:
    doc = args.get("doc")
    if not isinstance(doc, dict):
        raise ValueError("doc must be the model document object (see model_guide)")
    return {"doc": doc, **_flag(args, "dry_run")}


def patch_body(args: dict[str, Any]) -> dict[str, Any]:
    body = {key: args[key] for key in PATCH_KEYS if key in args}
    if not body:
        raise ValueError("give at least one of rows, delete_rows, set")
    return {**body, **_flag(args, "dry_run")}


def revision_param(args: dict[str, Any]) -> dict[str, int]:
    raw = args.get("revision")
    if raw is None:
        return {}
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError("revision must be a positive integer")
    return {"revision": raw}


def _wanted_rows(doc: dict[str, Any], args: dict[str, Any]) -> list[dict[str, Any]]:
    section = args.get("section")
    rows = args.get("rows")
    if section is not None and rows is not None:
        raise ValueError("give section or rows, not both")
    if section is not None:
        if section not in {s["id"] for s in doc["sections"]}:
            raise ValueError(f"section {section} is not in the model; sections: {[s['id'] for s in doc['sections']]}")
        return [row for row in doc["rows"] if row["sectionId"] == section]
    if rows is not None:
        if not isinstance(rows, list) or not all(isinstance(r, str) for r in rows):
            raise ValueError("rows must be an array of row ids")
        missing = sorted(set(rows) - {row["id"] for row in doc["rows"]})
        if missing:
            raise ValueError(f"rows not in the model: {missing}")
        return [row for row in doc["rows"] if row["id"] in set(rows)]
    return doc["rows"]


def list_text(payload: dict[str, Any]) -> str:
    models = payload["models"]
    if not models:
        return "財務モデルはまだ無い"
    lines = ["code\tname\tas_of_date\trevision\tsaved_at"]
    lines += [f"{m['code']}\t{m['name'] or ''}\t{m['as_of_date'] or ''}\t{m['revision']}\t{m['saved_at']}" for m in models]
    return "\n".join(lines)


def get_text(payload: dict[str, Any], args: dict[str, Any]) -> str:
    doc = payload["doc"]
    rows = _wanted_rows(doc, args)
    out = {
        "code": payload["code"],
        "revision": payload["revision"],
        "saved_at": payload["saved_at"],
        "revisions": [r["revision"] for r in payload["revisions"]],
        "rows_shown": len(rows),
        "rows_total": len(doc["rows"]),
        "doc": {**doc, "rows": rows},
    }
    return json.dumps(out, ensure_ascii=False)


def _number(value: float | None) -> str:
    return "" if value is None else f"{value:.10g}"


def _issue_line(issue: dict[str, Any]) -> str:
    where = issue.get("rowId") or ""
    if issue.get("periodId"):
        where += f"@{issue['periodId']}"
    scenario = f" [{issue['scenarioId']}]" if issue.get("scenarioId") else ""
    return f"{issue['level']}\t{issue['code']}\t{where}\t{issue['message']}{scenario}"


def compute_text(payload: dict[str, Any], args: dict[str, Any]) -> str:
    from app.fin_model import check_model, evaluate_model

    doc = payload["doc"]
    rows = _wanted_rows(doc, args)
    scenario = args.get("scenario")
    overrides = args.get("overrides")
    if scenario is not None and scenario not in {s["id"] for s in doc["scenarios"]}:
        raise ValueError(f"scenario {scenario} is not in the model; scenarios: {[s['id'] for s in doc['scenarios']]}")
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("overrides must be an object {row id: number | {period id: number}}")
    check = check_model(doc)
    head = (f"{payload['code']} {doc['meta']['companyName']} 版 {payload['revision']}"
            f" シナリオ {scenario or '上書きなし'}{' + overrides' if overrides else ''}"
            f" 金額は{doc['meta']['currency']}の百万円")
    if check.model is None:
        lines = [head, "文書が今のエンジンの検証を通らないので計算できない", "## issues"]
        return "\n".join(lines + [_issue_line(issue.to_dict()) for issue in check.issues])
    result = evaluate_model(check.model, scenario_id=scenario, overrides=overrides)
    values = result.values
    issues = [issue.to_dict() for issue in result.issues]
    periods = doc["periods"]
    lines = [head, "## 期間行", "\t".join(["id", "label", "unit", *(p["id"] for p in periods)]),
             "\t".join(["", "", "", *(p["type"] for p in periods)])]
    for row in rows:
        if not row.get("isScalar"):
            cells = values[row["id"]]
            lines.append("\t".join([row["id"], row["label"], row["unit"], *(_number(cells[p["id"]]) for p in periods)]))
    scalars = [row for row in rows if row.get("isScalar")]
    if scalars:
        lines += ["## scalar 行", "id\tlabel\tunit\tvalue"]
        lines += [f"{row['id']}\t{row['label']}\t{row['unit']}\t{_number(values[row['id']])}" for row in scalars]
    lines += ["## issues", *(_issue_line(issue) for issue in issues)] if issues else ["## issues", "なし"]
    return "\n".join(lines)
