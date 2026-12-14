from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Query
from pydantic import ConfigDict
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..db import get_session, run_sqlite_write
from ..fin_model import ModelCheck, check_model
from ..fin_model.actuals import CONSOLIDATED, model_context
from ..models import FinModel, Stock
from .monthly._common import (
    ApiError,
    _jst_now,
    _parse_as_of,
    _parse_code,
    _parse_dry_run,
    _require_object,
    forbid_proxied_write,
)
from .shape import Shape

router = APIRouter()

MAX_DOC_BYTES = 1_000_000
DEFAULT_MODEL_KEY = "default"
MODEL_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}/[a-z0-9][a-z0-9._-]{0,79}$")
PL_ANCHORS = ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
SUMMARY_ACTUAL_QS = 4
SETTABLE_KEYS = ("meta", "horizon", "theses", "plAnchors", "actualOverrides", "scenarios")
PUT_KEYS = frozenset({"doc", "dry_run", "author_ai"})
PATCH_KEYS = frozenset({"revision", "rows", "delete_rows", "set", "dry_run", "author_ai", "model_key"})
_ANCHORS = ("after", "before")


class ModelIssue(Shape):
    model_config = ConfigDict(extra="allow")
    level: Literal["error", "warning"]
    code: str
    message: str


class ModelListItem(Shape):
    code: str
    model_key: str
    name: str | None
    as_of_date: str | None
    revision: int
    saved_at: datetime
    creator_ai: str | None
    author_ai: str | None


class ModelList(Shape):
    models: list[ModelListItem]


class ModelRevision(Shape):
    revision: int
    saved_at: datetime
    author_ai: str | None


class ModelSeriesInfo(Shape):
    model_key: str
    revision: int
    saved_at: datetime
    creator_ai: str | None
    author_ai: str | None


class ModelGet(Shape):
    code: str
    model_key: str
    revision: int
    saved_at: datetime
    creator_ai: str | None
    author_ai: str | None
    revisions: list[ModelRevision]
    series: list[ModelSeriesInfo]
    doc: dict[str, Any]
    plan: dict[str, Any] | None
    market: dict[str, Any] | None
    actuals: dict[str, Any] | None
    computed: dict[str, Any] | None
    issues: list[ModelIssue]


class SummaryQuarter(Shape):
    id: str
    fy: str | None = None
    consolidated: bool | None = None
    values: dict[str, float | None]


class SummaryModelItem(Shape):
    model_key: str
    revision: int
    saved_at: datetime
    creator_ai: str | None
    author_ai: str | None
    as_of_date: str | None
    currentFy: str | None
    nextQuarter: dict[str, float | None] | None = None
    annual: dict[str, float | None]
    valuation: dict[str, Any]
    errors: int
    warnings: int


class StockModelSummary(Shape):
    code: str
    currentFy: str | None
    nextQuarterId: str | None = None
    nextQuarterActual: dict[str, float | None] | None = None
    market: dict[str, Any] | None
    actualQuarters: list[SummaryQuarter]
    guidance: dict[str, Any] | None
    models: list[SummaryModelItem]


class ModelContext(Shape):
    code: str
    as_of: str | None
    consolidation: Literal["consolidated", "non_consolidated"]
    market: dict[str, Any] | None
    actuals: dict[str, Any] | None
    bs: dict[str, Any] | None = None


class ModelSummary(Shape):
    rows: int
    quarters: int
    scenarios: int
    currentFy: str
    valuations: dict[str, Any]


class ModelChanges(Shape):
    replaced: list[str]
    added: list[str]
    deleted: list[str]
    set: list[str]


class ModelSaved(Shape):
    code: str
    model_key: str
    dry_run: bool
    saved: bool
    unchanged: bool
    revision: int | None
    saved_at: datetime | None
    author_ai: str | None
    issues: list[ModelIssue]
    summary: ModelSummary
    changes: ModelChanges | None = None


def _dump(doc: dict[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def none_when_nothing_known(context: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    market, actuals = context["market"], context["actuals"]
    if not any(value is not None for value in market.values()):
        market = None
    if not actuals["quarters"] and actuals["guidance"] is None:
        actuals = None
    return market, actuals


def _context(db: Session, code: str, doc: object) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    return none_when_nothing_known(model_context(db, code, doc=doc))


def _check(raw: object, market: dict[str, Any] | None, actuals: dict[str, Any] | None) -> ModelCheck:
    return check_model(raw, market=market, actuals=actuals)


def _latest(db: Session, code: str, model_key: str) -> FinModel | None:
    return (db.query(FinModel)
            .filter(FinModel.code == code, FinModel.model_key == model_key)
            .order_by(FinModel.revision.desc()).first())


def _series_sort_key(model_key: str) -> tuple[int, str]:
    return (1 if model_key == DEFAULT_MODEL_KEY else 0, model_key)


def _list_series(db: Session, code: str) -> list[dict[str, Any]]:
    first_author = func.max(case((FinModel.revision == 1, FinModel.author_ai))).label("creator_ai")
    newest = (db.query(FinModel.model_key, func.max(FinModel.revision).label("revision"), first_author)
              .filter(FinModel.code == code)
              .group_by(FinModel.model_key).subquery())
    rows = (db.query(FinModel.model_key, FinModel.revision, FinModel.saved_at, newest.c.creator_ai, FinModel.author_ai)
            .join(newest, (newest.c.model_key == FinModel.model_key) & (newest.c.revision == FinModel.revision))
            .filter(FinModel.code == code)
            .all())
    items = [
        {"model_key": mk, "revision": rev, "saved_at": saved_at, "creator_ai": creator, "author_ai": author}
        for mk, rev, saved_at, creator, author in rows
    ]
    items.sort(key=lambda item: _series_sort_key(item["model_key"]))
    return items


def _version_mismatch(latest: FinModel | None) -> ApiError:
    current = latest.revision if latest is not None else None
    return ApiError(409, "VERSION_MISMATCH", "読んだあとにモデルが保存し直された。最新の版を読み直して当て直す。",
                    extra={"revision": current})


def _schema_error(message: str) -> dict[str, str]:
    return {"level": "error", "code": "SCHEMA", "message": message}


def _extra_issues(raw: object, code: str, check: ModelCheck) -> list[dict[str, str]]:
    meta = raw.get("meta") if isinstance(raw, dict) else None
    given = meta.get("code") if isinstance(meta, dict) else None
    out = []
    if isinstance(given, str) and (given.upper() + "0" if len(given) == 4 else given.upper()) != code:
        out.append(_schema_error(f"meta.code {given} がパスの銘柄 {code} と違う"))
    if check.model is not None:
        size = len(json.dumps(check.model.doc, separators=(",", ":")))
        if size > MAX_DOC_BYTES:
            out.append(_schema_error(f"文書が {size} バイトある。MCP で送れる {MAX_DOC_BYTES} バイト以下にする（行・論点・basis を減らす）"))
    return out


def _summary(check: ModelCheck) -> dict[str, Any]:
    doc, plan = check.model.doc, check.model.plan
    return {
        "rows": len(doc.get("rows") or []),
        "quarters": len(plan["quarters"]),
        "scenarios": len(doc.get("scenarios") or []),
        "currentFy": doc["horizon"]["currentFy"],
        "valuations": (check.computed or {}).get("valuations") or {},
    }


def _normalize_ai_key(name: object, *, field: str, allow_default: bool = False) -> str:
    if not isinstance(name, str) or not name.isprintable():
        raise ApiError(
            400, "INVALID_PARAM",
            f"{field} は <vendor>/<model> 形式（例: anthropic/claude-opus-4-6, google/gemini-2.5-pro, openai/gpt-5）で指定する。",
        )
    s = name.strip().lower()
    if allow_default and s == DEFAULT_MODEL_KEY:
        return DEFAULT_MODEL_KEY
    if not MODEL_KEY_RE.fullmatch(s):
        raise ApiError(
            400, "INVALID_PARAM",
            f"{field} は <vendor>/<model> 形式（小文字英数字と ._-、例: anthropic/claude-opus-4-6）で指定する。",
        )
    return s


def _author_ai(body: dict) -> str | None:
    if "author_ai" not in body:
        return None
    return _normalize_ai_key(body["author_ai"], field="author_ai")


def _model_key_param(raw: str | None) -> str | None:
    if raw is None:
        return None
    return _normalize_ai_key(raw, field="model_key", allow_default=True)


def _save(db: Session, code: str, raw: object, *, model_key: str, dry_run: bool, base: FinModel | None,
          author_ai: str | None, changes: dict[str, list[str]] | None = None) -> dict[str, Any]:
    check = _check(raw, *_context(db, code, raw))
    doc_json = _dump(check.model.doc) if check.model is not None else None
    issues = [*(issue.to_dict() for issue in check.issues), *_extra_issues(raw, code, check)]
    errors = sum(issue["level"] == "error" for issue in issues)
    if doc_json is None or errors:
        raise ApiError(422, "MODEL_INVALID", f"検証で error が {errors} 件あり、保存していない。issues を全部直して送り直す。",
                       extra={"issues": issues})
    out: dict[str, Any] = {
        "code": code, "model_key": model_key, "dry_run": dry_run, "saved": False, "unchanged": False,
        "revision": None, "saved_at": None, "author_ai": author_ai, "issues": issues, "summary": _summary(check),
    }
    if changes is not None:
        out["changes"] = changes
    doc_hash = hashlib.sha256(doc_json.encode("utf-8")).hexdigest()
    if dry_run:
        return out

    def write() -> tuple[int, datetime, str | None, bool]:
        latest = _latest(db, code, model_key)
        if base is not None and (latest is None or latest.revision != base.revision):
            raise _version_mismatch(latest)
        if latest is not None and latest.doc_hash == doc_hash:
            return latest.revision, latest.saved_at, latest.author_ai, True
        row = FinModel(code=code, model_key=model_key, revision=(latest.revision if latest is not None else 0) + 1,
                       doc_json=doc_json, doc_hash=doc_hash, saved_at=_jst_now(), author_ai=author_ai)
        db.add(row)
        db.flush()
        return row.revision, row.saved_at, row.author_ai, False

    revision, saved_at, saved_author, unchanged = run_sqlite_write(db, write)
    return {**out, "saved": not unchanged, "unchanged": unchanged, "revision": revision, "saved_at": saved_at,
            "author_ai": saved_author}


def _only_keys(body: dict, allowed: frozenset[str]) -> None:
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise ApiError(400, "INVALID_PARAM", f"知らないキー {unknown}。使えるのは {sorted(allowed)}。")


def _dry_run(body: dict) -> bool:
    return _parse_dry_run(body["dry_run"]) if "dry_run" in body else False


def _row_ids(rows: list[Any]) -> list[str]:
    return [row.get("id") if isinstance(row, dict) else None for row in rows]


def _patched(doc: dict[str, Any], body: dict) -> tuple[dict[str, Any], dict[str, list[str]]]:
    rows = list(doc["rows"])
    changes: dict[str, list[str]] = {"replaced": [], "added": [], "deleted": [], "set": []}

    deletes = body.get("delete_rows", [])
    if not isinstance(deletes, list) or not all(isinstance(row_id, str) for row_id in deletes):
        raise ApiError(400, "INVALID_PARAM", "delete_rows は行 id の配列です。")
    for row_id in deletes:
        if row_id not in _row_ids(rows):
            raise ApiError(400, "INVALID_PARAM", f"delete_rows の行 {row_id} は無い。")
        rows.pop(_row_ids(rows).index(row_id))
        changes["deleted"].append(row_id)

    given = body.get("rows", [])
    if not isinstance(given, list):
        raise ApiError(400, "INVALID_PARAM", "rows は行の配列です。")
    for item in given:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ApiError(400, "INVALID_PARAM", "rows の各要素は id を持つ行のオブジェクトです。")
        row = {key: value for key, value in item.items() if key not in _ANCHORS}
        row_id = row["id"]
        anchors = [(key, item[key]) for key in _ANCHORS if key in item]
        if len(anchors) > 1:
            raise ApiError(400, "INVALID_PARAM", f"行 {row_id}: after と before は片方だけ書く。")
        existing = _row_ids(rows)
        at = existing.index(row_id) if row_id in existing else None
        if anchors:
            key, anchor = anchors[0]
            if anchor == row_id or anchor not in existing:
                raise ApiError(400, "INVALID_PARAM", f"行 {row_id}: {key} の行 {anchor} は無い（自分自身も指せない）。")
            if at is not None:
                rows.pop(at)
            spot = _row_ids(rows).index(anchor)
            rows.insert(spot + 1 if key == "after" else spot, row)
        elif at is not None:
            rows[at] = row
        else:
            rows.append(row)
        changes["replaced" if at is not None else "added"].append(row_id)

    updates = body.get("set", {})
    if not isinstance(updates, dict):
        raise ApiError(400, "INVALID_PARAM", f"set は {list(SETTABLE_KEYS)} のうち置き換えるキーのオブジェクトです。")
    unknown = sorted(set(updates) - set(SETTABLE_KEYS))
    if unknown:
        raise ApiError(400, "INVALID_PARAM", f"set で置き換えられないキー {unknown}。行は rows と delete_rows で変える。")
    out = {**doc, "rows": rows}
    for key, value in updates.items():
        if key == "actualOverrides" and value is None:
            out.pop(key, None)
        else:
            out[key] = value
        changes["set"].append(key)
    return out, changes


@router.get("/models", response_model=ModelList, response_model_exclude_unset=True)
def list_models(db: Session = Depends(get_session)):
    first_author = func.max(case((FinModel.revision == 1, FinModel.author_ai))).label("creator_ai")
    newest = (db.query(FinModel.code, FinModel.model_key, func.max(FinModel.revision).label("revision"), first_author)
              .group_by(FinModel.code, FinModel.model_key).subquery())
    rows = (db.query(FinModel.code, FinModel.model_key, FinModel.revision, FinModel.saved_at,
                     newest.c.creator_ai, FinModel.author_ai,
                     func.coalesce(Stock.name, func.json_extract(FinModel.doc_json, "$.meta.companyName")),
                     func.json_extract(FinModel.doc_json, "$.meta.asOfDate"))
            .join(newest, (newest.c.code == FinModel.code)
                  & (newest.c.model_key == FinModel.model_key)
                  & (newest.c.revision == FinModel.revision))
            .outerjoin(Stock, Stock.code == FinModel.code)
            .order_by(FinModel.saved_at.desc(), FinModel.code, FinModel.model_key)
            .all())
    return {"models": [
        {"code": code, "model_key": model_key, "name": name, "as_of_date": as_of_date, "revision": revision,
         "saved_at": saved_at, "creator_ai": creator, "author_ai": author}
        for code, model_key, revision, saved_at, creator, author, name, as_of_date in rows
    ]}


def _summary_actual_quarters(
    actuals: dict[str, Any] | None, check: ModelCheck, *, before_q: str | None = None,
) -> list[dict[str, Any]]:
    plan = check.model.plan if check.model is not None else None
    fy_by_q = {q["id"]: q.get("fy") for q in (plan or {}).get("quarters", [])}
    if actuals and actuals.get("quarters"):
        items = list(actuals["quarters"].items())
        if before_q:
            items = [(qid, qv) for qid, qv in items if qid < before_q]
        items = items[-SUMMARY_ACTUAL_QS:]
        out = []
        for q_id, q_vals in items:
            out.append({
                "id": q_id,
                "fy": fy_by_q.get(q_id),
                "consolidated": q_vals.get("consolidated"),
                "values": {a: q_vals.get(a) for a in PL_ANCHORS},
            })
        return out
    if plan and check.computed:
        qs = [q for q in plan.get("quarters", []) if q.get("isActual") and (not before_q or q["id"] < before_q)]
        qs = qs[-SUMMARY_ACTUAL_QS:]
        comp_q = check.computed.get("quarters") or {}
        return [
            {
                "id": q["id"],
                "fy": q.get("fy"),
                "consolidated": None,
                "values": {a: (comp_q.get(a) or {}).get(q["id"]) for a in PL_ANCHORS},
            }
            for q in qs
        ]
    return []


def _first_forecast_quarter(check: ModelCheck | None) -> str | None:
    plan = check.model.plan if check is not None and check.model is not None else None
    if not plan:
        return None
    for q in plan.get("quarters", []):
        if not q.get("isActual"):
            return q["id"]
    return None


@router.get("/stock/{code}/models", response_model=StockModelSummary, response_model_exclude_unset=True)
def get_stock_models(code: str, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    series = _list_series(db, code5)
    if not series:
        raise ApiError(404, "NOT_FOUND", "この銘柄の財務モデルはありません。")

    newest_series = max(series, key=lambda s: s["saved_at"])
    ref_market = None
    ref_actuals = None
    ref_check = None
    ref_cur_fy = None

    evaluated: list[tuple[dict[str, Any], dict[str, Any], ModelCheck]] = []
    for item in series:
        row = (db.query(FinModel)
               .filter(FinModel.code == code5, FinModel.model_key == item["model_key"],
                       FinModel.revision == item["revision"])
               .one())
        doc = json.loads(row.doc_json)
        market, actuals = _context(db, code5, doc)
        check = _check(doc, market, actuals)
        cur_fy = (doc.get("horizon") or {}).get("currentFy")
        if item["model_key"] == newest_series["model_key"]:
            ref_market, ref_actuals, ref_check, ref_cur_fy = market, actuals, check, cur_fy
        evaluated.append((item, doc, check))

    next_q_id = _first_forecast_quarter(ref_check)
    next_q_actual = None
    if next_q_id and ref_actuals and next_q_id in (ref_actuals.get("quarters") or {}):
        aq = ref_actuals["quarters"][next_q_id]
        next_q_actual = {a: aq.get(a) for a in PL_ANCHORS}

    summary_models: list[dict[str, Any]] = []
    for item, doc, check in evaluated:
        cur_fy = (doc.get("horizon") or {}).get("currentFy")
        ann_map = ((check.computed or {}).get("annuals") or {}).get(cur_fy) or {}
        val_map = ((check.computed or {}).get("valuations") or {}).get(cur_fy) or {}
        comp_q = (check.computed or {}).get("quarters") or {}
        next_q_vals = {a: (comp_q.get(a) or {}).get(next_q_id) for a in PL_ANCHORS} if next_q_id else None
        summary_models.append({
            "model_key": item["model_key"],
            "revision": item["revision"],
            "saved_at": item["saved_at"],
            "creator_ai": item["creator_ai"],
            "author_ai": item["author_ai"],
            "as_of_date": (doc.get("meta") or {}).get("asOfDate"),
            "currentFy": cur_fy,
            "nextQuarter": next_q_vals,
            "annual": {a: ann_map.get(a) for a in PL_ANCHORS},
            "valuation": val_map,
            "errors": sum(1 for i in check.issues if i.level == "error"),
            "warnings": sum(1 for i in check.issues if i.level == "warning"),
        })

    guidance = None
    if ref_actuals and ref_actuals.get("guidance"):
        g = ref_actuals["guidance"]
        if not ref_cur_fy or g.get("fy") == ref_cur_fy:
            guidance = g

    return {
        "code": code5,
        "currentFy": ref_cur_fy,
        "nextQuarterId": next_q_id,
        "nextQuarterActual": next_q_actual,
        "market": ref_market,
        "actualQuarters": _summary_actual_quarters(
            ref_actuals, ref_check, before_q=next_q_id if next_q_actual else None,
        ) if ref_check is not None else [],
        "guidance": guidance,
        "models": summary_models,
    }


@router.get("/stock/{code}/model", response_model=ModelGet, response_model_exclude_unset=True)
def get_model(code: str, model_key: str | None = Query(None), revision: int | None = Query(None, ge=1),
              db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    series = _list_series(db, code5)
    if not series:
        raise ApiError(404, "NOT_FOUND", "この銘柄の財務モデルはありません。")
    key = _model_key_param(model_key)
    if key is None:
        key = max(series, key=lambda s: s["saved_at"])["model_key"]
    revisions = (db.query(FinModel.revision, FinModel.saved_at, FinModel.author_ai)
                 .filter(FinModel.code == code5, FinModel.model_key == key)
                 .order_by(FinModel.revision).all())
    if not revisions:
        raise ApiError(404, "NOT_FOUND", f"モデル {key} はありません。")
    chosen = revision if revision is not None else revisions[-1].revision
    row = (db.query(FinModel)
           .filter(FinModel.code == code5, FinModel.model_key == key, FinModel.revision == chosen)
           .one_or_none())
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"版 {chosen} はありません。")
    doc = json.loads(row.doc_json)
    market, actuals = _context(db, code5, doc)
    check = _check(doc, market, actuals)
    return {
        "code": code5, "model_key": key, "revision": row.revision, "saved_at": row.saved_at,
        "creator_ai": revisions[0].author_ai if revisions[0].revision == 1 else None,
        "author_ai": row.author_ai,
        "revisions": [{"revision": r.revision, "saved_at": r.saved_at, "author_ai": r.author_ai} for r in revisions],
        "series": series,
        "doc": doc,
        "plan": check.model.plan if check.model is not None else None,
        "market": market,
        "actuals": actuals,
        "computed": check.computed,
        "issues": [issue.to_dict() for issue in check.issues],
    }


@router.get("/stock/{code}/model/context", response_model=ModelContext, response_model_exclude_unset=True)
def get_model_context(code: str, as_of: str | None = None,
                      consolidation: Literal["consolidated", "non_consolidated"] = Query(CONSOLIDATED),
                      as_of_date: date | None = None, actual_through: str | None = Query(None, pattern=r"^\d{4}-[1-4]Q$"),
                      bs: bool = False, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    cut = _parse_as_of(as_of)
    found = model_context(db, code5, consolidation=consolidation, as_of=cut, as_of_date=as_of_date,
                          actual_through=actual_through, with_bs=bs)
    market, actuals = none_when_nothing_known(found)
    out = {"code": code5, "as_of": cut.isoformat() if cut is not None else None, "consolidation": consolidation,
           "market": market, "actuals": actuals}
    if bs:
        out["bs"] = found["bs"]
    return out


@router.put("/stock/{code}/model", response_model=ModelSaved, response_model_exclude_unset=True)
def put_model(code: str, payload: dict | None = Body(None), db: Session = Depends(get_session),
              _: None = Depends(forbid_proxied_write)):
    code5 = _parse_code(code)
    body = _require_object(payload)
    _only_keys(body, PUT_KEYS)
    if "doc" not in body:
        raise ApiError(400, "INVALID_PARAM", "doc（モデル文書）が要ります。")
    author = _author_ai(body)
    key = author if author is not None else DEFAULT_MODEL_KEY
    return _save(db, code5, body["doc"], model_key=key, dry_run=_dry_run(body), base=None, author_ai=author)


@router.patch("/stock/{code}/model", response_model=ModelSaved, response_model_exclude_unset=True)
def patch_model(code: str, payload: dict | None = Body(None), db: Session = Depends(get_session),
                _: None = Depends(forbid_proxied_write)):
    code5 = _parse_code(code)
    body = _require_object(payload)
    _only_keys(body, PATCH_KEYS)
    expected = body.get("revision")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)):
        raise ApiError(400, "INVALID_PARAM", "revision は整数の版です。")
    author = _author_ai(body)
    explicit_key = _model_key_param(body["model_key"]) if "model_key" in body else None
    if explicit_key is not None and author is not None and explicit_key != author:
        raise ApiError(400, "INVALID_PARAM", f"model_key ({explicit_key}) と author_ai ({author}) が一致しない。")
    key = explicit_key or author
    if key is None:
        series = _list_series(db, code5)
        if not series:
            raise ApiError(404, "NOT_FOUND", "この銘柄の財務モデルはありません。先に PUT で丸ごと保存する。")
        if len(series) > 1:
            names = ", ".join(s["model_key"] for s in series)
            raise ApiError(400, "INVALID_PARAM", f"複数のモデル系列（{names}）があるため author_ai または model_key で対象を指定する。")
        key = series[0]["model_key"]
    latest = _latest(db, code5, key)
    if latest is None:
        raise ApiError(404, "NOT_FOUND", f"モデル {key} はありません。先に PUT で丸ごと保存する。")
    if expected is not None and expected != latest.revision:
        raise _version_mismatch(latest)
    doc, changes = _patched(json.loads(latest.doc_json), body)
    return _save(db, code5, doc, model_key=key, dry_run=_dry_run(body), base=latest, author_ai=author, changes=changes)
