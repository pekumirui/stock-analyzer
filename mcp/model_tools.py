from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from app.fin_model.authors import parse_author

GUIDE = Path(__file__).resolve().parents[1] / "app" / "fin_model" / "guide.md"
LIST_PATH = "/api/models"
PATCH_KEYS = ("rows", "delete_rows", "set", "revision", "model_key")
REPORT_PATCH_KEYS = ("id", "sections", "set", "model_key", "model_revision")
TOOL_NAMES = ("model_guide", "model_snapshot", "model_list", "model_get", "model_compute", "model_put", "model_patch",
              "report_list", "report_get", "report_put", "report_patch", "report_delete")
REPORT_FIELDS = ("id", "model_key", "model_revision", "author_ai", "saved_at", "stance", "stance_reason")
SNAPSHOT_QUARTERS = 12
SAVE_ONLY_SHOWN = 3
PRICE_MARKET_KEYS = frozenset({"price", "asOfPrice", "marketCapM"})
CONSOLIDATIONS = {True: "consolidated", False: "non_consolidated"}
ANCHOR_LABELS = {"net_sales": "売上高", "gross_profit": "売上総利益", "sga": "販管費", "operating_income": "営業利益",
                 "net_income": "純利益", "eps": "EPS"}


def model_path(code5: str) -> str:
    return f"/api/stock/{code5}/model"


def context_path(code5: str) -> str:
    return f"/api/stock/{code5}/model/context"


def reports_path(code5: str, report_id: object = None) -> str:
    if report_id is None:
        return f"/api/stock/{code5}/reports"
    if isinstance(report_id, bool) or not isinstance(report_id, int) or report_id < 1:
        raise ValueError("引数 id は report_list の id（1 以上の整数）で書く")
    return f"/api/stock/{code5}/reports/{report_id}"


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
    raise ValueError(f"{tool} に知らない引数がある: {'、'.join(named)}。使える引数: {usable}")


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
    parse_author(args)
    author = {key: args[key] for key in ("author_ai", "author_version") if key in args}
    return {**_flag(args, "dry_run"), **author}


def put_body(args: dict[str, Any]) -> dict[str, Any]:
    return {"doc": _doc_arg("model_put", args), **_save_options(args)}


def report_body(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args.get("doc"), dict):
        raise ValueError("report_put の引数 doc に、レポートの文書をオブジェクトで渡す（文字列にしない）")
    ref = {key: args[key] for key in ("model_key", "model_revision") if key in args}
    return {"doc": args["doc"], **ref, **_save_options(args)}


def report_patch_body(args: dict[str, Any]) -> dict[str, Any]:
    report_id = args.get("id")
    if isinstance(report_id, bool) or not isinstance(report_id, int) or report_id < 1:
        raise ValueError("report_patch の引数 id は report_list の id（1 以上の整数）で書く")
    if not any(key in args for key in ("sections", "set", "model_key", "model_revision")):
        raise ValueError("report_patch には sections・set・model_key・model_revision のどれかを渡す")
    for key in ("sections", "set"):
        if key in args and not isinstance(args[key], dict):
            raise ValueError(f"report_patch の引数 {key} はオブジェクトで書く")
    revision = args.get("model_revision")
    if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1):
        raise ValueError("引数 model_revision は 1 以上の整数で書く")
    body = {key: args[key] for key in REPORT_PATCH_KEYS if key in args}
    return {**body, **_save_options(args)}


def report_list_params(args: dict[str, Any]) -> dict[str, Any]:
    params = {key: args[key] for key in ("model_key", "model_revision") if key in args}
    revision = params.get("model_revision")
    if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1):
        raise ValueError("引数 model_revision は 1 以上の整数で書く")
    return params


def report_list_text(payload: dict[str, Any]) -> str:
    reports = payload["reports"]
    if not reports:
        return f"{payload['code']} のレポートはまだ無い"
    lines = ["\t".join(REPORT_FIELDS)]
    lines += ["\t".join(" ".join(str(r[key]).split()) for key in REPORT_FIELDS) for r in reports]
    return "\n".join(lines)


def patch_body(args: dict[str, Any]) -> dict[str, Any]:
    body = {key: args[key] for key in PATCH_KEYS if key in args}
    if not body:
        raise ValueError("model_patch には rows・delete_rows・set のどれかを渡す")
    return {**body, **_save_options(args)}


def revision_param(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    raw = args.get("revision")
    if raw is not None:
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
            raise ValueError("引数 revision は 1 以上の整数で書く")
        out["revision"] = raw
    key = args.get("model_key")
    if key is not None:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("引数 model_key は保存結果か model_list の系列名を指定する")
        out["model_key"] = key.strip()
    return out


def consolidation_param(args: dict[str, Any]) -> str:
    consolidated = args.get("consolidated", True)
    if not isinstance(consolidated, bool):
        raise ValueError("consolidated は true か false で書く")
    return CONSOLIDATIONS[consolidated]


def include_price_param(args: dict[str, Any]) -> bool:
    include_price = args.get("include_price", True)
    if not isinstance(include_price, bool):
        raise ValueError("include_price は true か false で書く")
    return include_price


def unsaved_doc(args: dict[str, Any]) -> dict[str, Any]:
    if "code" in args or "revision" in args or "model_key" in args:
        raise ValueError("model_compute には code（保存した版を計算する）か doc（保存しない文書を計算する）のどちらか 1 つを渡す。"
                         "doc と一緒に code・revision・model_key は渡せない")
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


SEGMENT_NOTE = (
    "作成時に必ず model_snapshot の `segments` を読み、全事業を調べる。期ごとの start〜end は開示期間（累計を含む）。items の sales は外部売上、totalSales は内部込み、profit は開示利益。salesQ・profitQ は計算できた3か月単独値（百万円）。累計を単独に転記しない。\n"
    "文書の `segments` に mode、evidence（区分の出典）、items（配列）を置く。開示ありは disclosed。単一と開示本文で確認したら single（全社1件）、データなしは単一と推定せず説明資料などで補う manual。既存版への追加は model_patch の set.segments。項目例は次の通り。\n"
    "{\"name\":\"サービス他\",\"salesRow\":\"svc_sales\",\"profitRow\":\"svc_op\",\"research\":\"保守契約の増加と人件費が採算に影響\",\"evidence\":\"決算説明資料 p.6\",\"nextCheck\":\"契約数の増減と粗利率を確認\",\"kpiRows\":[\"contracts\"]}\n"
    "- name は開示名と一致させる。その他も調査し、消去・全社には adjustment=true を付ける。各事業で市場・競合、増減収益の要因、予想根拠、出典、次回の確認点とKPI行を記入する。未調査は SEGMENT_COVERAGE、予想合計の不一致は SEGMENT_TOTAL。\n"
    "- 売上と利益は重複しない jpy_m、sum の行id。単独実績はDB優先で自動入力する。欠ける実績は出典をbasisに書いて補う。予想はKPIから式で作り、調整額も含めてPLに集計する。利益定義が違えば営業利益への調整を明記。single なら net_sales と operating_income を直接指定できる。\n"
)


def _periods(previous: str) -> tuple[str, str]:
    year, q = int(previous[:4]), int(previous[5])
    target = f"{year + (q == 4):04d}-{q % 4 + 1}Q"
    return target, f"{int(target[:4]) - 1:04d}-{target[5:]}"


def _focus(quarters: dict) -> dict | None:
    if not quarters:
        return None
    previous = max(quarters)
    target, prior = _periods(previous)
    return {"quarter": target, "previous": previous, "yearAgo": prior,
            "drivers": "月次・受注残・為替・同業のうち業績に効く数値を調べ、観測済みと残期間の仮定を分ける。"
                       "model_guide の nextQuarter と bear・bull を作る。変則決算では対象期を開示で確認。"}


def snapshot_text(context: dict[str, Any], as_of: str, *, include_price: bool = True) -> str:
    actuals = context.get("actuals") or {}
    quarters = actuals.get("quarters") or {}
    bs = context.get("bs") or {}
    market = context.get("market")
    if not include_price and isinstance(market, dict):
        market = {key: value for key, value in market.items() if key not in PRICE_MARKET_KEYS}
    return json.dumps({
        "code": context["code"],
        "as_of": as_of,
        "consolidation": context["consolidation"],
        "unit": "JPY million",
        "nextQuarter": _focus(quarters),
        "note": "quarters は 3 か月単独（eps は円）。consolidated は その期の決算が連結か個別か（連結を始める前の期は個別の値が入る）。None は未開示か、基準変更・変則決算で単独差が作れない期。\n"
                + SEGMENT_NOTE,
        "market": market,
        "quarters": dict(list(quarters.items())[-SNAPSHOT_QUARTERS:]),
        **({"segments": actuals["segments"]} if actuals.get("segments") else {}),
        "guidance": actuals.get("guidance"),
        "latestBsDate": bs.get("latestBsDate"),
        "period": bs.get("period"),
        "rows": bs.get("rows") or {},
    }, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def list_text(payload: dict[str, Any]) -> str:
    models = payload["models"]
    if not models:
        return "財務モデルはまだ無い"
    fields = ("code", "model_key", "name", "as_of_date", "revision", "saved_at", "creator_ai", "author_ai")
    lines = ["\t".join(fields)]
    lines += ["\t".join(str(m.get(key) or "") for key in fields) for m in models]
    return "\n".join(lines)


def get_text(payload: dict[str, Any], args: dict[str, Any]) -> str:
    doc = payload["doc"]
    rows = _wanted_rows(doc, args)
    out = {
        "code": payload["code"],
        "model_key": payload.get("model_key"),
        "revision": payload["revision"],
        "saved_at": payload["saved_at"],
        "creator_ai": payload.get("creator_ai"),
        "author_ai": payload.get("author_ai"),
        "revision_authors": {str(r["revision"]): r.get("author_ai") for r in payload["revisions"]},
        "revisions": [r["revision"] for r in payload["revisions"]],
        "series": [s["model_key"] for s in payload.get("series") or []],
        "rows_shown": len(rows),
        "rows_total": len(doc.get("rows") or []),
        "doc": {**doc, "rows": rows},
    }
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def _number(value: float | None) -> str:
    return "" if value is None else f"{value:.10g}"


def _pct(value: float | None) -> str:
    return "" if value is None else f"{value:.1%}"


def _issue_line(issue: dict[str, Any]) -> str:
    fixed = {"level", "code", "message", "scenarioId"}
    where = " ".join(f"{key}={value}" for key, value in issue.items() if key not in fixed and value is not None)
    scenario = f" [{issue['scenarioId']}]" if issue.get("scenarioId") else ""
    return f"{issue['level']}\t{issue['code']}\t{where}\t{issue['message']}{scenario}"


def _issue_lines(issues: Sequence[Any]) -> list[str]:
    lines = [_issue_line(issue.to_dict()) for issue in issues if not issue.save_only]
    later = [issue.message for issue in issues if issue.save_only]
    if later:
        more = f" ほか {len(later) - SAVE_ONLY_SHOWN} 件" if len(later) > SAVE_ONLY_SHOWN else ""
        lines.append(f"保存の前に直す説明の欄 {len(later)} 件（計算には使わない。全件は dry_run=true の model_put）: "
                     + " / ".join(later[:SAVE_ONLY_SHOWN]) + more)
    return lines


class _View(NamedTuple):
    doc: dict[str, Any]
    plan: dict[str, Any]
    market: dict[str, Any] | None
    actuals: dict[str, Any] | None
    computed: dict[str, Any]
    ordered: list[tuple[str, dict]]
    anchor_order: tuple[str, ...]
    next_cases: dict
    cases: list[tuple[str, dict[str, Any]]]


def _market_lines(v: _View) -> list[str]:
    market = v.market
    if not market:
        return ["## 市場", "株価・株式数・BS が無いので、仮の値で計算した（バリュエーションは参考にならない）"]
    keys = ("price", "asOfPrice", "netShares", "marketCapM", "cashM", "debtM", "netCashM", "latestBsDate")
    return ["## 市場", "\t".join(keys), "\t".join(str(market.get(k)) if isinstance(market.get(k), str) else _number(market.get(k))
                                                for k in keys)]


def _theses_lines(v: _View) -> list[str]:
    lines = ["## 論点", "id\ttitle\thypothesis\tevidence\tnextQuarterCheck\trowIds"]
    for t in v.doc.get("theses") or []:
        lines.append("\t".join([t["id"], t["title"], t["hypothesis"], t["evidence"], t["nextQuarterCheck"],
                                ",".join(t["rowIds"])]))
    return lines


def _anchor_lines(v: _View) -> list[str]:
    anchors = v.doc.get("plAnchors") or {}
    return ["## PL アンカー（式と根拠）", "id\tformula\tbasis",
            *(f"{a}\t{anchors[a]['formula']}\t{anchors[a].get('basis', '')}" for a in v.anchor_order if a in anchors)]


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


def _quarter_lines(v: _View) -> list[str]:
    quarters = v.plan["quarters"]
    return _table_lines("## 四半期（A は実績、E は予想）", v.ordered, [q["id"] for q in quarters],
                        ["A" if q["isActual"] else "E" for q in quarters], v.computed.get("quarters") or {})


def _annual_lines(v: _View) -> list[str]:
    annuals = v.plan["annuals"]
    cells: dict[str, dict[str, Any]] = {}
    for fy, by_row in (v.computed.get("annuals") or {}).items():
        for row_id, value in by_row.items():
            cells.setdefault(row_id, {})[fy] = value
    return _table_lines("## 通期", v.ordered, [a["id"] for a in annuals],
                        ["予想込み" if a["hasForecast"] else "実績" for a in annuals], cells)


def _guidance_lines(v: _View) -> list[str]:
    guidance = (v.actuals or {}).get("guidance")
    if not guidance:
        return ["## 会社計画差", "会社の通期予想が無い"]
    fy = guidance["fy"]
    diff = ((v.computed.get("valuations") or {}).get(fy) or {}).get("guidanceDiff") or {}
    model = (v.computed.get("annuals") or {}).get(fy) or {}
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


def _valuation_lines(v: _View) -> list[str]:
    lines = ["## バリュエーション（PER は現在株価 ÷ モデル EPS、EV/営業利益 は (時価総額 − ネット現金) ÷ モデル営業利益）",
             "fy\tper\tevM\tevEbit"]
    for fy, cell in (v.computed.get("valuations") or {}).items():
        lines.append("\t".join([fy, _number(cell.get("per")), _number(cell.get("evM")), _number(cell.get("evEbit"))]))
    return lines


def _scenario_lines(v: _View) -> list[str]:
    lines = ["## シナリオ別の通期（基本は上書きなし。渡した overrides はすべてに重ねる）",
             "シナリオ\tfy\t売上高\t営業利益\t純利益\tEPS\tper\tevEbit"]
    for label, computed in v.cases:
        for year in v.plan["annuals"]:
            if year["hasForecast"]:
                row = computed["annuals"][year["id"]]
                value = computed["valuations"].get(year["id"]) or {}
                numbers = [*(row.get(key) for key in ("net_sales", "operating_income", "net_income", "eps")),
                           value.get("per"), value.get("evEbit")]
                lines.append("\t".join([label, year["id"], *map(_number, numbers)]))
    return lines


def _delta(value, ref):
    return None if value is None or ref is None else value - ref


def _next_lines(v: _View) -> list[str]:
    previous = v.doc["horizon"]["actualThrough"]
    target, prior = _periods(previous)
    history = (v.actuals or {}).get("quarters") or {}
    actual = history.get(target) or {}
    grid = v.computed["quarters"]
    lines = [f"## 次Q（{target} 単独・選択中の試算）",
             f"項目\t予想\t前年同期 {prior}\t前年差\t前Q {previous}\t前Q差\t発表実績\t実績−予想"]

    def cell(row, period):
        return grid.get(row, {}).get(period, (history.get(period) or {}).get(row) if row in v.anchor_order else None)

    def compare(label, row, reported=None):
        value, year, last = (cell(row, p) for p in (target, prior, previous))
        values = [value, year, _delta(value, year), last, _delta(value, last), reported, _delta(reported, value)]
        lines.append(label + "\t" + "\t".join("–" if n is None else _number(n) for n in values))

    for row in v.anchor_order:
        if row in v.doc["plAnchors"]:
            compare(ANCHOR_LABELS[row], row, actual.get(row))
    for period, label in ((prior, "前年同期"), (previous, "前Q")):
        if (history.get(period) or {}).get("consolidated") == (v.doc["meta"]["consolidation"] != "consolidated"):
            lines.append(f"注意 {label} は連結区分が異なる")
        gp, cost, op = (_delta(cell(row, target), cell(row, period))
                        for row in ("gross_profit", "sga", "operating_income"))
        if None not in (gp, cost, op):
            lines.append(f"営業増減益（対{label}） 粗利 {_number(gp)} ＋ 販管費効果 {_number(-cost)}"
                         f" ＋ その他差額 {_number(op - gp + cost)} ＝ {_number(op)}")
    for item in (v.doc.get("segments") or {}).get("items", []):
        facts = ((v.actuals or {}).get("segments") or {}).get(target, {}).get("items", {}).get(item["name"], {})
        single = v.doc["segments"]["mode"] == "single"
        compare(item["name"] + " 売上", item["salesRow"], actual.get("net_sales") if single else facts.get("salesQ"))
        compare(item["name"] + " 利益", item["profitRow"], actual.get("operating_income") if single else facts.get("profitQ"))
    for driver in v.doc["nextQuarter"]["drivers"]:
        row = driver["rowId"]
        lines.append(f"{row}={_number(cell(row, target))}  観測 {driver['observed']}（{driver['source']} {driver['published']}）"
                     f" → 仮定 {driver['assumption']} / 見直し {driver['invalidate']}")
    lines.append("文書の前提別（追加上書きなし）")
    for case in [None, *v.doc["scenarios"]]:
        values = v.next_cases[case["id"] if case else None]
        label = (case["label"] or case["id"]) if case else "基本"
        lines.append(label + "  " + "  ".join(
            ANCHOR_LABELS[r] + " " + (_number(values[r]) or "–")
            for r in ("net_sales", "operating_income", "net_income", "eps")))
    profits = [v.next_cases.get(key, {}).get("operating_income") for key in ("bear", None, "bull")]
    if None not in profits and not profits[0] < profits[1] < profits[2]:
        lines.append("要確認　弱気・基本・強気の営業利益が同額または逆転。対象期の式と上書き行を確認する")
    return lines


SECTIONS: tuple[tuple[str, Callable[[_View], list[str]]], ...] = (
    ("nextQuarter", _next_lines),
    ("market", _market_lines),
    ("theses", _theses_lines),
    ("anchors", _anchor_lines),
    ("quarters", _quarter_lines),
    ("annuals", _annual_lines),
    ("guidance", _guidance_lines),
    ("valuation", _valuation_lines),
    ("scenarios", _scenario_lines),
)
SECTION_NAMES = tuple(name for name, _ in SECTIONS)


def _wanted_sections(args: dict[str, Any]) -> set[str]:
    raw = args.get("sections")
    if raw is None:
        return set(SECTION_NAMES)
    if not isinstance(raw, list) or not raw or not all(isinstance(name, str) for name in raw):
        raise ValueError(f"引数 sections は節の名前の配列で書く（1 つ以上）。使える名前: {', '.join(SECTION_NAMES)}")
    unknown = [name for name in raw if name not in SECTION_NAMES]
    if unknown:
        raise ValueError(f"引数 sections の節が無い: {unknown}。使える名前: {', '.join(SECTION_NAMES)}")
    return set(raw)


def compute_text(payload: dict[str, Any], args: dict[str, Any]) -> str:
    from app.fin_model import PL_ANCHOR_ORDER, check_model, evaluate_model

    scenario = args.get("scenario")
    overrides = args.get("overrides")
    if overrides is not None and (not isinstance(overrides, dict) or not all(isinstance(v, dict) for v in overrides.values())):
        raise ValueError("引数 overrides は {行 id: {四半期 id か FY id: 数値}} のオブジェクトで書く")
    sections = _wanted_sections(args)
    market, actuals = payload.get("market"), payload.get("actuals")
    check = check_model(payload["doc"], market=market, actuals=actuals, trial=payload["revision"] is None)
    where = "保存しない文書" if payload["revision"] is None else f"版 {payload['revision']}"
    if check.model is None:
        lines = [f"{payload['code'] or ''} {where}".strip(), "文書に error があるので計算できない。下の issue を直す", "## issues"]
        return "\n".join(lines + _issue_lines(check.issues))
    doc, plan = check.model.doc, check.model.plan
    if scenario is not None and scenario not in {s["id"] for s in doc["scenarios"]}:
        raise ValueError(f"引数 scenario の {scenario} はモデルに無い。scenarios: {[s['id'] for s in doc['scenarios']]}")
    wanted = _wanted_rows(doc, args)
    result = evaluate_model(check.model, market=market, actuals=actuals, scenario_id=scenario, overrides=overrides)
    issues = list(check.issues)
    issues += [issue for issue in result.issues if issue not in issues]
    cases = []
    if "scenarios" in sections:
        for case in [None, *doc["scenarios"]]:
            found = evaluate_model(check.model, market=market, actuals=actuals,
                                   scenario_id=case["id"] if case else None, overrides=overrides)
            cases.append(((case["label"] or case["id"]) if case else "基本", found.computed))

    meta = doc["meta"]
    head = (f"{payload['code'] or meta['code']} {meta['companyName']} {where}"
            f" シナリオ {scenario or '上書きなし'}{' + overrides' if overrides else ''}"
            f" 金額は百万円（eps は円）。実績は {doc['horizon']['actualThrough']} まで、今期は {doc['horizon']['currentFy']}")
    fresh = (actuals or {}).get("postSaveQuarters") or []
    if fresh:
        head += (f"\n保存後に決算実績が入った四半期: {', '.join(fresh)}。horizon.actualThrough を進め、"
                 "論点の nextQuarterCheck を答え合わせする")
    view = _View(doc, plan, market, actuals, result.computed,
                 _anchors_then_breakdowns_then_kpis(doc, PL_ANCHOR_ORDER, wanted), PL_ANCHOR_ORDER, check.next_cases, cases)
    lines = [head]
    for name, build in SECTIONS:
        if name in sections:
            lines += build(view)
    lines += ["## issues", *(_issue_lines(issues) or ["なし"])]
    return "\n".join(lines)
