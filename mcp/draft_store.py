from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Literal, NamedTuple

KEEP_DAYS = 7
Kind = Literal["model", "report"]
KIND_NAMES: dict[Kind, str] = {"model": "財務モデル", "report": "レポート"}
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS drafts ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK (kind IN ('model', 'report')), "
    "doc_json TEXT NOT NULL, base_key TEXT, base_revision INTEGER, used_at REAL NOT NULL)"
)


class Base(NamedTuple):
    model_key: str
    revision: int


class Draft(NamedTuple):
    id: int
    doc: dict[str, Any]
    base: Base | None


def db_path(app_dir: Path) -> Path:
    return app_dir / "data" / "mcp" / "drafts.db"


@contextmanager
def _write(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as conn:
        conn.execute(SCHEMA)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM drafts WHERE used_at < ?", (time.time() - KEEP_DAYS * 86400,))
            yield conn


def keep(path: Path, kind: Kind, doc: dict[str, Any], base: Base | None = None) -> int:
    row = (kind, json.dumps(doc, ensure_ascii=False, separators=(",", ":")), *(base or (None, None)))
    with _write(path) as conn:
        same = conn.execute(
            "SELECT id FROM drafts WHERE kind = ? AND doc_json = ? AND base_key IS ? AND base_revision IS ?", row,
        ).fetchone()
        if same is not None:
            conn.execute("UPDATE drafts SET used_at = ? WHERE id = ?", (time.time(), same[0]))
            return same[0]
        cur = conn.execute(
            "INSERT INTO drafts (kind, doc_json, base_key, base_revision, used_at) VALUES (?, ?, ?, ?, ?)",
            (*row, time.time()),
        )
        return int(cur.lastrowid or 0)


def load(path: Path, kind: Kind, draft_id: object) -> Draft:
    if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id < 1:
        raise ValueError("引数 draft は返事に出た下書きの番号（1 以上の整数）で書く")
    with _write(path) as conn:
        row = conn.execute(
            "UPDATE drafts SET used_at = ? WHERE id = ? AND kind = ? RETURNING doc_json, base_key, base_revision",
            (time.time(), draft_id, kind),
        ).fetchone()
    if row is None:
        raise ValueError(f"{KIND_NAMES[kind]}の下書き {draft_id} は無い。{KEEP_DAYS} 日使わないと消える。文書を丸ごと送り直す")
    return Draft(draft_id, json.loads(row[0]), None if row[1] is None else Base(row[1], row[2]))
