from collections import defaultdict
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from ...db import get_session, run_sqlite_write
from ...models import Statement
from ...monthly.ingest import (
    MonthlyIngestError, map_pdf_columns, parse_as_of, serialize_column_mapping,
)
from ...monthly.past_values import Unkept, revised_by
from ...monthly.publications import Pub, PublicationError, parse_publication, record_written, value_months
from ...monthly.store import record_element_source
from ..shape import Shape
from ._common import (
    ApiError, _canonical_element, _ensure_element, _ingest_error, _parse_code, _parse_dry_run,
    _parse_ingest_rows, _parse_month, _parse_months, _parse_only_months, _require_object,
    _require_stock, _touch_monthly_issuer, _upsert_value, _year_alias, change_from_body, forbid_proxied_write,
)

router = APIRouter()


class MonthlyIngestColumn(Shape):
    month: int
    year: int


class MonthlyIngestUpdated(Shape):
    year: int
    element: str
    months: list[int]


class MonthlyIngestResult(Shape):
    code: str
    fy_end_month: int
    layout: Literal["calendar", "fiscal", "partial"]
    as_of: str
    mapping: dict[str, int] | list[MonthlyIngestColumn]
    updated: list[MonthlyIngestUpdated]
    dry_run: bool | None = None

INGEST_VIAS = frozenset({"api", "ir_html", "ir_json", "ir_xls"})
_YOY_NAME_MARKS = ("(前年比)", "（前年比）", "前年比")


def _exclude_name(raw: Any, code: str, year: int, as_of: date) -> str:
    unit = "yoy_index" if isinstance(raw, str) and any(mark in raw for mark in _YOY_NAME_MARKS) else "number"
    return _year_alias(code, _canonical_element(raw, unit, code, as_of=as_of), unit, year)


def _parse_month_publications(raw: Any) -> dict[tuple[int, int], Pub]:
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise ApiError(400, "INVALID_PARAM", "month_publications は {year, month, publication} の配列です。")
    out: dict[tuple[int, int], Pub] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ApiError(
                400, "INVALID_PARAM", "month_publications の各要素は {year, month, publication} です。",
            )
        year = item.get("year")
        if isinstance(year, bool) or not isinstance(year, int) or year < 1000 or year > 9999:
            raise ApiError(400, "INVALID_PARAM", "month_publications の year は西暦4桁です。")
        month = _parse_month(item.get("month"))
        try:
            pub = parse_publication(item.get("publication"))
        except PublicationError as exc:
            raise ApiError(400, "INVALID_PARAM", exc.message) from exc
        if pub.confidence != "exact":
            raise ApiError(400, "INVALID_PARAM", "month_publications は exact だけです。")
        key = (year, month)
        if key in out:
            raise ApiError(400, "INVALID_PARAM", "month_publications の月が重複しています。")
        out[key] = pub
    return out


def _parse_exclude_cells(raw: Any, code: str, as_of: date) -> frozenset[tuple[int, int, str]]:
    if raw is None:
        return frozenset()
    if not isinstance(raw, list):
        raise ApiError(400, "INVALID_PARAM", "exclude_cells は {year, month, element} の配列です。")
    found: set[tuple[int, int, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ApiError(400, "INVALID_PARAM", "exclude_cells の各要素は {year, month, element} です。")
        year = item.get("year")
        if isinstance(year, bool) or not isinstance(year, int) or year < 1000 or year > 9999:
            raise ApiError(400, "INVALID_PARAM", "exclude_cells の year は西暦4桁です。")
        found.add((
            year,
            _parse_month(item.get("month")),
            _exclude_name(item.get("element"), code, year, as_of),
        ))
    return frozenset(found)


@router.post("/tables/{code}/ingest", response_model=MonthlyIngestResult, response_model_exclude_unset=True)
def ingest_monthly(code: str, payload: dict | None = Body(None),
                   db: Session = Depends(get_session),
                   _: None = Depends(forbid_proxied_write)):
    code = _parse_code(code)
    body = _require_object(payload)
    _require_stock(db, code)
    months = _parse_months(body.get("months"))
    try:
        as_of = parse_as_of(body.get("as_of"))
    except MonthlyIngestError as exc:
        raise _ingest_error(exc) from exc
    dry_run = _parse_dry_run(body["dry_run"]) if "dry_run" in body else False
    only_months = _parse_only_months(body["only_months"]) if "only_months" in body else None
    via = body.get("via", "api")
    if not isinstance(via, str) or via not in INGEST_VIAS:
        raise ApiError(400, "INVALID_PARAM", f"via は {' / '.join(sorted(INGEST_VIAS))} です。")
    try:
        publication = parse_publication(body["publication"]) if "publication" in body else parse_publication(None)
    except PublicationError as exc:
        raise ApiError(400, "INVALID_PARAM", exc.message) from exc
    month_pubs = _parse_month_publications(body.get("month_publications"))
    rows = _parse_ingest_rows(body.get("rows"), months, code, as_of=as_of)
    excluded = _parse_exclude_cells(body.get("exclude_cells"), code, as_of)
    value_cols = [col for _e, _f, _u, values, _s in rows for col, v in values.items() if v is not None]
    if not value_cols:
        raise ApiError(400, "INVALID_PARAM", "値の入った列がありません。列の暦年は値のある右端の列から決めます。")
    fy_end_rows = [
        (disclosed, fy_end)
        for disclosed, fy_end in (
            db.query(Statement.disclosed_date, Statement.fiscal_year_end)
            .filter(Statement.code == code, Statement.fiscal_year_end.isnot(None))
            .all()
        )
    ]
    try:
        fy_end_month, layout, mapping = map_pdf_columns(
            months, fy_end_rows, as_of, last_value_col=max(value_cols),
        )
    except MonthlyIngestError as exc:
        raise _ingest_error(exc) from exc

    updated: list[dict] = []
    changed = False
    stated = change_from_body(body)
    change = revised_by(publication) if stated is Unkept.NOT_STATED else stated
    posted = [(element, unit) for element, _force, unit, _values, _sources in rows]

    def _apply() -> None:
        nonlocal updated, changed
        updated = []
        changed = False
        before = value_months(db, code)
        for element, force, unit, values_by_col, sources in rows:
            by_year: dict[int, list[int]] = defaultdict(list)
            names: dict[int, str] = {}
            for col, (month, year_i) in enumerate(mapping):
                if col not in values_by_col:
                    continue
                if only_months is not None and (year_i, month) not in only_months:
                    continue
                name = names.setdefault(year_i, _year_alias(code, element, unit, year_i))
                if (year_i, month, name) in excluded:
                    continue
                if not dry_run:
                    if year_i not in by_year:
                        _ensure_element(db, code, year_i, name, force, unit, posted=posted)
                        for label, label_unit in sources:
                            record_element_source(db, code, year_i, label, label_unit, name, via)
                    if _upsert_value(db, code, year_i, name, month, values_by_col[col], change):
                        changed = True
                by_year[year_i].append(month)
            for year_i in sorted(by_year):
                updated.append({"year": year_i, "element": names[year_i], "months": by_year[year_i]})
        if not dry_run:
            newest_month, newest_year = mapping[max(value_cols)]
            record_written(
                db, code, before, publication, (newest_year, newest_month), month_pubs or None,
            )
            if changed:
                _touch_monthly_issuer(db, code)

    try:
        if dry_run:
            _apply()
            db.rollback()
        else:
            run_sqlite_write(db, _apply)
    except MonthlyIngestError as exc:
        db.rollback()
        raise _ingest_error(exc) from exc

    out = {
        "code": code,
        "fy_end_month": fy_end_month,
        "layout": layout,
        "as_of": as_of.isoformat(),
        "mapping": serialize_column_mapping(mapping),
        "updated": updated,
    }
    if dry_run:
        out["dry_run"] = True
    return out
