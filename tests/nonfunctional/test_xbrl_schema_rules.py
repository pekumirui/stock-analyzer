from sqlalchemy import JSON, Float, text

from app.models import Base

GROUP = ("xbrl_", "tdnet_pdf")


def _tables():
    return [t for name, t in Base.metadata.tables.items() if name.startswith(GROUP)]


def test_xbrl_group_is_found():
    assert {"xbrl_filings", "xbrl_facts", "xbrl_financials", "tdnet_pdf_documents"} <= {t.name for t in _tables()}


def test_xbrl_columns_are_exact_and_portable():
    bad = [f"{t.name}.{c.name}: {c.type!r}" for t in _tables() for c in t.columns
           if isinstance(c.type, (Float, JSON)) or c.computed is not None]
    assert not bad, f"XBRL の表に Float・JSON・計算列を使わない。金額は Numeric、入れ子は縦持ちの行にする: {bad}"


def test_xbrl_indexes_are_not_partial():
    bad = [f"{t.name}.{i.name}" for t in _tables() for i in t.indexes
           if any(i.dialect_options[d].get("where") is not None for d in ("sqlite", "postgresql"))]
    assert not bad, f"XBRL の表に部分索引（WHERE 付き）を張らない。Postgres に移せる形に保つ: {bad}"


def test_xbrl_foreign_keys_stay_inside_the_group():
    bad = [f"{t.name}.{fk.parent.name} → {fk.target_fullname}" for t in _tables() for fk in t.foreign_keys
           if not fk.column.table.name.startswith(GROUP)]
    assert not bad, (
        f"XBRL の表から外の表へ外部キーを張らない: {bad}。"
        "stocks などは列の info={'ref': 'stocks.code'} で宣言する（tests/nonfunctional/test_model_values.py が見る）"
    )


def test_the_only_view_is_xbrl_statement_values():
    from app.db import engine
    from app.xbrl.statement_values import VIEW_NAME

    with engine.connect() as conn:
        views = [r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'view' ORDER BY name"))]
    assert views == [VIEW_NAME], (
        f"init_db が作るビューは {VIEW_NAME} だけにする: {views}。"
        "定義が変わったら作り直す仕組みは app/db.py にこのビューの分しか無い"
    )
