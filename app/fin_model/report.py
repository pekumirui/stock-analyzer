from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from app.fin_model.document import IsoDate, Text, _Part, shape_issues
from app.fin_model.issues import Issue

MAX_CLAIM_CHARS = 200
MAX_REASON_CHARS = 1000
MAX_SECTION_CHARS = 8000
MAX_POINTS = 10
MAX_REJECTED = 20
MAX_URL_CHARS = 1000
MAX_SOURCES = 20

Claim = Annotated[Text, Field(max_length=MAX_CLAIM_CHARS)]
Reason = Annotated[Text, Field(max_length=MAX_REASON_CHARS)]
Markdown = Annotated[Text, Field(max_length=MAX_SECTION_CHARS)]
Url = Annotated[str, Field(pattern=r"^https?://\S+$", max_length=MAX_URL_CHARS)]


class Point(_Part):
    claim: Claim
    evidence: Reason


class Rejected(_Part):
    side: Literal["bull", "bear"]
    claim: Claim
    reason: Reason


class Sections(_Part):
    summary: Markdown = Field(title="0 要約")
    business: Markdown = Field(title="1 事業の概要")
    recent_results: Markdown = Field(title="2 直近の決算")
    growth: Markdown = Field(title="3 成長の論点")
    financials: Markdown = Field(title="4 財務の質・株主還元・バリュエーション")
    debate: Markdown = Field(title="5 検証で変わった点・決着していない争点・主要リスク")
    outlook: Markdown = Field(title="6 総合判断と次の決算で見る KPI")


class WebSource(_Part):
    title: Claim
    url: Url
    date: IsoDate | None = None
    note: Reason | None = None


class Report(_Part):
    schema_version: Literal["1.0"]
    stance: Literal["bullish", "neutral", "cautious"]
    stance_reason: Reason
    bull_survived: list[Point] = Field(max_length=MAX_POINTS)
    bear_survived: list[Point] = Field(max_length=MAX_POINTS)
    rejected: list[Rejected] = Field(max_length=MAX_REJECTED)
    sections: Sections
    sources: list[WebSource] = Field(default_factory=list, max_length=MAX_SOURCES)


SECTION_TITLES = {field.alias: field.title for field in Sections.model_fields.values()}


def parse_report(raw: object) -> tuple[dict[str, Any] | None, list[Issue]]:
    try:
        report = Report.model_validate(raw)
    except ValidationError as exc:
        return None, shape_issues(raw, exc, Report)
    return report.model_dump(mode="json", by_alias=True, exclude_none=True), []
