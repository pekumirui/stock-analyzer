from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_session
from ..edinet.facilities import facilities
from ..models import Stock
from .monthly._common import ApiError, _parse_code
from .shape import Shape

router = APIRouter()


class FacilityCell(Shape):
    text: str
    colspan: int
    rowspan: int


class FacilityText(Shape):
    kind: Literal["text"]
    text: str


class FacilityTable(Shape):
    kind: Literal["table"]
    rows: list[list[FacilityCell]]


class FacilitySection(Shape):
    key: Literal["major", "plan"]
    title: str
    blocks: list[FacilityText | FacilityTable] | None


class StockFacilities(Shape):
    code: str
    status: Literal["ok", "zip_missing", "no_annual_report"]
    doc_id: str | None
    period_end: str | None
    submitted_at: str | None
    sections: list[FacilitySection]


@router.get("/stock/{code}/facilities", response_model=StockFacilities, response_model_exclude_unset=True)
def stock_facilities(code: str, db: Session = Depends(get_session)):
    code5 = _parse_code(code)
    if db.get(Stock, code5) is None:
        raise ApiError(404, "NOT_FOUND", "銘柄がありません。")
    return facilities(db, code5)
