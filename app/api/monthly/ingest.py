from collections import defaultdict

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from ...db import get_session, run_sqlite_write
from ...models import Statement
from ...monthly.ingest import (
    MonthlyIngestError, is_html_ingest_held, map_pdf_columns, parse_as_of,
    serialize_column_mapping,
)
from ...monthly.publications import PublicationError, parse_publication, record_written, value_months
from ...monthly.store import record_element_source
from ._common import (
    ApiError, _ensure_element, _ingest_error, _parse_code, _parse_dry_run, _parse_ingest_rows,
    _parse_months, _parse_only_months, _require_object, _require_stock, _touch_monthly_issuer,
    _upsert_value, _year_alias, forbid_proxied_monthly_write,
)

router = APIRouter()

INGEST_VIAS = frozenset({"api", "ir_html", "ir_json", "ir_xls"})


@router.post("/tables/{code}/ingest")
def ingest_monthly(code: str, payload: dict | None = Body(None),
                   db: Session = Depends(get_session),
                   _: None = Depends(forbid_proxied_monthly_write)):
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
    rows = _parse_ingest_rows(body.get("rows"), months, code, as_of=as_of)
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
                if via == "ir_html" and is_html_ingest_held(code, year_i, month, name):
                    continue
                if not dry_run:
                    if year_i not in by_year:
                        _ensure_element(db, code, year_i, name, force, unit, posted=posted)
                        for label, label_unit in sources:
                            record_element_source(db, code, year_i, label, label_unit, name, via)
                    if _upsert_value(db, code, year_i, name, month, values_by_col[col]):
                        changed = True
                by_year[year_i].append(month)
            for year_i in sorted(by_year):
                updated.append({"year": year_i, "element": names[year_i], "months": by_year[year_i]})
        if not dry_run:
            newest_month, newest_year = mapping[max(value_cols)]
            record_written(db, code, before, publication, (newest_year, newest_month))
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
