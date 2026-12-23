import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from ..db import insert_absent
from ..models import MonthlyElement, MonthlyElementSource, MonthlyValue
from . import past_values
from .ingest import MonthlyIngestError


_JST = ZoneInfo("Asia/Tokyo")
SOURCE_VIAS = frozenset({"api", "doc", "ir_html", "ir_json", "ir_xls", "legacy"})


def record_element_source(
    db, code: str, year: int, source_label: str, unit: str, element: str, via: str,
) -> None:
    if via not in SOURCE_VIAS:
        raise ValueError(f"unknown via: {via!r}")
    now = datetime.now(_JST).replace(tzinfo=None)
    row = db.get(MonthlyElementSource, (code, year, source_label, unit))
    if row is None:
        insert_absent(db, MonthlyElementSource, {
            "code": code, "year": year, "source_label": source_label, "unit": unit,
            "element": element, "via": via, "first_seen_at": now, "last_seen_at": now,
        })
        db.flush()
        row = db.get(MonthlyElementSource, (code, year, source_label, unit))
    if row is not None:
        row.element = element
        row.last_seen_at = now
    db.flush()


def _move_element_sources(db, code: str, year: int, old: str, new: str) -> None:
    (db.query(MonthlyElementSource)
     .filter_by(code=code, year=year, element=old)
     .update({MonthlyElementSource.element: new}, synchronize_session="fetch"))


def _norm_element_name(element: str) -> str:
    s = unicodedata.normalize("NFKC", element)
    return re.sub(r"\s+", "", s)


def remap_monthly_elements(db, code: str, year: int, mapping: dict[str, str]) -> None:
    if not mapping:
        return
    olds = list(mapping)
    elems = (db.query(MonthlyElement)
             .filter(MonthlyElement.code == code, MonthlyElement.year == year,
                     MonthlyElement.element.in_(olds))
             .all())
    vals = (db.query(MonthlyValue)
            .filter(MonthlyValue.code == code, MonthlyValue.year == year,
                    MonthlyValue.element.in_(olds))
            .all())
    sources = (db.query(MonthlyElementSource)
               .filter(MonthlyElementSource.code == code, MonthlyElementSource.year == year,
                       MonthlyElementSource.element.in_(olds))
               .all())
    elem_rows = [(mapping[e.element], e.sort_order, e.unit) for e in elems]
    val_rows = [(mapping[v.element], v.month, v.value) for v in vals]
    for v in vals:
        db.delete(v)
    for e in elems:
        db.delete(e)
    db.flush()
    for element, sort_order, unit in elem_rows:
        db.add(MonthlyElement(
            code=code, year=year, element=element, sort_order=sort_order, unit=unit,
        ))
    for element, month, value in val_rows:
        db.add(MonthlyValue(
            code=code, year=year, element=element, month=month, value=value,
        ))
    past_values.move(db, code, year, mapping)
    for src in sources:
        src.element = mapping[src.element]
    db.flush()


def rename_monthly_element(
    db, code: str, year: int, old: str, new: str, *, strict: bool = False,
) -> None:
    if old == new:
        return
    src = db.get(MonthlyElement, (code, year, old))
    dst = db.get(MonthlyElement, (code, year, new))
    if src is None:
        return
    if dst is not None:
        merge_monthly_element_into(db, src, dst, strict=strict)
        return
    db.add(MonthlyElement(
        code=code, year=year, element=new,
        sort_order=src.sort_order, unit=src.unit,
    ))
    db.flush()
    for v in list(db.query(MonthlyValue).filter_by(code=code, year=year, element=old)):
        db.add(MonthlyValue(
            code=code, year=year, element=new, month=v.month, value=v.value,
        ))
        db.delete(v)
    past_values.move(db, code, year, {old: new})
    _move_element_sources(db, code, year, old, new)
    db.delete(src)
    db.flush()


def delete_monthly_element(db, code: str, year: int, element: str) -> None:
    src = db.get(MonthlyElement, (code, year, element))
    if src is None:
        return
    for v in list(db.query(MonthlyValue).filter_by(code=code, year=year, element=element)):
        db.delete(v)
    past_values.drop(db, code, year, element)
    (db.query(MonthlyElementSource)
     .filter_by(code=code, year=year, element=element)
     .delete(synchronize_session="fetch"))
    db.delete(src)
    db.flush()


def merge_monthly_element_into(
    db, src: MonthlyElement, dst: MonthlyElement, *, strict: bool = False,
) -> list[dict]:
    if src is dst or (
        src.code == dst.code and src.year == dst.year and src.element == dst.element
    ):
        return []
    src_vals = list(db.query(MonthlyValue).filter_by(
        code=src.code, year=src.year, element=src.element,
    ))
    conflicts: list[dict] = []
    for v in src_vals:
        existing = db.get(MonthlyValue, (dst.code, dst.year, dst.element, v.month))
        if existing is not None and float(existing.value) != float(v.value):
            conflicts.append({
                "code": src.code,
                "year": src.year,
                "month": v.month,
                "canonical": dst.element,
                "dropped_from": src.element,
                "kept": float(existing.value),
                "dropped": float(v.value),
            })
    if strict and conflicts:
        raise MonthlyIngestError(
            409, "FOLD_CONFLICT",
            "折りたたみ先と値が食い違っています。セルを直してから再試行してください。",
            extra={"conflicts": conflicts},
        )
    for v in src_vals:
        existing = db.get(MonthlyValue, (dst.code, dst.year, dst.element, v.month))
        if existing is None:
            db.add(MonthlyValue(
                code=dst.code, year=dst.year, element=dst.element,
                month=v.month, value=v.value,
            ))
        else:
            past_values.drop(db, src.code, src.year, src.element, v.month)
        db.delete(v)
    past_values.move(db, src.code, src.year, {src.element: dst.element})
    _move_element_sources(db, src.code, src.year, src.element, dst.element)
    db.delete(src)
    db.flush()
    return conflicts
