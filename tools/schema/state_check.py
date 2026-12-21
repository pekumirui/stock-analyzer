from __future__ import annotations

import re
import sys
import threading
from functools import cache
from pathlib import Path

import pytest
from sqlalchemy import Enum, event
from sqlalchemy.engine import Engine

from app.models import Base
from app.schema_states import EXCLUDED, START, TRANSITIONS

ROOT = Path(__file__).resolve().parents[2]
FUNC = "kab_state"
CODE_DIRS = ("app", "jobs", "tools", "mcp", "analyzer")
HELPERS = frozenset({
    ("app/db.py", "upsert"),
    ("app/db.py", "insert_absent"),
    ("app/db.py", "run_sqlite_write"),
    ("app/db.py", "delete_all_chunked"),
})
ALLOWED = {key: {(e.src, e.dst) for e in m.edges} for key, m in TRANSITIONS.items()}
COLUMNS: dict[str, tuple[str, ...]] = {}
for _table, _column in TRANSITIONS:
    COLUMNS[_table] = (*COLUMNS.get(_table, ()), _column)
UNDECLARED: dict[str, tuple[str, ...]] = {}
for _t in Base.metadata.tables.values():
    _cols = tuple(c.name for c in _t.columns
                  if isinstance(c.type, Enum) and (_t.name, c.name) not in TRANSITIONS and (_t.name, c.name) not in EXCLUDED)
    if _cols:
        UNDECLARED[_t.name] = _cols
WATCHED = set(COLUMNS) | set(UNDECLARED)
WRITE = re.compile(r"^\s*(?:WITH\b.*?)?\b(?:INSERT|UPDATE|DELETE|REPLACE)\b", re.I | re.S)
TARGET = re.compile(r"\b(?:INTO|UPDATE|FROM)\s+(?:main\.)?[\"`]?(\w+)", re.I)

_lock = threading.Lock()
_found: list[str] = []


def _triggers(table: str) -> list[str]:
    out = [
        f"CREATE TEMP TRIGGER IF NOT EXISTS {FUNC}_{table}_{c} AFTER UPDATE OF {c} ON main.{table} "
        f"WHEN OLD.{c} IS NOT NEW.{c} BEGIN SELECT {FUNC}('{table}', '{c}', OLD.{c}, NEW.{c}); END"
        for c in UNDECLARED.get(table, ())
    ]
    cols = COLUMNS.get(table, ())
    if not cols:
        return out
    put = "".join(f"SELECT {FUNC}('{table}', '{c}', NULL, NEW.{c}) WHERE NEW.{c} IS NOT NULL; " for c in cols)
    drop = "".join(f"SELECT {FUNC}('{table}', '{c}', OLD.{c}, NULL) WHERE OLD.{c} IS NOT NULL; " for c in cols)
    out += [
        f"CREATE TEMP TRIGGER IF NOT EXISTS {FUNC}_{table}_ins AFTER INSERT ON main.{table} BEGIN {put}END",
        f"CREATE TEMP TRIGGER IF NOT EXISTS {FUNC}_{table}_del AFTER DELETE ON main.{table} BEGIN {drop}END",
    ]
    out += [
        f"CREATE TEMP TRIGGER IF NOT EXISTS {FUNC}_{table}_{c} AFTER UPDATE OF {c} ON main.{table} "
        f"WHEN OLD.{c} IS NOT NEW.{c} BEGIN SELECT {FUNC}('{table}', '{c}', OLD.{c}, NEW.{c}); END"
        for c in cols
    ]
    return out


@cache
def _rel(filename: str) -> str | None:
    try:
        rel = Path(filename).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return None
    return rel if rel.split("/", 1)[0] in (*CODE_DIRS, "tests") else None


def _writer() -> str | None:
    chain: list[str] = []
    f = sys._getframe(2)
    while f is not None and len(chain) < 3:
        rel = _rel(f.f_code.co_filename)
        if rel is not None and (rel, f.f_code.co_name) not in HELPERS:
            if rel.startswith("tests/"):
                break
            chain.append(f"{rel}:{f.f_lineno} {f.f_code.co_name}")
        f = f.f_back
    return " ← ".join(chain) or None


def _seen(table: str, column: str, old: str | None, new: str | None) -> None:
    pair = (START if old is None else old, START if new is None else new)
    if (table, column) in ALLOWED and pair in ALLOWED[(table, column)]:
        return
    writer = _writer()
    if writer is not None:
        with _lock:
            _found.append(f"{table}.{column} {pair[0]} → {pair[1]}（{writer}）")


def _watch(raw, table: str) -> None:
    have = raw.execute(
        "SELECT count(*) FROM sqlite_temp_master WHERE type = 'trigger' AND tbl_name = ?", (table,)
    ).fetchone()[0]
    if have == len(_triggers(table)):
        return
    if raw.execute("SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
        for sql in _triggers(table):
            raw.execute(sql)


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany) -> None:
    if conn.dialect.name != "sqlite" or not WRITE.match(statement):
        return
    tables = {t for t in TARGET.findall(statement) if t in WATCHED}
    if not tables:
        return
    record = conn.connection
    raw = record.dbapi_connection
    if not record.info.get(FUNC):
        raw.create_function(FUNC, 4, _seen)
        record.info[FUNC] = True
    for table in tables:
        _watch(raw, table)


def drain() -> list[str]:
    with _lock:
        found = list(_found)
        _found.clear()
    return found


def _phase():
    drain()
    try:
        result = yield
    finally:
        found = drain()
    if found:
        raise AssertionError(
            "app/schema_states.py の TRANSITIONS に無い遷移をコードが書いた: "
            + " / ".join(dict.fromkeys(found))
            + "。コードが正しければ Edge を足す。宣言の無い列なら、遷移があれば Machine を、毎回計算し直す列なら EXCLUDED に理由を足す。"
            "足したら `python -m tools.schema.render` で docs/schema/states.md を作り直す"
        )
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):
    return (yield from _phase())


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    return (yield from _phase())


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    return (yield from _phase())


def pytest_configure(config):
    event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
