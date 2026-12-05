from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import MaterialMonthly, MaterialTradeCountry
from ..supply.material_stats import TRADE_SOURCE
from ..supply.chain import country_payload, monthly_payload, supply_companies, supply_graph
from .shape import Shape


router = APIRouter()


class Material(Shape):
    id: str
    name: str
    kind: Literal["raw", "mid", "prod", "recycled"]
    note: str | None


class SupplyGraph(Shape):
    materials: list[Material]
    flows: list[tuple[str, str]]
    returns: list[tuple[str, str]]


class SupplySource(Shape):
    title: str
    url: str | None
    checked: str


class SupplyCompany(Shape):
    id: str
    name: str
    code: str | None
    status: Literal["listed", "private", "foreign"]
    parent_id: str | None
    owners: list[tuple[str, int | float]]
    note: str | None
    source: str | None


class SupplyMake(Shape):
    company: str
    material: str
    source: str | None


class SupplyCapacity(Shape):
    id: str
    materials: list[str]
    label: str
    unit: str
    as_of: str
    source: str
    url: str | None
    note: str | None
    rows: list[tuple[str, int | float]]


class SupplyTrade(Shape):
    seller: str
    buyer: str
    source: str | None


class SupplyCompanies(Shape):
    sources: dict[str, SupplySource]
    companies: list[SupplyCompany]
    makes: list[SupplyMake]
    capacities: list[SupplyCapacity]
    trade: list[SupplyTrade]


class MaterialSeries(Shape):
    metric: str
    unit: str
    sources: list[str]
    points: list[tuple[str, float, int]]


class MaterialMonthlySeries(Shape):
    material_id: str
    series: list[MaterialSeries]


class TradeCountry(Shape):
    code: str
    name: str
    value: float
    share: float


class MaterialCountries(Shape):
    material_id: str
    flow: Literal["import", "export"]
    unit: str | None
    from_: str | None = Field(alias="from")
    to: str | None
    sokuho: bool
    total: float
    countries: list[TradeCountry]


@router.get("/supply/graph", response_model=SupplyGraph, response_model_exclude_unset=True)
def supply_graph_api():
    return supply_graph()


@router.get("/supply/companies", response_model=SupplyCompanies, response_model_exclude_unset=True)
def supply_companies_api():
    return supply_companies()


@router.get("/supply/monthly/{material_id}", response_model=MaterialMonthlySeries, response_model_exclude_unset=True)
def supply_monthly_api(material_id: str, db: Session = Depends(get_session)):
    if material_id not in {m["id"] for m in supply_graph()["materials"]}:
        raise HTTPException(404, "unknown material")
    rows = db.query(MaterialMonthly).filter(MaterialMonthly.material_id == material_id).all()
    return monthly_payload(rows, material_id, _trade_months(db))


@router.get("/supply/countries/{material_id}", response_model=MaterialCountries, response_model_exclude_unset=True)
def supply_countries_api(material_id: str, flow: str = "import", db: Session = Depends(get_session)):
    if material_id not in {m["id"] for m in supply_graph()["materials"]}:
        raise HTTPException(404, "unknown material")
    if flow not in ("import", "export"):
        raise HTTPException(400, "flow must be import or export")
    rows = (db.query(MaterialTradeCountry)
            .filter(MaterialTradeCountry.material_id == material_id, MaterialTradeCountry.flow == flow).all())
    return country_payload(rows, material_id, flow)


def _trade_months(db: Session) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for metric, month, rev in (db.query(MaterialMonthly.metric, MaterialMonthly.month,
                                        func.min(MaterialMonthly.revision))
                               .filter(MaterialMonthly.source == TRADE_SOURCE)
                               .group_by(MaterialMonthly.metric, MaterialMonthly.month)):
        out.setdefault(metric, {})[month] = rev
    return out
