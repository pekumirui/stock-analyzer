from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic.alias_generators import to_camel

from app.fin_model.formula import FUNCTIONS
from app.fin_model.issues import SCHEMA, UNKNOWN_PERIOD, UNKNOWN_ROW, Issue, error

MAX_ROWS = 1000
MAX_PERIODS = 40
MAX_FORMULA_CHARS = 2000
DEFAULT_TOLERANCE = 1.0

_CODE = r"^[0-9][0-9A-Z]{3}[0-9]?$"
_ROW_ID = r"^[a-z][a-z0-9_]*$"
_PERIOD_ID = r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,19}$"
_ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"

RowKind = Literal["input", "formula", "subtotal", "total", "check"]


class _Part(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, alias_generator=to_camel, frozen=True)


class Source(_Part):
    title: str
    date: str | None = None
    url: str | None = None


class Meta(_Part):
    code: str = Field(pattern=_CODE)
    company_name: str
    market: str
    fiscal_year_end_month: int = Field(ge=1, le=12)
    as_of_date: str = Field(pattern=_ISO_DATE)
    current_price: float
    shares_issued: float
    treasury_shares: float
    currency: Literal["JPY", "USD"]
    amount_unit: Literal["million"]
    sources: list[Source]

    @field_validator("as_of_date")
    @classmethod
    def _real_date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value


class Period(_Part):
    id: str = Field(pattern=_PERIOD_ID)
    label: str
    type: Literal["actual", "forecast"]
    is_guidance: bool | None = None


class Section(_Part):
    id: str = Field(min_length=1)
    label: str
    tab: Literal["summary", "drivers", "statements", "dcf"]
    order: float


class Slider(_Part):
    min: float
    max: float
    step: float = Field(gt=0)
    featured: bool | None = None


class Row(_Part):
    id: str = Field(pattern=_ROW_ID)
    label: str
    section_id: str
    parent_id: str | None = None
    kind: RowKind
    unit: Literal["jpy_m", "jpy", "pct", "days", "count", "ratio"]
    is_scalar: bool | None = None
    values: dict[str, float | None] | None = None
    scalar_value: float | None = None
    formula: str | None = Field(default=None, max_length=MAX_FORMULA_CHARS)
    apply_formula_to_actuals: bool | None = None
    allow_null: bool | None = None
    tolerance: float | None = Field(default=None, ge=0)
    slider: Slider | None = None
    note: str | None = None


class Scenario(_Part):
    id: str = Field(min_length=1)
    label: str
    description: str | None = None
    overrides: dict[str, Any]


class KpiCard(_Part):
    label: str
    row_id: str
    period_id: str | None = None
    compare_to: Literal["currentPrice", "prevPeriod"] | None = None


class ChartSeries(_Part):
    row_id: str
    label: str | None = None
    chart_type: Literal["bar", "line"]
    y_axis: Literal["left", "right"]


class Chart(_Part):
    id: str = Field(min_length=1)
    title: str
    type: Literal["bar_line", "stacked_bar", "line"]
    period_ids: list[str]
    series: list[ChartSeries]


class SensitivityParam(_Part):
    row_id: str
    label: str
    values: list[float] = Field(min_length=1)


class Sensitivity(_Part):
    title: str
    target_row_id: str
    row_param: SensitivityParam
    col_param: SensitivityParam


class Document(_Part):
    schema_version: Literal["1.0"]
    meta: Meta
    periods: list[Period] = Field(min_length=1, max_length=MAX_PERIODS)
    sections: list[Section]
    rows: list[Row] = Field(max_length=MAX_ROWS)
    scenarios: list[Scenario]
    kpi_cards: list[KpiCard]
    charts: list[Chart]
    sensitivity: Sensitivity | None = None


def parse_document(raw: object) -> tuple[Document | None, list[Issue]]:
    try:
        document = Document.model_validate(raw)
    except ValidationError as exc:
        return None, [_shape_issue(raw, item) for item in exc.errors(include_url=False, include_input=False)]
    return document, _reference_issues(document)


def to_json(document: Document) -> dict[str, Any]:
    return document.model_dump(mode="json", by_alias=True, exclude_unset=True)


def _shape_issue(raw: object, item: Mapping[str, Any]) -> Issue:
    loc = item["loc"]
    path = ".".join(str(part) for part in loc) or "(文書全体)"
    row_id = None
    if len(loc) >= 2 and loc[0] == "rows" and isinstance(loc[1], int):
        rows = raw.get("rows") if isinstance(raw, Mapping) else None
        row = rows[loc[1]] if isinstance(rows, list) and loc[1] < len(rows) else None
        candidate = row.get("id") if isinstance(row, Mapping) else None
        row_id = candidate if isinstance(candidate, str) else None
    return error(SCHEMA, f"{path}: {item['msg']}", row_id)


def finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def clean_overrides(
    overrides: object, scalar_by_row: Mapping[str, bool], period_ids: frozenset[str] | set[str], where: str,
) -> tuple[dict[str, Any], list[Issue]]:
    if not isinstance(overrides, Mapping):
        return {}, [error(SCHEMA, f"{where}: overrides は {{行 id: 値}} の形で書く")]
    clean: dict[str, Any] = {}
    issues: list[Issue] = []
    for row_id, value in overrides.items():
        if row_id not in scalar_by_row:
            issues.append(error(UNKNOWN_ROW, f"{where}: 上書き先の行 {row_id} は無い", row_id if isinstance(row_id, str) else None))
        elif scalar_by_row[row_id]:
            number = finite_number(value)
            if number is not None:
                clean[row_id] = number
            else:
                issues.append(error(SCHEMA, f"{where}: scalar 行 {row_id} の上書きは有限な数値 1 つで書く", row_id))
        elif not isinstance(value, Mapping):
            issues.append(error(SCHEMA, f"{where}: 期間行 {row_id} の上書きは {{期 id: 数値}} の形で書く", row_id))
        else:
            cells = {}
            for period_id, given in value.items():
                number = finite_number(given)
                if period_id not in period_ids:
                    issues.append(error(UNKNOWN_PERIOD, f"{where}: 行 {row_id} の上書き先の期 {period_id} は無い", row_id,
                                        period_id if isinstance(period_id, str) else None))
                elif number is not None:
                    cells[period_id] = number
                else:
                    issues.append(error(SCHEMA, f"{where}: {row_id}@{period_id} の上書きは有限な数値で書く", row_id, period_id))
            clean[row_id] = cells
    return clean, issues


def _duplicates(ids: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in ids:
        if item in seen and item not in out:
            out.append(item)
        seen.add(item)
    return out


def _reference_issues(document: Document) -> list[Issue]:
    issues: list[Issue] = []
    period_ids = {p.id for p in document.periods}
    section_ids = {s.id for s in document.sections}
    rows = {}
    for row in document.rows:
        rows.setdefault(row.id, row)

    for period_id in _duplicates([p.id for p in document.periods]):
        issues.append(error(SCHEMA, f"periods: 期 id {period_id} が重複している", period_id=period_id))
    forecast_seen = False
    for period in document.periods:
        if period.type == "forecast":
            forecast_seen = True
        elif forecast_seen:
            issues.append(error(SCHEMA, f"periods: actual の期 {period.id} が forecast の期より後ろにある。actual を先に並べる",
                                period_id=period.id))
    if not forecast_seen:
        issues.append(error(SCHEMA, "periods: forecast の期が 1 つも無い"))

    for section_id in _duplicates([s.id for s in document.sections]):
        issues.append(error(SCHEMA, f"sections: id {section_id} が重複している"))

    for row_id in _duplicates([r.id for r in document.rows]):
        issues.append(error(SCHEMA, f"rows: 行 id {row_id} が重複している", row_id))
    for row in document.rows:
        issues += _row_issues(row, rows, section_ids, period_ids)
    issues += _parent_loops(rows)

    scalar_by_row = {row_id: bool(row.is_scalar) for row_id, row in rows.items()}
    for scenario_id in _duplicates([s.id for s in document.scenarios]):
        issues.append(error(SCHEMA, f"scenarios: id {scenario_id} が重複している").in_scenario(scenario_id))
    for scenario in document.scenarios:
        _, found = clean_overrides(scenario.overrides, scalar_by_row, period_ids, f"scenario {scenario.id}")
        issues += [issue.in_scenario(scenario.id) for issue in found]

    def need_row(where: str, row_id: str) -> None:
        if row_id not in rows:
            issues.append(error(UNKNOWN_ROW, f"{where}: 行 {row_id} は無い", row_id))

    def need_period(where: str, period_id: str) -> None:
        if period_id not in period_ids:
            issues.append(error(UNKNOWN_PERIOD, f"{where}: 期 {period_id} は無い", period_id=period_id))

    for i, card in enumerate(document.kpi_cards):
        where = f"kpiCards[{i}]（{card.label}）"
        need_row(where, card.row_id)
        row = rows.get(card.row_id)
        if row is not None and row.is_scalar and card.period_id is not None:
            issues.append(error(SCHEMA, f"{where}: scalar 行 {row.id} を指すカードに periodId は書けない", row.id))
        elif row is not None and not row.is_scalar and card.period_id is None:
            issues.append(error(SCHEMA, f"{where}: 期間行 {row.id} を指すカードには periodId が要る", row.id))
        elif card.period_id is not None:
            need_period(where, card.period_id)
    for chart_id in _duplicates([c.id for c in document.charts]):
        issues.append(error(SCHEMA, f"charts: id {chart_id} が重複している"))
    for chart in document.charts:
        for period_id in chart.period_ids:
            need_period(f"chart {chart.id}", period_id)
        for series in chart.series:
            need_row(f"chart {chart.id}", series.row_id)
    if document.sensitivity is not None:
        need_row("sensitivity.targetRowId", document.sensitivity.target_row_id)
        for name, param in (("rowParam", document.sensitivity.row_param), ("colParam", document.sensitivity.col_param)):
            need_row(f"sensitivity.{name}", param.row_id)
            row = rows.get(param.row_id)
            if row is not None and not row.is_scalar:
                issues.append(error(SCHEMA, f"sensitivity.{name}: 行 {row.id} は scalar 行でない", row.id))
    return issues


def _parent_loops(rows: Mapping[str, Row]) -> list[Issue]:
    issues = []
    finished: set[str] = set()
    for start in rows:
        position: dict[str, int] = {}
        current: str | None = start
        while current in rows and current not in finished and current not in position:
            position[current] = len(position)
            current = rows[current].parent_id
        loop = list(position)[position[current]:] if current in position else []
        for i, row_id in enumerate(loop if len(loop) > 1 else []):
            route = " → ".join([*loop[i:], *loop[:i], row_id])
            issues.append(error(SCHEMA, f"行 {row_id}: parentId をたどると自分に戻る（{route}）", row_id))
        finished.update(position)
    return issues


def _row_issues(row: Row, rows: Mapping[str, Row], section_ids: set[str], period_ids: set[str]) -> list[Issue]:
    issues = []

    def schema(message: str) -> None:
        issues.append(error(SCHEMA, f"行 {row.id}: {message}", row.id))

    if row.id in FUNCTIONS:
        schema("関数と同じ名前は行 id に使えない")
    if row.section_id not in section_ids:
        schema(f"sectionId {row.section_id} の section は無い")
    if row.parent_id is not None:
        parent = rows.get(row.parent_id)
        if parent is None:
            schema(f"parentId {row.parent_id} は無い行")
        elif parent.id == row.id:
            schema("parentId に自分自身は書けない")
        elif parent.section_id != row.section_id:
            schema(f"parentId {row.parent_id} は別の section（{parent.section_id}）の行")
    if row.is_scalar and row.values is not None:
        schema("scalar 行は values を持てない。scalarValue だけを書く")
    if not row.is_scalar and row.scalar_value is not None:
        schema("期間行は scalarValue を持てない。values だけを書く")
    if row.kind == "input" and row.formula is not None:
        schema("input 行は formula を持てない")
    if row.kind != "input" and row.formula is None:
        schema(f"{row.kind} 行には formula が要る")
    if row.allow_null is not None and row.kind == "input":
        schema("allowNull は数式を持つ行にだけ書ける")
    if row.tolerance is not None and row.kind != "check":
        schema("tolerance は check 行にだけ書ける")
    if row.slider is not None and row.slider.min >= row.slider.max:
        schema("slider の min は max より小さくする")
    for period_id in row.values or {}:
        if period_id not in period_ids:
            issues.append(error(UNKNOWN_PERIOD, f"行 {row.id}: values のキー {period_id} の期は無い", row.id, period_id))
    return issues
