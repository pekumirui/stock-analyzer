from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GUIDE = Path(__file__).resolve().parents[1] / "app" / "fin_model" / "guide.md"
LIST_PATH = "/api/models"
PATCH_KEYS = ("rows", "delete_rows", "set", "revision")
TOOL_NAMES = ("model_guide", "model_snapshot", "model_list", "model_get", "model_compute", "model_put", "model_patch")
ARGS_SECTION = "model_guide の「ツールと引数」"
SNAPSHOT_QUARTERS = 12
CONSOLIDATIONS = {True: "consolidated", False: "non_consolidated"}
ANCHOR_LABELS = {"net_sales": "売上高", "gross_profit": "売上総利益", "sga": "販管費", "operating_income": "営業利益",
                 "net_income": "純利益", "eps": "EPS"}


def model_path(code5: str) -> str:
    return f"/api/stock/{code5}/model"


def context_path(code5: str) -> str:
    return f"/api/stock/{code5}/model/context"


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


def consolidation_param(args: dict[str, Any]) -> str:
    consolidated = args.get("consolidated", True)
    if not isinstance(consolidated, bool):
        raise ValueError("consolidated は true か false で書く")
    return CONSOLIDATIONS[consolidated]


def unsaved_doc(args: dict[str, Any]) -> dict[str, Any]:
    if "code" in args or "revision" in args:
        raise ValueError("model_compute には code（保存した版を計算する）か doc（保存しない文書を計算する）のどちらか 1 つを渡す。"
                         "doc と一緒に code・revision は渡せない")
    return _doc_arg("model_compute", args)


def doc_context_params(doc: dict[str, Any]) -> tuple[str | None, dict[str, str]]:
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
    horizon = doc.get("horizon") if isinstance(doc.get("horizon"), dict) else {}
    code = meta.get("code")
    params = {}
    if meta.get("consolidation") in CONSOLIDATIONS.values():
        params["consolidation"] = meta["consolidation"]
    if isinstance(meta.get("asOfDate"), str):
        params["as_of_date"] = meta["asOfDate"]
    if isinstance(horizon.get("actualThrough"), str):
        params["actual_through"] = horizon["actualThrough"]
    return (code if isinstance(code, str) and code else None), params


def unsaved_payload(doc: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    context = context or {}
    return {"code": None, "revision": None, "doc": doc, "market": context.get("market"), "actuals": context.get("actuals")}


def _wanted_rows(doc: dict[str, Any], args: dict[str, Any]) -> list[dict[str, Any]]:
    rows = args.get("rows")
    all_rows = doc.get("rows") or []
    if rows is None:
        return all_rows
    if not isinstance(rows, list) or not all(isinstance(r, str) for r in rows):
        raise ValueError("引数 rows は行 id の配列で書く")
    missing = sorted(set(rows) - {row["id"] for row in all_rows})
    if missing:
        raise ValueError(f"引数 rows の行がモデルに無い: {missing}")
    return [row for row in all_rows if row["id"] in set(rows)]


def snapshot_text(context: dict[str, Any], as_of: str) -> str:
    actuals = context.get("actuals") or {}
    quarters = actuals.get("quarters") or {}
    bs = context.get("bs") or {}
    return json.dumps({
        "code": context["code"],
        "as_of": as_of,
        "consolidation": context["consolidation"],
        "unit": "JPY million",
        "note": "quarters は 3 か月単独（eps は円）。None は未開示か、基準変更・変則決算で単独差が作れない期",
        "market": context.get("market"),
        "quarters": dict(list(quarters.items())[-SNAPSHOT_QUARTERS:]),
        "guidance": actuals.get("guidance"),
        "latestBsDate": bs.get("latestBsDate"),
        "period": bs.get("period"),
        "rows": bs.get("rows") or {},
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
        "rows_total": len(doc.get("rows") or []),
        "doc": {**doc, "rows": rows},
    }
    return json.dumps(out, ensure_ascii=False)


def _number(value: float | None) -> str:
    return "" if value is None else f"{value:.10g}"


def _pct(value: float | None) -> str:
    return "" if value is None else f"{value:.1%}"


def _issue_line(issue: dict[str, Any]) -> str:
    fixed = {"level", "code", "message", "scenarioId"}
    where = " ".join(f"{key}={value}" for key, value in issue.items() if key not in fixed and value is not None)
    scenario = f" [{issue['scenarioId']}]" if issue.get("scenarioId") else ""
    return f"{issue['level']}\t{issue['code']}\t{where}\t{issue['message']}{scenario}"


def _market_lines(market: dict[str, Any] | None) -> list[str]:
    if not market:
        return ["## 市場", "DB に株価・株式数・BS が無いので、エンジンの既定値で計算した（バリュエーションは参考にならない）"]
    keys = ("price", "asOfPrice", "netShares", "marketCapM", "cashM", "debtM", "netCashM", "latestBsDate")
    return ["## 市場", "\t".join(keys), "\t".join(str(market.get(k)) if isinstance(market.get(k), str) else _number(market.get(k))
                                                for k in keys)]


def _theses_lines(doc: dict[str, Any]) -> list[str]:
    lines = ["## 論点", "id\ttitle\thypothesis\tevidence\tnextQuarterCheck\trowIds"]
    for t in doc.get("theses") or []:
        lines.append("\t".join([t["id"], t["title"], t["hypothesis"], t["evidence"], t["nextQuarterCheck"],
                                ",".join(t["rowIds"])]))
    return lines


def _anchors_then_breakdowns_then_kpis(doc: dict[str, Any], anchor_order: tuple[str, ...], wanted: list[dict[str, Any]]) -> list[tuple[str, dict]]:
    anchors = doc.get("plAnchors") or {}
    wanted_ids = {row["id"] for row in wanted}
    out: list[tuple[str, dict]] = []
    for anchor in anchor_order:
        if anchor not in anchors:
            continue
        out.append(("anchor", {"id": anchor, "label": ANCHOR_LABELS.get(anchor, anchor),
                                "unit": "jpy" if anchor == "eps" else "jpy_m"}))
        out += [("breakdown", row) for row in wanted if row.get("block") == "pl_breakdown" and row.get("parentAnchor") == anchor]
    out += [("kpi", row) for row in doc.get("rows") or [] if row["id"] in wanted_ids and row.get("block") == "kpi"]
    return out


def _table_lines(title: str, ordered: list[tuple[str, dict]], columns: list[str], head: list[str],
                 cells: dict[str, dict[str, Any]]) -> list[str]:
    lines = [title, "\t".join(["id", "label", "unit", *columns]), "\t".join(["", "", "", *head])]
    for kind, row in ordered:
        mark = "  " if kind == "breakdown" else ""
        values = cells.get(row["id"]) or {}
        lines.append("\t".join([mark + row["id"], row["label"], row["unit"], *(_number(values.get(c)) for c in columns)]))
    return lines


def _annual_cells(computed: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for fy, by_row in (computed.get("annuals") or {}).items():
        for row_id, value in by_row.items():
            out.setdefault(row_id, {})[fy] = value
    return out


def _guidance_lines(actuals: dict[str, Any] | None, computed: dict[str, Any]) -> list[str]:
    guidance = (actuals or {}).get("guidance")
    if not guidance:
        return ["## 会社計画差", "会社の通期予想が DB に無い"]
    fy = guidance["fy"]
    diff = ((computed.get("valuations") or {}).get(fy) or {}).get("guidanceDiff") or {}
    model = (computed.get("annuals") or {}).get(fy) or {}
    ranges = guidance.get("ranges") or {}
    lines = [f"## 会社計画差 {fy}", "id\tmodel\tguidance\trange\tdiff\tpct"]
    for key in ("net_sales", "operating_income", "net_income", "eps"):
        if guidance.get(key) is None and key not in diff:
            continue
        cell = diff.get(key) or {}
        bounds = ranges.get(key)
        lines.append("\t".join([key, _number(model.get(key)), _number(guidance.get(key)),
                                f"{_number(bounds[0])}〜{_number(bounds[1])}" if bounds else "",
                                _number(cell.get("diff")), _pct(cell.get("pct"))]))
    return lines


def _backfit_lines(computed: dict[str, Any], anchor_order: tuple[str, ...]) -> list[str]:
    backfit = computed.get("backfit") or {}
    if not backfit:
        return ["## バックフィット残差", "実績期で式とアンカー実績の両方がそろう期が無い（実績期の入力に値を入れると検算できる）"]
    lines = ["## バックフィット残差（modeled − actual。salesRatioDiff は売上比）", "quarter\tanchor\tactual\tmodeled\tdiff\tsalesRatioDiff"]
    for quarter, by_anchor in backfit.items():
        for anchor in anchor_order:
            cell = by_anchor.get(anchor)
            if cell:
                lines.append("\t".join([quarter, anchor, _number(cell.get("actual")), _number(cell.get("modeled")),
                                        _number(cell.get("diff")), _pct(cell.get("salesRatioDiff"))]))
    return lines


def _valuation_lines(computed: dict[str, Any]) -> list[str]:
    lines = ["## バリュエーション（PER は現在株価 ÷ モデル EPS、EV/営業利益 は (時価総額 − ネット現金) ÷ モデル営業利益）",
             "fy\tper\tevM\tevEbit"]
    for fy, cell in (computed.get("valuations") or {}).items():
        lines.append("\t".join([fy, _number(cell.get("per")), _number(cell.get("evM")), _number(cell.get("evEbit"))]))
    return lines


def compute_text(payload: dict[str, Any], args: dict[str, Any]) -> str:
    from app.fin_model import PL_ANCHOR_ORDER, check_model, evaluate_model

    scenario = args.get("scenario")
    overrides = args.get("overrides")
    if overrides is not None and (not isinstance(overrides, dict) or not all(isinstance(v, dict) for v in overrides.values())):
        raise ValueError("引数 overrides は {行 id: {四半期 id か FY id: 数値}} のオブジェクトで書く")
    market, actuals = payload.get("market"), payload.get("actuals")
    check = check_model(payload["doc"], market=market, actuals=actuals)
    where = "保存しない文書" if payload["revision"] is None else f"版 {payload['revision']}"
    if check.model is None:
        lines = [f"{payload['code'] or ''} {where}".strip(), "文書が今のエンジンの検証を通らないので計算できない", "## issues"]
        return "\n".join(lines + [_issue_line(issue.to_dict()) for issue in check.issues])
    doc, plan = check.model.doc, check.model.plan
    if scenario is not None and scenario not in {s["id"] for s in doc.get("scenarios") or []}:
        raise ValueError(f"引数 scenario の {scenario} はモデルに無い。scenarios: {[s['id'] for s in doc.get('scenarios') or []]}")
    wanted = _wanted_rows(doc, args)
    result = evaluate_model(check.model, market=market, actuals=actuals, scenario_id=scenario, overrides=overrides)
    computed = result.computed
    issues = [issue.to_dict() for issue in check.issues]
    issues += [issue for issue in (i.to_dict() for i in result.issues) if issue not in issues]

    meta = doc["meta"]
    head = (f"{payload['code'] or meta['code']} {meta['companyName']} {where}"
            f" シナリオ {scenario or '上書きなし'}{' + overrides' if overrides else ''}"
            f" 金額は百万円（eps は円）。実績は {doc['horizon']['actualThrough']} まで、今期は {doc['horizon']['currentFy']}")
    ordered = _anchors_then_breakdowns_then_kpis(doc, PL_ANCHOR_ORDER, wanted)
    quarter_ids = [q["id"] for q in plan["quarters"]]
    annual_ids = [a["id"] for a in plan["annuals"]]
    anchors = doc.get("plAnchors") or {}
    fresh = (actuals or {}).get("postSaveQuarters") or []
    if fresh:
        head += (f"\n保存後に決算実績が入った四半期: {', '.join(fresh)}。horizon.actualThrough を進め、"
                 "論点の nextQuarterCheck とバックフィット残差を見直す")
    lines = [head, *_market_lines(market), *_theses_lines(doc),
             "## PL アンカー（式と根拠）", "id\tformula\tbasis",
             *(f"{a}\t{anchors[a]['formula']}\t{anchors[a].get('basis', '')}" for a in PL_ANCHOR_ORDER if a in anchors),
             *_table_lines("## 四半期（A は実績、E は予想）", ordered, quarter_ids,
                           ["A" if q["isActual"] else "E" for q in plan["quarters"]], computed.get("quarters") or {}),
             *_table_lines("## 通期", ordered, annual_ids,
                           ["予想込み" if a["hasForecast"] else "実績" for a in plan["annuals"]], _annual_cells(computed)),
             *_guidance_lines(actuals, computed),
             *_backfit_lines(computed, PL_ANCHOR_ORDER),
             *_valuation_lines(computed)]
    lines += ["## issues", *(_issue_line(issue) for issue in issues)] if issues else ["## issues", "なし"]
    return "\n".join(lines)
