from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

import yaml

from app.config import XBRL_BS_SUMMARY_PATH
from app.xbrl.fs_chart import quarter_value

__all__ = [
    "BANK", "BOOKS", "GENERAL", "LAYOUTS", "PICK", "PLAIN", "REST", "WHOLE", "Line", "Picked", "column_values", "items",
    "load_items", "pick", "summary_kind", "summary_rows",
]

GENERAL = "general"
BANK = "bank"
PLAIN = "plain"
WHOLE = "*"
PICK = "pick"
REST = "rest"
CURRENT_KEYS = frozenset({"CurrentAssets", "CurrentAssetsIFRS"})
BANK_KEYS = frozenset({"LoansAndBillsDiscountedAssetsBNK", "DepositsLiabilitiesBNK"})
REQUIRED = {"equity": frozenset({"ShareholdersEquity", "EquityAttributableToOwnersOfParentIFRS"})}

Head = tuple[str, str]
ASSETS: Head = ("assets", "資産")
LIABILITIES: Head = ("liabilities", "負債")
NET_ASSETS: Head = ("net_assets", "純資産")
CURRENT_ASSETS: Head = ("current_assets", "流動資産")
NONCURRENT_ASSETS: Head = ("noncurrent_assets", "固定資産")
CURRENT_LIABILITIES: Head = ("current_liabilities", "流動負債")
NONCURRENT_LIABILITIES: Head = ("noncurrent_liabilities", "固定負債")


class SummaryColumn(Protocol):
    values: Mapping[str, float]
    sources: Mapping[str, str]
    consolidated: bool

    @property
    def source(self) -> str: ...

    @property
    def period_end(self) -> Any: ...

    @property
    def standard(self) -> str | None: ...

    @property
    def primary(self) -> Any: ...


@dataclass(frozen=True)
class Element:
    key: str
    parts: frozenset[str]


@dataclass(frozen=True)
class Line:
    code: str
    label: str
    heads: tuple[Head, ...]
    role: str = "item"
    rest_of: str | None = None
    minus: tuple[str, ...] = ()
    strict: bool = False
    ifrs_label: str | None = None
    unit: str = "money"

    @property
    def kind(self) -> str:
        return REST if self.rest_of else PICK


@dataclass(frozen=True)
class Picked:
    value: float
    keys: tuple[str, ...]
    source: str


def _line(code: str, label: str, *heads: Head, **kw: Any) -> Line:
    return Line(code, label, heads, **kw)


A, CA, NCA = (ASSETS,), (ASSETS, CURRENT_ASSETS), (ASSETS, NONCURRENT_ASSETS)
L, CL, NCL = (LIABILITIES,), (LIABILITIES, CURRENT_LIABILITIES), (LIABILITIES, NONCURRENT_LIABILITIES)
N = (NET_ASSETS,)
EQUITY_LINES = (
    _line("equity", "自己資本", *N),
    _line("other_net_assets", "その他の純資産", *N, rest_of="net_assets", minus=("equity",), strict=True),
    _line("net_assets", "純資産合計", *N, role="total"),
    _line("liabilities_and_net_assets", "負債・純資産合計", role="grand"),
)
BS_LAYOUTS: dict[str, tuple[Line, ...]] = {
    GENERAL: (
        _line("cash", "現金及び預金", *CA, ifrs_label="現金及び現金同等物"),
        _line("receivables", "売上債権", *CA),
        _line("inventories", "棚卸資産", *CA),
        _line("other_current_assets", "その他の流動資産", *CA, rest_of="current_assets",
              minus=("cash", "receivables", "inventories")),
        _line("current_assets", "流動資産合計", *CA, role="subtotal"),
        _line("ppe", "有形固定資産", *NCA),
        _line("goodwill", "のれん", *NCA),
        _line("investment_securities", "投資有価証券", *NCA),
        _line("other_noncurrent_assets", "その他の固定資産", *NCA, rest_of="noncurrent_assets",
              minus=("ppe", "goodwill", "investment_securities")),
        _line("noncurrent_assets", "固定資産合計", *NCA, role="subtotal"),
        _line("deferred_assets", "繰延資産", *A),
        _line("total_assets", "資産合計", *A, role="grand"),
        _line("payables", "仕入債務", *CL),
        _line("short_debt", "短期の有利子負債", *CL),
        _line("lease_current", "リース債務（流動）", *CL, ifrs_label="リース負債（流動）"),
        _line("income_taxes_payable", "未払法人税等", *CL, ifrs_label="未払法人所得税"),
        _line("contract_liabilities", "契約負債・前受金", *CL),
        _line("current_provisions", "引当金（流動）", *CL),
        _line("other_current_liabilities", "その他の流動負債", *CL, rest_of="current_liabilities",
              minus=("payables", "short_debt", "lease_current", "income_taxes_payable", "contract_liabilities",
                     "current_provisions")),
        _line("current_liabilities", "流動負債合計", *CL, role="subtotal"),
        _line("long_debt", "長期の有利子負債", *NCL),
        _line("lease_noncurrent", "リース債務（固定）", *NCL, ifrs_label="リース負債（固定）"),
        _line("retirement_benefits", "退職給付に係る負債", *NCL),
        _line("deferred_tax_liabilities", "繰延税金負債", *NCL),
        _line("asset_retirement_obligations", "資産除去債務", *NCL),
        _line("other_noncurrent_liabilities", "その他の固定負債", *NCL, rest_of="noncurrent_liabilities",
              minus=("long_debt", "lease_noncurrent", "retirement_benefits", "deferred_tax_liabilities",
                     "asset_retirement_obligations")),
        _line("noncurrent_liabilities", "固定負債合計", *NCL, role="subtotal"),
        _line("special_reserves", "特別法上の準備金", *L),
        _line("total_liabilities", "負債合計", *L, role="total"),
        *EQUITY_LINES,
    ),
    BANK: (
        _line("bank_cash", "現金預け金", *A),
        _line("loans", "貸出金", *A),
        _line("securities", "有価証券", *A),
        _line("other_assets", "その他の資産", *A, rest_of="total_assets", minus=("bank_cash", "loans", "securities")),
        _line("total_assets", "資産合計", *A, role="grand"),
        _line("deposits", "預金", *L),
        _line("other_liabilities", "その他の負債", *L, rest_of="total_liabilities", minus=("deposits",)),
        _line("total_liabilities", "負債合計", *L, role="total"),
        *EQUITY_LINES,
    ),
    PLAIN: (
        _line("total_assets", "資産合計", *A, role="grand"),
        _line("total_liabilities", "負債合計", *L, role="total"),
        *EQUITY_LINES,
    ),
}


def _element(raw: Any, everything: frozenset[str]) -> Element:
    if isinstance(raw, str):
        return Element(raw, everything)
    parts = raw.get("parts")
    return Element(str(raw["name"]), everything if not parts else frozenset(str(p) for p in parts))


def load_items(raw: Mapping[str, Any]) -> dict[str, tuple[Element, ...]]:
    out: dict[str, tuple[Element, ...]] = {}
    for code, entries in raw.items():
        everything = frozenset(
            {WHOLE, *(str(p) for e in entries if isinstance(e, Mapping) for p in e.get("parts") or ())},
        )
        elements = [_element(e, everything) for e in entries]
        out[str(code)] = tuple(sorted(elements, key=lambda e: -len(e.parts)))
    return out


@dataclass(frozen=True)
class Book:
    layouts: Mapping[str, tuple[Line, ...]]
    path: Path
    kind: Callable[[Sequence[SummaryColumn]], str]
    quarter: bool = False
    keep_empty_totals: bool = False


def _bs_kind(columns: Sequence[SummaryColumn]) -> str:
    keys = {k for c in columns for k in c.values}
    if keys & CURRENT_KEYS:
        return GENERAL
    if keys & BANK_KEYS:
        return BANK
    return PLAIN


BOOKS: dict[str, Book] = {
    "BS": Book(BS_LAYOUTS, XBRL_BS_SUMMARY_PATH, _bs_kind, keep_empty_totals=True),
}
LAYOUTS: dict[str, Mapping[str, tuple[Line, ...]]] = {statement: book.layouts for statement, book in BOOKS.items()}


@cache
def items(statement: str) -> dict[str, tuple[Element, ...]]:
    return load_items(yaml.safe_load(BOOKS[statement].path.read_text(encoding="utf-8")) or {})


def _source(column: SummaryColumn, keys: Sequence[str]) -> str:
    return next((column.sources[k] for k in keys if column.sources.get(k, column.source) != column.source), column.source)


def pick(column: SummaryColumn, statement: str, code: str) -> Picked | None:
    taken: set[str] = set()
    keys: list[str] = []
    total = 0.0
    for element in items(statement).get(code, ()):
        value = column.values.get(element.key)
        if value is None or taken & element.parts:
            continue
        taken |= element.parts
        keys.append(element.key)
        total += float(value)
    if not keys or (code in REQUIRED and not REQUIRED[code] & set(keys)):
        return None
    return Picked(total, tuple(keys), _source(column, keys))


def _rest(line: Line, found: Mapping[str, Picked | None]) -> Picked | None:
    whole = found.get(line.rest_of or "")
    if whole is None:
        return None
    parts = [found.get(m) for m in line.minus]
    if line.strict and any(p is None for p in parts):
        return None
    return Picked(whole.value - sum(p.value for p in parts if p is not None), (), whole.source)


def column_values(column: SummaryColumn, statement: str, kind: str) -> dict[str, Picked | None]:
    lines = LAYOUTS[statement][kind]
    found: dict[str, Picked | None] = {line.code: pick(column, statement, line.code) for line in lines if line.kind == PICK}
    for line in lines:
        if line.kind == REST:
            found[line.code] = _rest(line, found)
    return found


def summary_kind(statement: str, columns: Sequence[SummaryColumn]) -> str:
    return BOOKS[statement].kind(columns)


def _ifrs(columns: Sequence[SummaryColumn]) -> bool:
    return any(k.endswith("IFRS") for c in columns for k in c.values)


def _cell(line: Line, picked: Picked | None) -> dict[str, Any] | None:
    if picked is None:
        return None
    cell: dict[str, Any] = {"value": picked.value, "source": picked.source}
    if line.kind == PICK:
        cell["elements"] = list(picked.keys)
    return cell


def _values_of(found: Mapping[int, Mapping[str, Picked | None]], code: str) -> Callable[[SummaryColumn], float | None]:
    def value(column: SummaryColumn) -> float | None:
        picked = found[id(column)][code]
        return None if picked is None else picked.value
    return value


def summary_rows(
    statement: str, run: Sequence[SummaryColumn], columns: Sequence[SummaryColumn],
) -> list[dict[str, Any]]:
    if not columns:
        return []
    book = BOOKS[statement]
    kind = book.kind(columns)
    lines = book.layouts[kind]
    ifrs = _ifrs(columns)
    found = {id(c): column_values(c, statement, kind) for c in run}
    where = {id(c): i for i, c in enumerate(run)}
    rows: list[dict[str, Any]] = []
    for line in lines:
        cells = [_cell(line, found[id(c)][line.code]) for c in columns]
        if book.quarter and line.unit == "money":
            value = _values_of(found, line.code)
            for c, cell in zip(columns, cells):
                if cell is not None:
                    cell["quarter"] = quarter_value(run, where[id(c)], value)
        prunable = not book.keep_empty_totals or (line.kind == PICK and line.role == "item")
        if prunable and all(c is None for c in cells):
            continue
        used: list[str] = []
        for c in columns:
            picked = found[id(c)][line.code]
            for key in (picked.keys if picked else ()):
                if key not in used:
                    used.append(key)
        rows.append({
            "key": line.code,
            "label": line.ifrs_label if ifrs and line.ifrs_label else line.label,
            "unit": line.unit,
            "role": line.role,
            "kind": line.kind,
            "elements": used,
            "unmatched_pdf": False,
            "heads": [{"key": k, "name": n} for k, n in line.heads],
            "indent": 0,
            "merged_keys": [],
            "cells": cells,
        })
    if all(c is None for row in rows for c in row["cells"]):
        return []
    return rows
