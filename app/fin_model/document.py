from __future__ import annotations

import json
import math
import re
import types
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from app.fin_model.formula import RESERVED
from app.fin_model.issues import (
    SCHEMA,
    UNKNOWN_ROW,
    Issue,
    close_names,
    error,
    save_error,
)

MAX_ROWS = 200
MAX_QUARTERS = 32
MAX_FORMULA_CHARS = 2000
PL_ANCHOR_ORDER = ("net_sales", "gross_profit", "sga", "operating_income", "net_income", "eps")
REQUIRED_ANCHORS = ("net_sales", "operating_income", "net_income", "eps")

_CODE = r"^[0-9][0-9A-Z]{3}[0-9]?$"
_ROW_ID = r"^[a-z][a-z0-9_]*$"
_ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"

Text = Annotated[str, Field(min_length=1, pattern=r"\S")]
Basis = Annotated[Text, Field(max_length=300)]
Quarter = Annotated[str, Field(pattern=r"^[0-9]{4}-[1-4]Q$")]
Formula = Annotated[str, Field(max_length=MAX_FORMULA_CHARS)]


class _Part(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, alias_generator=to_camel, frozen=True)


class Source(_Part):
    title: Text
    date: str | None = None
    url: str | None = None
    note: str | None = None


def _real_date(value: str) -> str:
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("暦に無い日付") from exc
    return value


IsoDate = Annotated[str, Field(pattern=_ISO_DATE), AfterValidator(_real_date)]


class Meta(_Part):
    code: str = Field(pattern=_CODE)
    company_name: Text
    fiscal_year_end_month: int = Field(ge=1, le=12)
    as_of_date: IsoDate
    consolidation: Literal["consolidated", "non_consolidated"] = "consolidated"
    sources: list[Source] = Field(default_factory=list)


class Horizon(_Part):
    start_quarter: Quarter
    actual_through: Quarter
    end_quarter: Quarter
    current_fy: str = Field(pattern=r"^FY[0-9]{2}$")


class Thesis(_Part):
    id: Text
    title: Text
    hypothesis: Text
    evidence: Text
    next_quarter_check: Text
    row_ids: list[Text] = Field(min_length=1)


class Anchor(_Part):
    formula: Formula
    basis: Basis


class ActualOverride(_Part):
    value: float
    reason: Text


class Row(_Part):
    id: str = Field(pattern=_ROW_ID)
    label: Text
    block: Literal["pl_breakdown", "kpi"]
    parent_anchor: str | None = None
    parent_id: str | None = None
    kind: Literal["input", "formula", "subtotal"]
    unit: Literal["jpy_m", "jpy", "pct", "days", "count", "ratio"]
    agg: Literal["sum", "end", "avg", "formula"]
    values: dict[str, float | None] = Field(default_factory=dict)
    formula: Formula | None = None
    allow_null: bool = False
    basis: Basis
    step: float | None = Field(default=None, gt=0)


class Scenario(_Part):
    id: Text
    label: Text
    description: str | None = None
    overrides: dict[str, dict[str, float]]


class Segment(_Part):
    name: Text
    sales_row: Text
    profit_row: Text
    research: Basis
    evidence: Basis
    next_check: Basis
    kpi_rows: list[Text] = Field(min_length=1)
    adjustment: bool = False


class SegmentPlan(_Part):
    mode: Literal["disclosed", "single", "manual"]
    evidence: Basis
    items: list[Segment] = Field(min_length=1, max_length=MAX_ROWS)


class Driver(_Part):
    row_id: Text
    published: IsoDate
    source: Basis
    observed: Basis
    assumption: Basis
    invalidate: Basis


class NextQuarter(_Part):
    quarter: Quarter
    drivers: list[Driver] = Field(min_length=1, max_length=30)


class Document(_Part):
    next_quarter: NextQuarter
    segments: SegmentPlan | None = None
    schema_version: Literal["2.0"]
    meta: Meta
    horizon: Horizon
    theses: list[Thesis] = Field(min_length=2, max_length=4)
    pl_anchors: dict[str, Anchor]
    actual_overrides: dict[str, dict[str, ActualOverride]] = Field(default_factory=dict)
    rows: list[Row] = Field(max_length=MAX_ROWS)
    scenarios: list[Scenario] = Field(min_length=2, max_length=5)


class TrialThesis(Thesis):
    title: str = ""
    hypothesis: str = ""
    evidence: str = ""
    next_quarter_check: str = ""
    row_ids: list[str] = Field(default_factory=list)


class TrialAnchor(Anchor):
    basis: str = ""


class TrialOverride(ActualOverride):
    reason: str = ""


class TrialRow(Row):
    label: str = ""
    basis: str = ""


class TrialScenario(Scenario):
    label: str = ""


class TrialSegment(Segment):
    research: str = ""
    evidence: str = ""
    next_check: str = ""
    kpi_rows: list[str] = Field(default_factory=list)


class TrialSegmentPlan(SegmentPlan):
    evidence: str = ""
    items: list[TrialSegment] = Field(min_length=1, max_length=MAX_ROWS)


class ForecastQuarter(NextQuarter):
    drivers: list[Driver] = Field(max_length=0)


class ForecastDocument(Document):
    schema_version: Literal["2.1"]
    next_quarter: ForecastQuarter
    segments: TrialSegmentPlan | None = None
    theses: list[Thesis] = Field(max_length=0)
    scenarios: list[Scenario] = Field(max_length=0)


class TrialDriver(Driver):
    published: str = ""
    source: str = ""
    observed: str = ""
    assumption: str = ""
    invalidate: str = ""


class TrialNextQuarter(NextQuarter):
    quarter: str = ""
    drivers: list[TrialDriver] = Field(default_factory=list)


class TrialMeta(Meta):
    company_name: str = ""


class TrialDocument(Document):
    next_quarter: TrialNextQuarter = Field(default_factory=TrialNextQuarter)
    segments: TrialSegmentPlan | None = None
    meta: TrialMeta
    theses: list[TrialThesis] = Field(default_factory=list)
    pl_anchors: dict[str, TrialAnchor]
    actual_overrides: dict[str, dict[str, TrialOverride]] = Field(default_factory=dict)
    rows: list[TrialRow] = Field(max_length=MAX_ROWS)
    scenarios: list[TrialScenario] = Field(default_factory=list, max_length=5)


def parse_document(raw: object, *, trial: bool = False) -> tuple[Document | None, list[Issue]]:
    if isinstance(raw, dict) and raw.get("schemaVersion") == "2.1":
        try:
            document = ForecastDocument.model_validate(raw)
        except ValidationError as exc:
            return None, shape_issues(raw, exc, ForecastDocument)
        return document, _reference_issues(document)
    try:
        document = Document.model_validate(raw)
    except ValidationError as exc:
        issues = shape_issues(raw, exc, Document)
        if not trial:
            return None, issues
        try:
            document = TrialDocument.model_validate(raw)
        except ValidationError as blocked:
            stops = shape_issues(raw, blocked, TrialDocument)
            return None, stops + [replace(i, save_only=True) for i in issues if i not in stops]
        return document, [replace(i, save_only=True) for i in issues] + _reference_issues(document)
    return document, _reference_issues(document)


def to_json(document: Document) -> dict[str, Any]:
    doc = document.model_dump(mode="json", by_alias=True, exclude_none=True)
    anchors = doc["plAnchors"]
    doc["plAnchors"] = {key: anchors[key] for key in PL_ANCHOR_ORDER if key in anchors}
    return doc


_ITEM_NAMES = {"rows": "行", "theses": "論点", "scenarios": "シナリオ"}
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


def _keys_at(loc: tuple[Any, ...], root: type[BaseModel]) -> list[str]:
    current: Any = root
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


def _shape_message(item: Mapping[str, Any], root: type[BaseModel]) -> str:
    kind = item["type"]
    ctx = item.get("ctx") or {}
    given = item.get("input")
    loc = tuple(item["loc"])
    if kind == "extra_forbidden":
        allowed = _keys_at(loc[:-1], root)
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
    if kind == "string_pattern_mismatch" and ctx.get("pattern") == r"\S":
        return "空白以外の文字が要る"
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


def shape_issues(raw: object, exc: ValidationError, root: type[BaseModel]) -> list[Issue]:
    issues = []
    for item in exc.errors(include_url=False):
        place, row_id = _place(raw, tuple(item["loc"]))
        issues.append(error(SCHEMA, f"{place}: {_shape_message(item, root)}", row_id))
    return issues


def finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _duplicates(ids: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in ids:
        if item in seen and item not in out:
            out.append(item)
        seen.add(item)
    return out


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


def _reference_issues(document: Document) -> list[Issue]:
    issues = []
    anchors = document.pl_anchors
    rows = {r.id: r for r in document.rows}
    for key in REQUIRED_ANCHORS:
        if key not in anchors:
            issues.append(error(SCHEMA, f"plAnchors に必須の {key} が無い", key))
    for key in anchors:
        if key not in PL_ANCHOR_ORDER:
            near = close_names(key, PL_ANCHOR_ORDER)
            hint = "近いキー: " + ", ".join(near) if near else "書けるキー: " + ", ".join(PL_ANCHOR_ORDER)
            issues.append(error(SCHEMA, f"plAnchors に {key} は書けない。{hint}", key))
    for name, items in (("rows", document.rows), ("theses", document.theses), ("scenarios", document.scenarios)):
        for key in _duplicates([item.id for item in items]):
            issues.append(error(SCHEMA, f"{name}: id {key} が重複している", key if name == "rows" else None))
    for thesis in document.theses:
        for ref in thesis.row_ids:
            if ref not in rows and ref not in anchors:
                issues.append(save_error(UNKNOWN_ROW, f"論点 {thesis.id} の rowIds にある行 {ref} は無い", ref))
    for row in document.rows:
        issues.extend(_row_issues(row, rows, anchors))
    return issues + _parent_loops(rows)


def _row_issues(row: Row, rows: dict[str, Row], anchors: dict[str, Anchor]) -> list[Issue]:
    issues = []

    def schema(message: str) -> None:
        issues.append(error(SCHEMA, f"行 {row.id}: {message}", row.id))

    if row.id in RESERVED or row.id in PL_ANCHOR_ORDER:
        schema("関数や PL アンカーと同じ名前は行 id に使えない")
    if row.block == "pl_breakdown" and row.parent_anchor not in anchors:
        schema("parentAnchor に plAnchors のキーを指定する")
    if row.block == "kpi" and "parent_anchor" in row.model_fields_set:
        schema("kpi に parentAnchor は書けない")
    if row.parent_id is not None:
        parent = rows.get(row.parent_id)
        if parent is None or parent.id == row.id or parent.block != row.block or parent.parent_anchor != row.parent_anchor:
            schema("parentId は同じブロック内の別の行を指定する")
    if "step" in row.model_fields_set and row.step is None:
        schema("step は正の数値で書く")
    if row.kind == "input":
        if "formula" in row.model_fields_set or row.agg == "formula" or row.allow_null:
            schema("input 行には formula、agg の formula、allowNull の true は指定できない")
    elif row.formula is None:
        schema(f"{row.kind} 行には formula が要る")
    return issues
