from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GUIDE = Path(__file__).resolve().parents[1] / "app" / "fin_model" / "guide.md"
LIST_PATH = "/api/models"
PATCH_KEYS = ("rows", "delete_rows", "set", "revision")
TOOL_NAMES = ("model_guide", "model_snapshot", "model_list", "model_get", "model_compute", "model_put", "model_patch")
ARGS_SECTION = "model_guide の「ツールと引数」"


def model_path(code5: str) -> str:
    return f"/api/stock/{code5}/model"


def guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def reject_unknown_args(tool: str, schema: dict[str, Any], args: dict[str, Any]) -> None:
    from app.fin_model.issues import close_names

    known = list(schema.get("properties") or {})
    unknown = [name for name in args if name not in known]
    if not unknown:
        return
    named = []
    for name in unknown:
        near = close_names(name, known)
        named.append(f"{name}（近い引数: {', '.join(near)}）" if near else name)
    usable = ", ".join(known) if known else "なし"
    raise ValueError(f"{tool} に知らない引数がある: {'、'.join(named)}。使える引数: {usable}。意味は {ARGS_SECTION}")


def _flag(args: dict[str, Any], name: str) -> dict[str, bool]:
    if name not in args:
        return {}
    if not isinstance(args[name], bool):
        raise ValueError(f"引数 {name} は true か false で書く")
    return {name: args[name]}


def _doc_arg(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    doc = args.get("doc")
    if not isinstance(doc, dict):
        raise ValueError(f"{tool} の引数 doc に、モデルの文書をオブジェクトで渡す（文字列にしない）。形は model_guide の「文書の形」")
    return doc


def _save_options(args: dict[str, Any]) -> dict[str, Any]:
    options: dict[str, Any] = _flag(args, "dry_run")
    if "author_ai" in args:
        options["author_ai"] = args["author_ai"]
    return options


def put_body(args: dict[str, Any]) -> dict[str, Any]:
    return {"doc": _doc_arg("model_put", args), **_save_options(args)}


def patch_body(args: dict[str, Any]) -> dict[str, Any]:
    body = {key: args[key] for key in PATCH_KEYS if key in args}
    if not body:
        raise ValueError(f"model_patch には rows・delete_rows・set のどれかを渡す。意味は {ARGS_SECTION}")
    return {**body, **_save_options(args)}


def revision_param(args: dict[str, Any]) -> dict[str, int]:
    raw = args.get("revision")
    if raw is None:
        return {}
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError("引数 revision は 1 以上の整数で書く")
    return {"revision": raw}


def unsaved_payload(args: dict[str, Any]) -> dict[str, Any]:
    if "code" in args or "revision" in args:
        raise ValueError("model_compute には code（保存した版を計算する）か doc（保存しない文書を計算する）のどちらか 1 つを渡す。"
                         "doc と一緒に code・revision は渡せない")
    return {"code": None, "revision": None, "doc": _doc_arg("model_compute", args)}


def _wanted_rows(doc: dict[str, Any], args: dict[str, Any]) -> list[dict[str, Any]]:
    section = args.get("section")
    rows = args.get("rows")
    if section is not None and rows is not None:
        raise ValueError("引数 section と rows は一緒に渡せない。どちらか 1 つで行を絞る")
    if section is not None:
        if section not in {s["id"] for s in doc["sections"]}:
            raise ValueError(f"引数 section の {section} はモデルに無い。section: {[s['id'] for s in doc['sections']]}")
        return [row for row in doc["rows"] if row["sectionId"] == section]
    if rows is not None:
        if not isinstance(rows, list) or not all(isinstance(r, str) for r in rows):
            raise ValueError("引数 rows は行 id の配列で書く")
        missing = sorted(set(rows) - {row["id"] for row in doc["rows"]})
        if missing:
            raise ValueError(f"引数 rows の行がモデルに無い: {missing}")
        return [row for row in doc["rows"] if row["id"] in set(rows)]
    return doc["rows"]


def snapshot_text(table: dict[str, Any], as_of: str, consolidated: bool) -> str:
    if not table["periods"]:
        basis = "連結" if consolidated else "個別"
        raise ValueError(f"{as_of} 時点で読める {basis} BS が無い。開示時刻と consolidated を確認する")
    [period] = table["periods"]
    if period["consolidated"] != consolidated or table["unit"] != "JPY":
        raise ValueError("BS の連結区分または通貨が要求と違う")
    rows = {}
    for row in table["rows"]:
        [cell] = row["cells"]
        value = cell.get("value") if cell else None
        rows[row["key"]] = {
            "label": row["label"], "value": None if value is None else value / 1_000_000,
            "source": cell.get("source") if cell else None, "elements": row["elements"],
        }
    return json.dumps({
        "code": table["code"], "as_of": as_of, "latestBsDate": period["period_end"],
        "period": period, "unit": "JPY million", "rows": rows,
    }, ensure_ascii=False, allow_nan=False)


def list_text(payload: dict[str, Any]) -> str:
    models = payload["models"]
    if not models:
        return "財務モデルはまだ無い"
    fields = ("code", "name", "as_of_date", "revision", "saved_at", "creator_ai", "author_ai")
    lines = ["\t".join(fields)]
    lines += ["\t".join(str(m.get(key) or "") for key in fields) for m in models]
    return "\n".join(lines)


def get_text(payload: dict[str, Any], args: dict[str, Any]) -> str:
    doc = payload["doc"]
    rows = _wanted_rows(doc, args)
    out = {
        "code": payload["code"],
        "revision": payload["revision"],
        "saved_at": payload["saved_at"],
        "creator_ai": payload.get("creator_ai"),
        "author_ai": payload.get("author_ai"),
        "revision_authors": {str(r["revision"]): r.get("author_ai") for r in payload["revisions"]},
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


def _sensitivity_lines(model: Any, scenario: str | None, overrides: dict[str, Any] | None, values: dict[str, Any]) -> list[str]:
    from app.fin_model import evaluate_model

    doc = model.doc
    grid = doc.get("sensitivity")
    if grid is None:
        raise ValueError("引数 sensitivity: この文書に sensitivity（感度表）が無い")
    rows = {row["id"]: row for row in doc["rows"]}
    target = rows[grid["targetRowId"]]
    row_param, col_param = grid["rowParam"], grid["colParam"]
    head = (f"## 感度表 {grid['title']}（{target['label']} {target['id']} の値。"
            f"行は {row_param['label']} {row_param['rowId']}、列は {col_param['label']} {col_param['rowId']}。いまの上書きの上で 2 行を上書きして計算）")
    now = (f"いま: {row_param['rowId']} = {_number(values[row_param['rowId']])}、{col_param['rowId']} = {_number(values[col_param['rowId']])}"
           f" → {target['id']} = {_number(values[target['id']])}")
    lines = [head, now, "\t".join([f"{row_param['rowId']} \\ {col_param['rowId']}", *(_number(c) for c in col_param["values"])])]
    for r in row_param["values"]:
        cells = []
        for c in col_param["values"]:
            moved = {**(overrides or {}), row_param["rowId"]: r, col_param["rowId"]: c}
            cells.append(_number(evaluate_model(model, scenario_id=scenario, overrides=moved).values[target["id"]]))
        lines.append("\t".join([_number(r), *cells]))
    return lines


def compute_text(payload: dict[str, Any], args: dict[str, Any], facts: Any) -> str:
    from app.fin_model import check_model, evaluate_model, terminal_share

    scenario = args.get("scenario")
    overrides = args.get("overrides")
    sensitivity = _flag(args, "sensitivity").get("sensitivity", False)
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("引数 overrides は {行 id: 数値 | {期 id: 数値}} のオブジェクトで書く")
    check = check_model(payload["doc"], facts)
    where = "保存しない文書" if payload["revision"] is None else f"版 {payload['revision']}"
    if check.model is None:
        lines = [f"{payload['code'] or ''} {where}".strip(), "文書が今のエンジンの検証を通らないので計算できない", "## issues"]
        return "\n".join(lines + [_issue_line(issue.to_dict()) for issue in check.issues])
    doc = check.model.doc
    if scenario is not None and scenario not in {s["id"] for s in doc["scenarios"]}:
        raise ValueError(f"引数 scenario の {scenario} はモデルに無い。scenarios: {[s['id'] for s in doc['scenarios']]}")
    rows = _wanted_rows(doc, args)
    head = (f"{payload['code'] or doc['meta']['code']} {doc['meta']['companyName']} {where}"
            f" シナリオ {scenario or '上書きなし'}{' + overrides' if overrides else ''}"
            f" 金額は{doc['meta']['currency']}の百万円")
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
    valuation = doc.get("valuation") or {}
    if valuation.get("terminalPvRowId"):
        share = terminal_share(valuation, values)
        lines.append("## 継続価値の比率 " + (f"{share:.1%}" if share is not None else "算出不可"))
    if sensitivity:
        lines += _sensitivity_lines(check.model, scenario, overrides, values)
    lines += ["## issues", *(_issue_line(issue) for issue in issues)] if issues else ["## issues", "なし"]
    return "\n".join(lines)
