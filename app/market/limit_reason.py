from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, ValidationError

from app.fin_model.document import IsoDate, Text, _Part, shape_issues
from app.fin_model.issues import Issue

MAX_SUMMARY_CHARS = 200
MAX_SOURCE_TITLE_CHARS = 200
MAX_NOTE_CHARS = 400
MAX_URL_CHARS = 1000
MAX_SOURCES = 10

Summary = Annotated[Text, Field(max_length=MAX_SUMMARY_CHARS)]
SourceTitle = Annotated[Text, Field(max_length=MAX_SOURCE_TITLE_CHARS)]
Note = Annotated[Text, Field(max_length=MAX_NOTE_CHARS)]
SourceUrl = Annotated[
    str,
    Field(pattern=r"^(?:https?://\S+|/api/stock/pdf/[0-9A-Za-z_-]+)$", max_length=MAX_URL_CHARS),
]


class LimitSource(_Part):
    title: SourceTitle
    url: SourceUrl
    date: IsoDate | None = None
    note: Note | None = None


class LimitReasonDoc(_Part):
    reason: Summary
    sources: list[LimitSource] = Field(default_factory=list, max_length=MAX_SOURCES)


def parse_limit_reason(raw: object) -> tuple[dict[str, Any] | None, list[Issue]]:
    try:
        doc = LimitReasonDoc.model_validate(raw)
    except ValidationError as exc:
        return None, shape_issues(raw, exc, LimitReasonDoc)
    return doc.model_dump(mode="json", by_alias=True, exclude_none=True), []
