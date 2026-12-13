from __future__ import annotations

import hashlib
import json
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
SETTABLE_KEYS = ("meta", "horizon", "theses", "plAnchors", "actualOverrides", "scenarios")
PUT_KEYS = frozenset({"doc", "dry_run", "author_ai"})
PATCH_KEYS = frozenset({"revision", "rows", "delete_rows", "set", "dry_run", "author_ai"})
_ANCHORS = ("after", "before")


class ModelIssue(Shape):
    model_config = ConfigDict(extra="allow")
    level: Literal["error", "warning"]
    code: str
    message: str


class ModelListItem(Shape):
    code: str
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


class ModelGet(Shape):
    code: str
    revision: int
    saved_at: datetime
    creator_ai: str | None
    author_ai: str | None
    revisions: list[ModelRevision]
    doc: dict[str, Any]
    plan: dict[str, Any] | None
    market: dict[str, Any] | None
    actuals: dict[str, Any] | None
    computed: dict[str, Any] | None
    issues: list[ModelIssue]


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


def _latest(db: Session, code: str) -> FinModel | None:
    return db.query(FinModel).filter(FinModel.code == code).order_by(FinModel.revision.desc()).first()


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


def _author_ai(body: dict) -> str | None:
    if "author_ai" not in body:
        return None
    name = body["author_ai"]
    if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 120:
        raise ApiError(400, "INVALID_PARAM", "author_ai はこの版を作った AI 名を 1〜120 字の 1 行で指定する。分からなければ省く。")
    return name.strip()


def _save(db: Session, code: str, raw: object, *, dry_run: bool, base: FinModel | None, author_ai: str | None,
          changes: dict[str, list[str]] | None = None) -> dict[str, Any]:
    check = _check(raw, *_context(db, code, raw))
    doc_json = _dump(check.model.doc) if check.model is not None else None
    issues = [*(issue.to_dict() for issue in check.issues), *_extra_issues(raw, code, check)]
    errors = sum(issue["level"] == "error" for issue in issues)
    if doc_json is None or errors:
        raise ApiError(422, "MODEL_INVALID", f"検証で error が {errors} 件あり、保存していない。issues を全部直して送り直す。",
                       extra={"issues": issues})
    out: dict[str, Any] = {
        "code": code, "dry_run": dry_run, "saved": False, "unchanged": False, "revision": None, "saved_at": None,
        "author_ai": author_ai, "issues": issues, "summary": _summary(check),
    }
    if changes is not None:
        out["changes"] = changes
    doc_hash = hashlib.sha256(doc_json.encode("utf-8")).hexdigest()
    if dry_run:
        return out

    def write() -> tuple[int, datetime, str | None, bool]:
        latest = _latest(db, code)
        if base is not None and (latest is None or latest.revision != base.revision):
            raise _version_mismatch(latest)
        if latest is not None and latest.doc_hash == doc_hash:
            return latest.revision, latest.saved_at, latest.author_ai, True
        row = FinModel(code=code, revision=(latest.revision if latest is not None else 0) + 1,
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
    newest = (db.query(FinModel.code, func.max(FinModel.revision).label("revision"), first_author)
              .group_by(FinModel.code).subquery())
    rows = (db.query(FinModel.code, FinModel.revision, FinModel.saved_at, newest.c.creator_ai, FinModel.author_ai,
                     func.coalesce(Stock.name, func.json_extract(FinModel.doc_json, "$.meta.companyName")),
                     func.json_extract(FinModel.doc_json, "$.meta.asOfDate"))
            .join(newest, (newest.c.code == FinModel.code) & (newest.c.revision == FinModel.revision))
            .outerjoin(Stock, Stock.code == FinModel.code)
            .order_by(FinModel.saved_at.desc(), FinModel.code)
            .all())
    return {"models": [
        {"code": code, "name": name, "as_of_date": as_of_date, "revision": revision, "saved_at": saved_at,
         "creator_ai": creator, "author_ai": author}
        for code, revision, saved_at, creator, author, name, as_of_date in rows
    ]}


@router.get("/stock/{code}/model", response_model=ModelGet, response_model_exclude_unset=True)
def get_model(code: str, revision: int | None = Query(None, ge=1), db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    revisions = (db.query(FinModel.revision, FinModel.saved_at, FinModel.author_ai)
                 .filter(FinModel.code == code5).order_by(FinModel.revision).all())
    if not revisions:
        raise ApiError(404, "NOT_FOUND", "この銘柄の財務モデルはありません。")
    chosen = revision if revision is not None else revisions[-1].revision
    row = db.query(FinModel).filter(FinModel.code == code5, FinModel.revision == chosen).one_or_none()
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"版 {chosen} はありません。")
    doc = json.loads(row.doc_json)
    market, actuals = _context(db, code5, doc)
    check = _check(doc, market, actuals)
    return {
        "code": code5, "revision": row.revision, "saved_at": row.saved_at,
        "creator_ai": revisions[0].author_ai if revisions[0].revision == 1 else None,
        "author_ai": row.author_ai,
        "revisions": [{"revision": r.revision, "saved_at": r.saved_at, "author_ai": r.author_ai} for r in revisions],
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
    return _save(db, code5, body["doc"], dry_run=_dry_run(body), base=None, author_ai=_author_ai(body))


@router.patch("/stock/{code}/model", response_model=ModelSaved, response_model_exclude_unset=True)
def patch_model(code: str, payload: dict | None = Body(None), db: Session = Depends(get_session),
                _: None = Depends(forbid_proxied_write)):
    code5 = _parse_code(code)
    body = _require_object(payload)
    _only_keys(body, PATCH_KEYS)
    expected = body.get("revision")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)):
        raise ApiError(400, "INVALID_PARAM", "revision は整数の版です。")
    latest = _latest(db, code5)
    if latest is None:
        raise ApiError(404, "NOT_FOUND", "この銘柄の財務モデルはありません。先に PUT で丸ごと保存する。")
    if expected is not None and expected != latest.revision:
        raise _version_mismatch(latest)
    doc, changes = _patched(json.loads(latest.doc_json), body)
    return _save(db, code5, doc, dry_run=_dry_run(body), base=latest, author_ai=_author_ai(body), changes=changes)
