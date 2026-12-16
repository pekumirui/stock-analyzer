from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import stats
from ..db import get_session
from ..point_in_time import JST
from .monthly._common import ApiError
from .shape import Shape

router = APIRouter()

Freq = Literal["daily", "monthly", "quarterly", "annual"]


class StatsChange(Shape):
    value: float
    unit: str
    published: bool


class StatsRelease(Shape):
    label: str
    value: float | None
    published: date


class StatsPoint(Shape):
    period: date
    value: float
    badge: str | None
    published: date
    first: StatsRelease | None
    change: StatsChange | None
    yoy: StatsChange | None


class StatsRow(Shape):
    id: str
    label: str
    name: str
    group: str
    depth: int
    unit: str
    digits: int
    freq: Freq
    point: StatsPoint | None


class StatsRevision(Shape):
    label: str | None
    period: date
    before: float | None
    after: float | None
    since: str | None


class StatsNews(Shape):
    kind: Literal["release", "scheduled"]
    date: date
    series_id: str
    label: str
    freq: Freq
    unit: str
    digits: int
    period: date
    release: str | None
    at: datetime | None
    point: StatsPoint | None
    revisions: list[StatsRevision]


class StatsList(Shape):
    rows: list[StatsRow]
    news: list[StatsNews]


class StatsPart(Shape):
    id: str
    label: str
    point: StatsPoint | None


class StatsChartLine(Shape):
    id: str
    label: str
    points: list[tuple[date, float]]
    provisional: list[date]


class StatsBreakdown(Shape):
    title: str
    period: date
    badge: str | None
    rows: list[StatsPart]


class StatsRevisionRow(Shape):
    period: date
    first: StatsRelease
    latest: StatsRelease
    diff: float | None
    count: int


class StatsNext(Shape):
    at: datetime
    release: str
    period: date


class StatsPage(Shape):
    id: str
    label: str
    name: str
    group: str
    source: str
    unit: str
    digits: int
    freq: Freq
    next: StatsNext | None
    latest: StatsPoint | None
    parts: list[StatsPart]
    chart: list[StatsChartLine]
    breakdowns: list[StatsBreakdown]
    revisions: list[StatsRevisionRow]
    recent: list[StatsPoint]


def _now() -> datetime:
    return datetime.now(JST).replace(tzinfo=None)


@router.get("/stats", response_model=StatsList, response_model_exclude_unset=True)
def stats_list_api(db: Session = Depends(get_session)):
    return StatsList.model_validate(stats.stats_list(db, _now()), from_attributes=True)


@router.get("/stats/{series_id}", response_model=StatsPage, response_model_exclude_unset=True)
def stats_page_api(series_id: str, db: Session = Depends(get_session)):
    try:
        found = stats.page(db, series_id, _now())
    except ValueError:
        raise ApiError(404, "NOT_FOUND", "統計の系列がありません。") from None
    return StatsPage.model_validate(found, from_attributes=True)
