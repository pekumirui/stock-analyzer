from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.market import briefing_index as bi
from app.models import BriefingDocument
from tools.briefing import irbank_pubdate as mod

ROWS = [
    ("irbank", "fix-1", "65210", "2026-10-19 00:00:00", "質疑応答(要旨)について（8:00）"),
    ("irbank", "fix-2", "42450", "2026-09-03 00:00:00", "決算説明会資料(10:30)"),
    ("irbank", "keep-no-clock", "72030", "2026-09-03 00:00:00", "決算説明資料"),
    ("irbank", "keep-timed", "72030", "2026-09-03 15:00:00", "決算説明資料（9:00）"),
    ("homepage", "keep-homepage", "72030", "2026-09-03 00:00:00", "決算説明資料（9:00）"),
    ("tdnet", "fix-1", "65210", "2026-10-19 00:00:00", "質疑応答(要旨)について（8:00）"),
]
WANT = {"fix-1": "2026-10-19 08:00:00", "fix-2": "2026-09-03 10:30:00"}


def _seed(tmp_path: Path) -> dict[str, Path]:
    stock = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{stock}")
    BriefingDocument.__table__.create(engine)
    with Session(engine) as db:
        for source, doc_id, code, pubdate, title in ROWS:
            db.add(BriefingDocument(
                source=source, document_id=doc_id, code=code, pubdate=pubdate, title=title,
                rel_path=f"{code}/{doc_id}.pdf", status="saved", saved_at=datetime(2026, 12, 7),
            ))
        db.commit()
    engine.dispose()
    index = tmp_path / "briefings.db"
    idx = bi.open_engine(index)
    meta = bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None)
    page = [bi.ExtractedPage(1, "見出し", "本文", 2, False, 0.0, 0, bi.PAGE_KIND_TEXT_ONLY, False)]
    for source, doc_id, code, pubdate, title in ROWS:
        if source == "tdnet":
            continue
        bi.store_document(idx, bi.SourceDocument(doc_id, source, code, pubdate, title, f"{code}/{doc_id}.pdf", "local", doc_id), page, meta)
    idx.dispose()
    return {"stock": stock, "index": index}


def _dump(paths: dict[str, Path]) -> dict[str, list[tuple]]:
    out = {}
    for name, table in mod.TARGETS:
        conn = sqlite3.connect(paths[name])
        try:
            out[name] = sorted(conn.execute(f"SELECT * FROM {table}").fetchall(), key=repr)
        finally:
            conn.close()
    return out


def _pubdates(paths: dict[str, Path], name: str, table: str) -> dict[tuple[str, str], str]:
    conn = sqlite3.connect(paths[name])
    try:
        return {(s, d): p for s, d, p in conn.execute(f"SELECT source, document_id, pubdate FROM {table}")}
    finally:
        conn.close()


def test_dry_run_lists_only_irbank_midnight_rows_with_a_title_clock_and_writes_nothing(tmp_path: Path) -> None:
    paths = _seed(tmp_path)
    before = _dump(paths)
    lines: list[str] = []
    plans = mod.run(paths, dry_run=True, log=lines.append)

    assert _dump(paths) == before
    assert {p.name: [(f.document_id, f.new) for f in p.fixes] for p in plans} == {
        "stock": [("fix-2", WANT["fix-2"]), ("fix-1", WANT["fix-1"])],
        "index": [("fix-2", WANT["fix-2"]), ("fix-1", WANT["fix-1"])],
    }
    assert lines[-1] == (
        "irbank_pubdate dry_run stock: rows=6 midnight=3 fix=2 keep=4 index: rows=5 midnight=3 fix=2 keep=3"
    )
    assert "fix stock fix-1 65210 2026-10-19 00:00:00 -> 2026-10-19 08:00:00 質疑応答(要旨)について（8:00）" in lines


def test_write_changes_only_the_planned_pubdates_and_a_second_run_does_nothing(tmp_path: Path) -> None:
    paths = _seed(tmp_path)
    before = {name: _pubdates(paths, name, table) for name, table in mod.TARGETS}
    before_dump = _dump(paths)

    mod.run(paths, dry_run=False, log=lambda _: None)

    for name, table in mod.TARGETS:
        after = _pubdates(paths, name, table)
        changed = {key: value for key, value in after.items() if before[name][key] != value}
        assert changed == {("irbank", doc_id): pubdate for doc_id, pubdate in WANT.items()}
    after_dump = _dump(paths)
    for name in before_dump:
        assert len(after_dump[name]) == len(before_dump[name])
        assert len(set(after_dump[name]) - set(before_dump[name])) == 2

    lines: list[str] = []
    mod.run(paths, dry_run=False, log=lines.append)
    assert _dump(paths) == after_dump
    assert lines == ["irbank_pubdate stock: rows=6 midnight=1 fix=0 keep=6 index: rows=5 midnight=1 fix=0 keep=5"]


def test_missing_index_is_reported_and_the_stock_db_is_still_planned(tmp_path: Path) -> None:
    paths = _seed(tmp_path)
    lines: list[str] = []
    plans = mod.run({"stock": paths["stock"], "index": tmp_path / "nope.db"}, dry_run=True, log=lines.append)
    assert [p.name for p in plans] == ["stock"]
    assert lines[-2] == f"index: missing {tmp_path / 'nope.db'}"
