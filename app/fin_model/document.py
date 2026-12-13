from __future__ import annotations

import json
import math
import re
import types
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from app.fin_model.formula import RESERVED
from app.fin_model.issues import SCHEMA, UNKNOWN_PERIOD, UNKNOWN_ROW, Issue, close_names, error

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


def _real_date(value: str) -> str:
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("暦に無い日付") from exc
    return value


IsoDate = Annotated[str, Field(pattern=_ISO_DATE), AfterValidator(_real_date)]


class FirstFlow(_Part):
    row_id: str
    period_id: str
    start_date: IsoDate
    full_year_row_id: str | None = None
    ytd_row_id: str | None = None


class Valuation(_Part):
    date: IsoDate
    cash_date: IsoDate
    latest_bs_date: IsoDate | None = None
    first_flow: FirstFlow | None = None
    price_row_id: str | None = None
    cash_row_id: str | None = None
    terminal_pv_row_id: str | None = None
    enterprise_value_row_id: str | None = None


class Meta(_Part):
    code: str = Field(pattern=_CODE)
    company_name: str
    market: str
    fiscal_year_end_month: int = Field(ge=1, le=12)
    as_of_date: IsoDate
    current_price: float
    shares_issued: float
    treasury_shares: float
    currency: Literal["JPY", "USD"]
    amount_unit: Literal["million"]
    sources: list[Source]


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
    valuation: Valuation | None = None


@dataclass(frozen=True)
class Facts:
    latest_bs_date: str | None = None


def read_meta(raw: object) -> Meta | None:
    try:
        return Meta.model_validate(raw.get("meta") if isinstance(raw, dict) else None)
    except ValidationError:
        return None


def parse_document(raw: object) -> tuple[Document | None, list[Issue]]:
    try:
        document = Document.model_validate(raw)
    except ValidationError as exc:
        return None, [_shape_issue(raw, item) for item in exc.errors(include_url=False)]
    return document, _reference_issues(document)


def to_json(document: Document) -> dict[str, Any]:
    return document.model_dump(mode="json", by_alias=True, exclude_unset=True)


_ITEM_NAMES = {"rows": "行", "periods": "期", "sections": "section", "scenarios": "シナリオ", "charts": "chart"}
_TYPE_WORDS = {
    "string_type": "文字列で書く",
    "float_type": "数値で書く",
    "int_type": "整数で書く",
    "bool_type": "true か false で書く",
    "dict_type": "オブジェクト {...} で書く",
    "model_type": "オブジェクト {...} で書く",
    "list_type": "配列 [...] で書く",
    "finite_number": "有限な数で書く",
}


def _shown(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 40 else text[:39] + "…"


def _place(raw: object, loc: tuple[Any, ...]) -> tuple[str, str | None]:
    parts: list[str] = []
    owner = -1
    row_id = None
    node = raw
    for i, part in enumerate(loc):
        item_id = node[part].get("id") if isinstance(node, list) and isinstance(part, int) and part < len(node) \
            and isinstance(node[part], Mapping) else None
        if isinstance(item_id, str) and i == 1 and loc[0] in _ITEM_NAMES:
            parts[-1] = f"{_ITEM_NAMES[loc[0]]} {item_id}"
            owner = len(parts) - 1
            row_id = item_id if loc[0] == "rows" else None
        elif isinstance(part, int) and parts:
            parts[-1] += f"[{part}]"
        else:
            parts.append(str(part))
        if isinstance(node, Mapping):
            node = node.get(part)
        elif isinstance(node, list) and isinstance(part, int) and part < len(node):
            node = node[part]
        else:
            node = None
    if owner >= 0:
        rest = ".".join(parts[owner + 1:])
        return (f"{parts[owner]} の {rest}" if rest else parts[owner]), row_id
    if not parts:
        return "文書全体", None
    if len(parts) == 1:
        return f"文書の {parts[0]}", None
    return f"{'.'.join(parts[:-1])} の {parts[-1]}", None


def _unwrap(annotation: Any) -> Any:
    while get_origin(annotation) in (Union, types.UnionType):
        options = [arg for arg in get_args(annotation) if arg is not type(None)]
        if len(options) != 1:
            return None
        annotation = options[0]
    return annotation


def _keys_at(loc: tuple[Any, ...]) -> list[str]:
    current: Any = Document
    for part in loc:
        current = _unwrap(current)
        if isinstance(current, type) and issubclass(current, BaseModel):
            field = next((f for f in current.model_fields.values() if f.alias == part), None)
            current = None if field is None else field.annotation
        elif get_origin(current) in (list, dict):
            current = get_args(current)[-1]
        else:
            return []
    current = _unwrap(current)
    if isinstance(current, type) and issubclass(current, BaseModel):
        return [field.alias or name for name, field in current.model_fields.items()]
    return []


def _shape_message(item: Mapping[str, Any]) -> str:
    kind = item["type"]
    ctx = item.get("ctx") or {}
    given = item.get("input")
    loc = tuple(item["loc"])
    if kind == "extra_forbidden":
        allowed = _keys_at(loc[:-1])
        near = close_names(str(loc[-1]), allowed)
        hint = f"近いキー: {', '.join(near)}" if near else f"書けるキー: {', '.join(allowed)}"
        return f"決まっていないキーは書けない。{hint}"
    if kind == "missing":
        return "要るキーが無い"
    if kind == "literal_error":
        options = re.findall(r"'([^']*)'", str(ctx.get("expected", "")))
        near = close_names(str(given), options) if isinstance(given, str) else []
        hint = f"。近いもの: {', '.join(near)}" if near else ""
        return f"{' / '.join(options)} のどれかで書く（書いた値 {_shown(given)}）{hint}"
    if kind in _TYPE_WORDS:
        return f"{_TYPE_WORDS[kind]}（書いた値 {_shown(given)}）"
    if kind == "string_pattern_mismatch":
        return f"形 {ctx.get('pattern')} に合わない（書いた値 {_shown(given)}）"
    if kind in ("greater_than", "greater_than_equal", "less_than", "less_than_equal"):
        bound = next(ctx[key] for key in ("gt", "ge", "lt", "le") if key in ctx)
        word = {"greater_than": "より大きく", "greater_than_equal": "以上に", "less_than": "より小さく", "less_than_equal": "以下に"}[kind]
        return f"{bound:g} {word}する（書いた値 {_shown(given)}）"
    if kind in ("too_short", "too_long"):
        bound = ctx.get("min_length") if kind == "too_short" else ctx.get("max_length")
        return f"{bound} 個{'以上' if kind == 'too_short' else 'まで'}にする（いま {ctx.get('actual_length')} 個）"
    if kind in ("string_too_short", "string_too_long"):
        bound = ctx.get("min_length") if kind == "string_too_short" else ctx.get("max_length")
        return f"{bound} 字{'以上' if kind == 'string_too_short' else 'まで'}にする"
    if kind == "value_error":
        return f"{ctx.get('error')}（書いた値 {_shown(given)}）"
    return f"{item['msg']}（{kind}）"


def _shape_issue(raw: object, item: Mapping[str, Any]) -> Issue:
    place, row_id = _place(raw, tuple(item["loc"]))
    return error(SCHEMA, f"{place}: {_shape_message(item)}", row_id)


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
    if document.valuation is not None:
        issues += _valuation_issues(document.valuation, rows, {p.id: p.type for p in document.periods})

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
        target = rows.get(document.sensitivity.target_row_id)
        if target is not None and not target.is_scalar:
            issues.append(error(SCHEMA, f"sensitivity.targetRowId: 行 {target.id} は scalar 行でない（理論株価のような 1 つの値の行を指す）", target.id))
        for name, param in (("rowParam", document.sensitivity.row_param), ("colParam", document.sensitivity.col_param)):
            need_row(f"sensitivity.{name}", param.row_id)
            row = rows.get(param.row_id)
            if row is not None and not row.is_scalar:
                issues.append(error(SCHEMA, f"sensitivity.{name}: 行 {row.id} は scalar 行でない", row.id))
    return issues


def _valuation_issues(v: Valuation, rows: Mapping[str, Row], periods: Mapping[str, str]) -> list[Issue]:
    issues = []

    def check(key: str, row_id: str | None, scalar: bool, unit: str = "jpy_m") -> None:
        if row_id is None:
            return
        row = rows.get(row_id)
        if row is None:
            issues.append(error(UNKNOWN_ROW, f"valuation.{key} の行 {row_id} は無い", row_id))
        elif bool(row.is_scalar) != scalar or row.unit != unit:
            kind = "scalar 行" if scalar else "期間行"
            issues.append(error(SCHEMA, f"valuation.{key} には {unit} の {kind}を指定する", row_id))

    check("priceRowId", v.price_row_id, True, "jpy")
    check("cashRowId", v.cash_row_id, False)
    check("terminalPvRowId", v.terminal_pv_row_id, True)
    check("enterpriseValueRowId", v.enterprise_value_row_id, True)
    if (v.terminal_pv_row_id is None) != (v.enterprise_value_row_id is None):
        issues.append(error(SCHEMA, "valuation の terminalPvRowId と enterpriseValueRowId は両方指定する"))
    flow = v.first_flow
    if flow is not None:
        check("firstFlow.rowId", flow.row_id, False)
        check("firstFlow.fullYearRowId", flow.full_year_row_id, False)
        check("firstFlow.ytdRowId", flow.ytd_row_id, True)
        if (flow.full_year_row_id is None) != (flow.ytd_row_id is None):
            issues.append(error(SCHEMA, "valuation.firstFlow の fullYearRowId と ytdRowId は両方指定する"))
        if periods.get(flow.period_id) != "forecast":
            code = UNKNOWN_PERIOD if flow.period_id not in periods else SCHEMA
            issues.append(error(code, "valuation.firstFlow.periodId には forecast の期を指定する", flow.row_id, flow.period_id))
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

    if row.id in RESERVED:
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
