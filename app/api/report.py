from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session, run_sqlite_write
from ..fin_model.report import SECTION_TITLES, parse_report
from ..models import FinModel, FinModelReport
from .model import _author_ai, _dry_run, _dump, _model_key_param, _only_keys
from .monthly._common import ApiError, _jst_now, _parse_code, _require_object, forbid_proxied_write
from .shape import Shape

router = APIRouter()

POST_KEYS = frozenset({"model_key", "model_revision", "doc", "dry_run", "author_ai", "author_version"})
PATCH_KEYS = frozenset({"id", "sections", "set", "model_key", "model_revision", "dry_run", "author_ai", "author_version"})
SETTABLE_KEYS = ("stance", "stanceReason", "bullSurvived", "bearSurvived", "rejected", "sources")


class ReportListItem(Shape):
    id: int
    model_key: str
    model_revision: int
    author_ai: str
    saved_at: datetime
    stance: Literal["bullish", "neutral", "cautious"]
    stance_reason: str


class ReportList(Shape):
    code: str
    reports: list[ReportListItem]


class ReportGet(Shape):
    id: int
    code: str
    model_key: str
    model_revision: int
    author_ai: str
    saved_at: datetime
    doc: dict[str, Any]
    section_titles: dict[str, str]


class ReportChanges(Shape):
    sections: list[str]
    set: list[str]


class ReportSaved(Shape):
    code: str
    model_key: str | None
    model_revision: int | None
    dry_run: bool
    saved: bool
    unchanged: bool
    id: int | None
    saved_at: datetime | None
    author_ai: str
    changes: ReportChanges | None = None


class ReportDeleted(Shape):
    id: int
    code: str
    model_key: str
    model_revision: int
    author_ai: str
    saved_at: datetime
    deleted: bool


def _model_revision(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ApiError(400, "INVALID_PARAM", "model_revision はレポートを付ける財務モデルの版（1 以上の整数）です。")
    return raw


def _require_model(db: Session, code: str, model_key: str, revision: int) -> None:
    found = (db.query(FinModel.id)
             .filter(FinModel.code == code, FinModel.model_key == model_key, FinModel.revision == revision)
             .first())
    if found is None:
        raise ApiError(404, "NOT_FOUND", f"財務モデル {model_key} の版 {revision} はありません。model_list・model_get で系列と版を確かめる。")


@router.get("/stock/{code}/reports", response_model=ReportList, response_model_exclude_unset=True)
def list_reports(code: str, model_key: str | None = Query(None), model_revision: int | None = Query(None, ge=1),
                 db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    query = (db.query(FinModelReport.id, FinModelReport.model_key, FinModelReport.model_revision,
                      FinModelReport.author_ai, FinModelReport.saved_at,
                      func.json_extract(FinModelReport.doc_json, "$.stance"),
                      func.json_extract(FinModelReport.doc_json, "$.stanceReason"))
             .filter(FinModelReport.code == code5))
    key = _model_key_param(model_key)
    if key is not None:
        query = query.filter(FinModelReport.model_key == key)
    if model_revision is not None:
        query = query.filter(FinModelReport.model_revision == model_revision)
    rows = query.order_by(FinModelReport.saved_at.desc(), FinModelReport.id.desc()).all()
    return {"code": code5, "reports": [
        {"id": rid, "model_key": mk, "model_revision": rev, "author_ai": author, "saved_at": saved_at,
         "stance": stance, "stance_reason": reason}
        for rid, mk, rev, author, saved_at, stance, reason in rows
    ]}


def _require_report(db: Session, code5: str, report_id: int) -> FinModelReport:
    row = db.get(FinModelReport, report_id)
    if row is None or row.code != code5:
        raise ApiError(404, "NOT_FOUND", f"レポート {report_id} はこの銘柄にありません。")
    return row


@router.get("/stock/{code}/reports/{report_id}", response_model=ReportGet, response_model_exclude_unset=True)
def get_report(code: str, report_id: int, db: Session = Depends(get_session)):
    row = _require_report(db, _parse_code(code), report_id)
    return {"id": row.id, "code": row.code, "model_key": row.model_key, "model_revision": row.model_revision,
            "author_ai": row.author_ai, "saved_at": row.saved_at, "doc": json.loads(row.doc_json),
            "section_titles": SECTION_TITLES}


def _report_id(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ApiError(400, "INVALID_PARAM", "id は元にするレポートの id（1 以上の整数）です。")
    return raw


def _apply_patch(base_doc: dict[str, Any], body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]]]:
    changes: dict[str, list[str]] = {"sections": [], "set": []}
    out = dict(base_doc)
    sections_patch = body.get("sections")
    if sections_patch is not None:
        if not isinstance(sections_patch, dict):
            raise ApiError(400, "INVALID_PARAM", f"sections は {list(SECTION_TITLES)} のうち置き換える節のオブジェクトです。")
        unknown = sorted(set(sections_patch) - set(SECTION_TITLES))
        if unknown:
            raise ApiError(400, "INVALID_PARAM", f"sections に無い節 {unknown}。使える節: {list(SECTION_TITLES)}")
        merged_sections = dict(base_doc.get("sections") or {})
        for key, value in sections_patch.items():
            merged_sections[key] = value
            changes["sections"].append(key)
        out["sections"] = merged_sections
    updates = body.get("set")
    if updates is not None:
        if not isinstance(updates, dict):
            raise ApiError(400, "INVALID_PARAM", f"set は {list(SETTABLE_KEYS)} のうち置き換えるキーのオブジェクトです。")
        unknown = sorted(set(updates) - set(SETTABLE_KEYS))
        if unknown:
            raise ApiError(400, "INVALID_PARAM", f"set で置き換えられないキー {unknown}。節は sections で変える。")
        for key, value in updates.items():
            out[key] = value
            changes["set"].append(key)
    return out, changes


def _save_report(
    db: Session, code5: str, model_key: str | None, revision: int | None, raw_doc: object, *,
    author, dry_run: bool, changes: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    if model_key is not None and revision is not None:
        _require_model(db, code5, model_key, revision)
    doc, issues = parse_report(raw_doc)
    if doc is None:
        raise ApiError(422, "REPORT_INVALID", f"検証で error が {len(issues)} 件あり、保存していない。issues を全部直して送り直す。",
                       extra={"issues": [issue.to_dict() for issue in issues]})
    doc_json = _dump(doc)
    doc_hash = hashlib.sha256(doc_json.encode("utf-8")).hexdigest()
    out: dict[str, Any] = {"code": code5, "model_key": model_key, "model_revision": revision, "dry_run": dry_run,
                           "saved": False, "unchanged": False, "id": None, "saved_at": None, "author_ai": author.label}
    if changes is not None:
        out["changes"] = changes
    if dry_run:
        return out

    def write() -> tuple[int, datetime, bool]:
        latest = (db.query(FinModelReport)
                  .filter(FinModelReport.code == code5, FinModelReport.model_key == model_key,
                          FinModelReport.model_revision == revision, FinModelReport.author_ai == author.label)
                  .order_by(FinModelReport.id.desc()).first())
        if latest is not None and latest.doc_hash == doc_hash:
            return latest.id, latest.saved_at, True
        row = FinModelReport(code=code5, model_key=model_key, model_revision=revision,
                             ai_vendor=author.vendor, ai_model=author.model, ai_version=author.version,
                             author_ai=author.label, doc_json=doc_json, doc_hash=doc_hash, saved_at=_jst_now())
        db.add(row)
        db.flush()
        return row.id, row.saved_at, False

    report_id, saved_at, unchanged = run_sqlite_write(db, write)
    return {**out, "saved": not unchanged, "unchanged": unchanged, "id": report_id, "saved_at": saved_at}


@router.post("/stock/{code}/reports", response_model=ReportSaved, response_model_exclude_unset=True)
def post_report(code: str, payload: dict | None = Body(None), db: Session = Depends(get_session),
                _: None = Depends(forbid_proxied_write)):
    code5 = _parse_code(code)
    body = _require_object(payload)
    _only_keys(body, POST_KEYS)
    if "doc" not in body:
        raise ApiError(400, "INVALID_PARAM", "doc（レポート文書）が要ります。")
    author = _author_ai(body)
    dry_run = _dry_run(body)
    if dry_run and not {"model_key", "model_revision"} & set(body):
        return _save_report(db, code5, None, None, body["doc"], author=author, dry_run=True)
    model_key = _model_key_param(body.get("model_key"))
    if model_key is None:
        raise ApiError(400, "INVALID_PARAM", "model_key にレポートを付ける財務モデルの系列を指定する。")
    revision = _model_revision(body.get("model_revision"))
    return _save_report(db, code5, model_key, revision, body["doc"], author=author, dry_run=dry_run)


@router.patch("/stock/{code}/reports", response_model=ReportSaved, response_model_exclude_unset=True)
def patch_report(code: str, payload: dict | None = Body(None), db: Session = Depends(get_session),
                 _: None = Depends(forbid_proxied_write)):
    code5 = _parse_code(code)
    body = _require_object(payload)
    _only_keys(body, PATCH_KEYS)
    base_id = _report_id(body.get("id"))
    if not any(key in body for key in ("sections", "set", "model_key", "model_revision")):
        raise ApiError(400, "INVALID_PARAM", "sections・set・model_key・model_revision のどれかを渡す。")
    author = _author_ai(body)
    dry_run = _dry_run(body)
    base = _require_report(db, code5, base_id)
    model_key = _model_key_param(body.get("model_key")) if "model_key" in body else base.model_key
    if model_key is None:
        raise ApiError(400, "INVALID_PARAM", "model_key にレポートを付ける財務モデルの系列を指定する。")
    revision = _model_revision(body.get("model_revision")) if "model_revision" in body else base.model_revision
    merged, changes = _apply_patch(json.loads(base.doc_json), body)
    return _save_report(db, code5, model_key, revision, merged, author=author, dry_run=dry_run, changes=changes)


@router.delete("/stock/{code}/reports/{report_id}", response_model=ReportDeleted, response_model_exclude_unset=True)
def delete_report(code: str, report_id: int, db: Session = Depends(get_session),
                  _: None = Depends(forbid_proxied_write)):
    code5 = _parse_code(code)

    def write() -> dict[str, Any]:
        row = _require_report(db, code5, report_id)
        out = {"id": row.id, "code": row.code, "model_key": row.model_key, "model_revision": row.model_revision,
               "author_ai": row.author_ai, "saved_at": row.saved_at, "deleted": True}
        db.delete(row)
        db.flush()
        return out

    return run_sqlite_write(db, write)
