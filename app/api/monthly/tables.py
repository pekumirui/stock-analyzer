from collections import defaultdict
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy import and_, exists, func, select
from sqlalchemy.orm import Session

from ...db import get_session, monthly_list_version, run_sqlite_write
from ...models import Stock, MonthlyIssuer, MonthlyTable, MonthlyElement, MonthlyValue
from ...monthly import list_cache
from ...monthly.past_values import value_by
from ...monthly.publications import assumed_months, latest_visible_publications, month_readable_by
from ...monthly.tree import (
    MONTHLY_TREES, assign_tree_rows, auto_tree_payload, build_auto_tree, monthly_display_years,
    tree_payload,
)
from ...monthly.ingest import MetricKind, SeriesKind, monthly_element_label
from ...point_in_time import parse_as_of
from ..chart import PublicationMark
from ..shape import Shape, one_of
from . import _common
from ._common import (
    _DEFAULT_INDUSTRY, _element_unit, _get_table, _latest_yoy_by_kind, _new_flags, _parse_as_of,
    _parse_code, _parse_industry, _parse_year, _public_get_cache, _require_any_monthly_table,
    _require_object, _require_stock, _table_not_found, forbid_proxied_write,
)

router = APIRouter()


class MonthlyIndustry(Shape):
    code: str
    industry: str


class MonthlyTableListItem(Shape):
    code: str
    name: str | None
    years: list[int]
    market: str | None
    sector33: str | None
    industry: str
    last_ingested_at: str | None
    is_new: bool
    ingested_today: bool
    all_store_yoy: float | None
    existing_store_yoy: float | None
    latest_publication: PublicationMark | None


class MonthlyRowLabel(Shape):
    display: str
    group: str
    metric_kind: MetricKind
    series_kind: SeriesKind | None
    country: str
    segment: str
    time_axis: Literal["", "単月"]
    channel: str
    scope: str
    metric: str
    breakdown: str
    breakdown_depth: int


class MonthlyRowTree(Shape):
    path: list[str]
    leaf: str
    metric: str | None
    order: int | None = None
    unknown_metric: bool | None = None
    has_scope_or_channel: bool | None = None


class MonthlyTableRow(Shape):
    element: str
    unit: one_of(MonthlyElement.unit)
    label: MonthlyRowLabel
    values: dict[str, float | None]
    tree: MonthlyRowTree | None = None


class MonthlyTreeNode(Shape):
    name: str
    heading: bool
    part: bool
    elements: list[str]
    children: list["MonthlyTreeNode"]


class MonthlyTableYear(Shape):
    code: str
    year: int
    elements: list[MonthlyTableRow]
    tree: list[MonthlyTreeNode]
    tree_metrics: list[str]
    tree_metric_parent: dict[str, str] | None = None
    tree_auto: bool | None = None
    assumed_months: list[int] | None = None


class MonthlyTableYears(Shape):
    code: str
    years: list[int]


@router.put("/tables/{code}/industry", response_model=MonthlyIndustry, response_model_exclude_unset=True)
def put_industry(code: str, payload: dict | None = Body(None),
                 db: Session = Depends(get_session),
                 _: None = Depends(forbid_proxied_write)):
    code = _parse_code(code)
    industry = _parse_industry(_require_object(payload).get("industry"))
    _require_stock(db, code)
    _require_any_monthly_table(db, code)

    def _write() -> None:
        row = db.get(MonthlyIssuer, code)
        if row is None:
            db.add(MonthlyIssuer(code=code, industry=industry))
        else:
            row.industry = industry

    run_sqlite_write(db, _write)
    return {"code": code, "industry": industry}


def clear_list_tables_cache() -> None:
    list_cache.clear()


def list_tables_payload(
    db: Session, only_code: str | None = None, *, as_of: datetime | None = None,
) -> list[dict]:
    if as_of is not None:
        rows = _build_tables(db, only_code, as_of=as_of)
    elif only_code is None:
        rows = _cached_tables(db)
    else:
        cached = _cached_tables(db, store=False)
        if cached is not None:
            rows = [row for row in cached if row["code"] == only_code]
        else:
            rows = _build_tables(db, only_code)
    _attach_latest_publications(db, rows, as_of=as_of)
    return rows


def _attach_latest_publications(db: Session, rows: list[dict], *, as_of: datetime | None = None) -> None:
    pubs = latest_visible_publications(db, [row["code"] for row in rows], as_of=as_of)
    for row in rows:
        row["latest_publication"] = pubs.get(row["code"])


def _cached_tables(db: Session, *, store: bool = True) -> list[dict] | None:
    version = monthly_list_version(db)
    today = _common._jst_today()
    hit = list_cache.get(version, today)
    if hit is not None:
        return hit
    if not store:
        return None
    payload = _build_tables(db, None)
    list_cache.put(version, today, payload)
    return payload


def _table_has_value_by(as_of: datetime, assumed: list[tuple[str, int, int]]):
    return exists().where(MonthlyValue.code == MonthlyTable.code,
                          MonthlyValue.year == MonthlyTable.year,
                          month_readable_by(as_of, assumed))


def _build_tables(db: Session, only_code: str | None, *, as_of: datetime | None = None) -> list[dict]:
    q = (db.query(
             MonthlyTable.code, MonthlyTable.year,
             Stock.name, Stock.market, Stock.sector33)
         .outerjoin(Stock, Stock.code == MonthlyTable.code))
    if only_code is not None:
        q = q.filter(MonthlyTable.code == only_code)
    assumed = []
    if as_of is not None:
        assumed = assumed_months(db, as_of, None if only_code is None else [only_code])
        q = q.filter(_table_has_value_by(as_of, assumed))
    rows = q.order_by(MonthlyTable.code, MonthlyTable.year).all()
    by_code: dict[str, dict] = {}
    for code, year, name, market, sector33 in rows:
        item = by_code.get(code)
        if item is None:
            item = {
                "code": code,
                "name": name,
                "years": [],
                "market": market,
                "sector33": sector33,
            }
            by_code[code] = item
        item["years"].append(year)

    codes = list(by_code)
    issuers: dict[str, MonthlyIssuer] = {}
    elems_by: dict[str, list[Any]] = defaultdict(list)
    vals_by: dict[str, list[Any]] = defaultdict(list)
    if codes:
        issuers = {
            r.code: r for r in db.query(MonthlyIssuer).filter(MonthlyIssuer.code.in_(codes))
        }
        for e in db.execute(select(
                MonthlyElement.code, MonthlyElement.year, MonthlyElement.element,
                MonthlyElement.unit, MonthlyElement.sort_order)
                .where(MonthlyElement.code.in_(codes),
                       MonthlyElement.unit == "yoy_index")):
            elems_by[e.code].append(e)
        elem = MonthlyElement
        last = (select(MonthlyValue.code, MonthlyValue.year, MonthlyValue.element,
                       func.max(MonthlyValue.month).label("month"))
                .join(elem, and_(elem.code == MonthlyValue.code,
                                 elem.year == MonthlyValue.year,
                                 elem.element == MonthlyValue.element))
                .where(MonthlyValue.code.in_(codes),
                       elem.unit == "yoy_index")
                .group_by(MonthlyValue.code, MonthlyValue.year, MonthlyValue.element))
        if as_of is not None:
            last = last.where(month_readable_by(as_of, assumed))
        last = last.subquery()
        for v in db.execute(select(
                MonthlyValue.code, MonthlyValue.year, MonthlyValue.element,
                MonthlyValue.month, value_by(as_of))
                .join(last, and_(last.c.code == MonthlyValue.code,
                                 last.c.year == MonthlyValue.year,
                                 last.c.element == MonthlyValue.element,
                                 last.c.month == MonthlyValue.month))):
            vals_by[v.code].append(v)

    out = []
    for code, item in by_code.items():
        issuer = issuers.get(code)
        last_at = issuer.last_ingested_at if issuer is not None else None
        if as_of is not None and last_at is not None and parse_as_of(last_at) > as_of:
            last_at = None
        is_new, ingested_today = _new_flags(last_at, as_of=as_of)
        elems = elems_by.get(code, [])
        vals = vals_by.get(code, [])
        item["industry"] = issuer.industry if issuer is not None else _DEFAULT_INDUSTRY
        item["last_ingested_at"] = last_at.isoformat() if last_at is not None else None
        item["is_new"] = is_new
        item["ingested_today"] = ingested_today
        yoy = _latest_yoy_by_kind(elems, vals)
        item["all_store_yoy"] = yoy.get("all_store")
        item["existing_store_yoy"] = yoy.get("existing")
        out.append(item)
    return out


@router.get("/tables", response_model=list[MonthlyTableListItem], response_model_exclude_unset=True)
def list_tables(code: str | None = Query(None),
                as_of: str | None = Query(None),
                db: Session = Depends(get_session),
                _: None = Depends(_public_get_cache)):
    only_code = None if code is None else _parse_code(code)
    return list_tables_payload(db, only_code, as_of=_parse_as_of(as_of))


def _calendar_month_values(stored: dict[str, float]) -> dict[str, float | None]:
    return {str(m): stored.get(str(m)) for m in range(1, 13)}


def _auto_tree_years(db: Session, code: str, year_i: int, current: list[tuple[str, str]],
                     *, as_of: datetime | None = None,
                     assumed: list[tuple[str, int, int]] | None = None) -> dict[int, list[tuple[str, str]]]:
    years = db.query(MonthlyTable.year).filter(MonthlyTable.code == code)
    if as_of is not None:
        years = years.filter(_table_has_value_by(as_of, assumed or []))
    all_years = [y for (y,) in years.all()]
    want = set(monthly_display_years(all_years)) - {year_i}
    out: dict[int, list[tuple[str, str]]] = {year_i: current}
    if not want:
        return out
    values = db.query(MonthlyValue.year, MonthlyValue.element).filter(
        MonthlyValue.code == code, MonthlyValue.year.in_(want))
    if as_of is not None:
        values = values.filter(month_readable_by(as_of, assumed))
    with_values = set(values.distinct().all())
    for e in (db.query(MonthlyElement)
              .filter(MonthlyElement.code == code, MonthlyElement.year.in_(want))
              .order_by(MonthlyElement.year, MonthlyElement.sort_order)
              .all()):
        if (e.year, e.element) in with_values:
            out.setdefault(e.year, []).append((e.element, _element_unit(e)))
    return out


def table_year_payload(db: Session, code: str, year_i: int, *, as_of: datetime | None = None) -> dict:
    _get_table(db, code, year_i)
    elems = (db.query(MonthlyElement)
             .filter(MonthlyElement.code == code, MonthlyElement.year == year_i)
             .order_by(MonthlyElement.sort_order)
             .all())
    vals_q = (db.query(MonthlyValue.element, MonthlyValue.month, value_by(as_of))
              .filter(MonthlyValue.code == code, MonthlyValue.year == year_i))
    assumed = []
    if as_of is not None:
        assumed = assumed_months(db, as_of, [code])
        vals_q = vals_q.filter(month_readable_by(as_of, assumed))
    vals = vals_q.all()
    if as_of is not None and not vals:
        raise _table_not_found()
    by_el: dict[str, dict[str, float]] = defaultdict(dict)
    for v in vals:
        by_el[v.element][str(v.month)] = v.value
    shown = [e for e in elems if e.element in by_el]
    names = [e.element for e in shown]
    if code in MONTHLY_TREES:
        tree_rows = assign_tree_rows(code, names)
        tree_out = tree_payload(code, names) or {}
    else:
        auto = build_auto_tree(code, _auto_tree_years(
            db, code, year_i, [(e.element, _element_unit(e)) for e in shown], as_of=as_of, assumed=assumed))
        tree_rows = {n: auto.rows[n] for n in names}
        tree_out = auto_tree_payload(auto, names)
    out_elements = []
    for e in shown:
        row = {
            "element": e.element,
            "unit": _element_unit(e),
            "label": monthly_element_label(e.element, _element_unit(e), code),
            "values": _calendar_month_values(by_el[e.element]),
        }
        if e.element in tree_rows:
            row["tree"] = tree_rows[e.element]
        out_elements.append(row)
    out = {"code": code, "year": year_i, "elements": out_elements}
    months = sorted({m for c, y, m in assumed if y == year_i and any(str(m) in v for v in by_el.values())})
    if months:
        out["assumed_months"] = months
    out.update(tree_out)
    return out


@router.get("/tables/{code}/{year}", response_model=MonthlyTableYear, response_model_exclude_unset=True)
def get_table(code: str, year: str, as_of: str | None = Query(None),
              db: Session = Depends(get_session),
              _: None = Depends(_public_get_cache)):
    code = _parse_code(code)
    year_i = _parse_year(year)
    return table_year_payload(db, code, year_i, as_of=_parse_as_of(as_of))


def list_years_payload(db: Session, code: str) -> dict:
    years = [y for (y,) in (db.query(MonthlyTable.year)
                            .filter(MonthlyTable.code == code)
                            .order_by(MonthlyTable.year)
                            .all())]
    return {"code": code, "years": years}


@router.get("/tables/{code}", response_model=MonthlyTableYears, response_model_exclude_unset=True)
def list_years(code: str, db: Session = Depends(get_session),
               _: None = Depends(_public_get_cache)):
    code = _parse_code(code)
    return list_years_payload(db, code)
