from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_session
from ..holders import ACTIVITY_MAX, activity_feed, holder_page, parse_edinet, search_holders, today_jst
from ..response_cache import ResponseCache
from .monthly._common import ApiError
from .shape import Shape

router = APIRouter()


class HolderHit(Shape):
    edinet_code: str
    name: str


class HolderSearch(Shape):
    q: str
    results: list[HolderHit]


class HoldingMove(Shape):
    kind: Literal["below", "new", "buy", "sell"]
    edinet_code: str | None
    holder_name: str | None
    code: str | None
    issuer_name: str | None
    market: str | None
    sector33: str | None
    obligation_date: str | None
    file_date: str | None
    holding_ratio: float | None
    holding_ratio_prev: float | None
    shares_held: int | None


class HolderActivity(Shape):
    items: list[HoldingMove]
    file_date: str | None
    q: str
    has_more: bool


class HoldingPoint(Shape):
    date: str | None
    shares: int | None
    ratio: float | None
    file_date: str | None


class Holding(Shape):
    code: str | None
    name: str | None
    market: str | None
    sector33: str | None
    shares_held: int | None
    holding_ratio: float | None
    holding_ratio_prev: float | None
    obligation_date: str | None
    file_date: str | None
    purpose: str | None
    price: float | None
    price_date: str | None
    market_value: float | None
    avg_cost: float | None
    unrealized: float | None
    history: list[HoldingPoint]


class HolderPage(Shape):
    edinet_code: str
    name: str
    holdings: list[Holding]
    activity: list[HoldingMove]


@router.get("/holders/search", response_model=HolderSearch, response_model_exclude_unset=True)
def holders_search(q: str = "", db: Session = Depends(get_session)):
    return search_holders(db, q)


@router.get("/holders/activity", response_model=HolderActivity, response_model_exclude_unset=True)
def holders_activity(
    limit: int = Query(80, ge=1, le=ACTIVITY_MAX),
    offset: int = Query(0, ge=0),
    file_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    q: str = "",
    db: Session = Depends(get_session),
):
    day = date.fromisoformat(file_date) if file_date else None
    return activity_feed(db, limit=limit, offset=offset, file_date=day, q=q)


_page_cache = ResponseCache(max_entries=16)


@router.get("/holders/{edinet}", response_model=HolderPage, response_model_exclude_unset=True)
def holders_page(
    request: Request,
    edinet: str,
    today: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    db: Session = Depends(get_session),
):
    code = parse_edinet(edinet)
    if code is None:
        raise ApiError(400, "INVALID_PARAM", "edinet は E と数字 5 桁です。")
    day = date.fromisoformat(today) if today else today_jst()

    def build() -> bytes:
        data = holder_page(db, code, today=day)
        if data is None:
            raise ApiError(404, "NOT_FOUND", "保有者がありません。")
        return JSONResponse(data).body

    return _page_cache.response(request, (code, day), build)
