from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

import pytest
from sqlalchemy import Enum

from app.literature.db import BatchRow, WorkRow
from app.models import Base
from app.schema_states import EXCLUDED, START, TRANSITIONS

ROOT = Path(__file__).resolve().parents[2]
MACHINES = sorted(TRANSITIONS)
TABLES = {**Base.metadata.tables, **{t.__tablename__: t.__table__ for t in (WorkRow, BatchRow)}}


def _enum_values(table: str, column: str) -> set[str]:
    col = TABLES[table].columns[column]
    assert isinstance(col.type, Enum), f"{table}.{column} は Enum ではない"
    return set(col.type.enums)


@cache
def _defs(path: str) -> set[str]:
    names: set[str] = set()

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                if not isinstance(child, ast.ClassDef):
                    names.add(name)
                walk(child, name + ".")

    walk(ast.parse((ROOT / path).read_text(encoding="utf-8")), "")
    return names


@pytest.mark.parametrize(("table", "column"), MACHINES)
def test_states_are_exactly_the_enum_values(table, column):
    states = {s for e in TRANSITIONS[(table, column)].edges for s in (e.src, e.dst)} - {START}
    values = _enum_values(table, column)
    assert states == values, {"宣言にだけある": sorted(states - values), "Enum にだけある": sorted(values - states)}


@pytest.mark.parametrize(("table", "column"), MACHINES)
def test_every_edge_is_unique_and_names_existing_functions(table, column):
    edges = TRANSITIONS[(table, column)].edges
    pairs = [(e.src, e.dst) for e in edges]
    assert len(pairs) == len(set(pairs)), pairs
    for e in edges:
        assert e.src != e.dst, e
        assert e.label and e.when and e.basis, e
        for path, func in e.basis:
            assert func in _defs(path), f"{table}.{column} {e.src}→{e.dst}: {path} に def {func} が無い"


@pytest.mark.parametrize(("table", "column"), MACHINES)
def test_every_machine_says_where_a_row_starts(table, column):
    assert any(e.src == START for e in TRANSITIONS[(table, column)].edges)


def _state_columns() -> set[tuple[str, str]]:
    return {
        (table.name, col.name)
        for table in Base.metadata.tables.values()
        for col in table.columns
        if isinstance(col.type, Enum) and (col.name in ("status", "storage") or col.name.endswith("_status"))
    }


def test_every_state_column_is_declared_or_excluded():
    missing = sorted(_state_columns() - set(TRANSITIONS) - set(EXCLUDED))
    assert not missing, (
        f"app/schema_states.py に {missing} が無い。"
        "遷移があれば TRANSITIONS に Machine を、毎回計算し直す列なら EXCLUDED に理由を足す"
    )
    assert not set(TRANSITIONS) & set(EXCLUDED)
    for table, column in EXCLUDED:
        _enum_values(table, column)
