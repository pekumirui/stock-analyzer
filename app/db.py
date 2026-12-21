from itertools import groupby
from pathlib import Path
import re
import threading
import time

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from .config import DATABASE_URL
from .models import Base


def sqlite_connect_args(url: str) -> dict[str, float]:
    if not str(url).startswith("sqlite"):
        return {}
    return {"timeout": 30.0}


def sqlite_engine_kwargs(url: str) -> dict:
    if not str(url).startswith("sqlite"):
        return {}
    kwargs: dict = {"connect_args": sqlite_connect_args(url)}
    if ":memory:" not in str(url):
        kwargs["poolclass"] = NullPool
    return kwargs


def apply_sqlite_pragmas(dbapi_connection, connection_record=None) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


engine = create_engine(DATABASE_URL, future=True, **sqlite_engine_kwargs(DATABASE_URL))
SessionLocal = sessionmaker(bind=engine, autoflush=False, future=True)

if str(DATABASE_URL).startswith("sqlite"):
    event.listens_for(engine, "connect")(apply_sqlite_pragmas)


_data_version_lock = threading.Lock()
_data_version_watch: dict = {"engine": None, "generation": 0}


def data_version() -> tuple[int, int] | None:
    if engine.dialect.name != "sqlite" or engine.url.database in (None, "", ":memory:"):
        return None
    with _data_version_lock:
        if _data_version_watch["engine"] is None:
            _data_version_watch["engine"] = create_engine(
                engine.url, future=True, poolclass=StaticPool,
                connect_args={**sqlite_connect_args(str(engine.url)), "check_same_thread": False})
        with _data_version_watch["engine"].connect() as conn:
            return _data_version_watch["generation"], conn.exec_driver_sql("PRAGMA data_version").scalar()


@event.listens_for(engine, "engine_disposed")
def _forget_data_version(_engine) -> None:
    with _data_version_lock:
        if _data_version_watch["engine"] is not None:
            _data_version_watch["engine"].dispose()
        _data_version_watch["engine"] = None
        _data_version_watch["generation"] += 1


def sqlite_readonly_engine(path: Path | str, timeout: float = 8.0):
    url = f"sqlite:///file:{Path(path).resolve().as_posix()}?mode=ro&uri=true"
    return create_engine(url, future=True, poolclass=NullPool, connect_args={"timeout": timeout})


LOCK_MARKERS = ("database is locked", "database is busy")
ALREADY_EXISTS_MARKERS = ("already exists",)
WRITE_LOCK_ATTEMPTS = 6
WRITE_LOCK_SLEEP_S = 0.05
WRITE_LOCK_SLEEP_CAP_S = 2.0
SCHEMA_DDL_ATTEMPTS = 4


def is_sqlite_lock(exc: BaseException) -> bool:
    msg = str(exc).lower()
    orig = getattr(exc, "orig", None)
    if orig is not None:
        msg = f"{msg} {orig}".lower()
    return any(marker in msg for marker in LOCK_MARKERS)


def is_already_exists(exc: BaseException) -> bool:
    msg = str(exc).lower()
    orig = getattr(exc, "orig", None)
    if orig is not None:
        msg = f"{msg} {orig}".lower()
    return any(marker in msg for marker in ALREADY_EXISTS_MARKERS)


def run_sqlite_write(db, fn, *, attempts: int = WRITE_LOCK_ATTEMPTS):
    delay = WRITE_LOCK_SLEEP_S
    for attempt in range(1, attempts + 1):
        try:
            result = fn()
            db.commit()
            return result
        except OperationalError as exc:
            db.rollback()
            if not is_sqlite_lock(exc) or attempt >= attempts:
                raise
            time.sleep(delay)
            delay = min(delay * 2, WRITE_LOCK_SLEEP_CAP_S)
        except Exception:
            db.rollback()
            raise


class SchemaMismatch(RuntimeError):
    pass


WRITE_CHUNK_SIZE = 50_000
_TABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def insert_absent(db: Session, model, row: dict) -> bool:
    table = model.__table__
    keys = [c.name for c in table.primary_key.columns]
    result = db.execute(
        sqlite_insert(table).on_conflict_do_nothing(index_elements=keys),
        [row],
    )
    return (result.rowcount or 0) > 0


def upsert(db: Session, model, rows: list[dict], *, commit: bool = True) -> None:
    if not rows:
        return
    table = model.__table__
    keys = [c.name for c in table.primary_key.columns]
    for cols, grp in groupby(rows, key=lambda r: tuple(sorted(r))):
        ins = sqlite_insert(table)
        upd = {c: ins.excluded[c] for c in cols if c not in keys}
        stmt = (ins.on_conflict_do_update(index_elements=keys, set_=upd) if upd
                else ins.on_conflict_do_nothing(index_elements=keys))
        db.execute(stmt, list(grp))
    if commit:
        db.commit()


def delete_all_chunked(
    db: Session, model, *, chunk_size: int = WRITE_CHUNK_SIZE,
) -> int:
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    name = model.__table__.name
    if not _TABLE_NAME_RE.fullmatch(name):
        raise ValueError(f"unsafe table name: {name!r}")
    sql = text(
        f"DELETE FROM {name} WHERE rowid IN (SELECT rowid FROM {name} LIMIT :n)"
    )
    deleted = 0
    while True:
        n = db.execute(sql, {"n": chunk_size}).rowcount or 0
        db.commit()
        db.expire_all()
        if n <= 0:
            break
        deleted += n
    return deleted


def missing_columns() -> dict[str, list[str]]:
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    out: dict[str, list[str]] = {}
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        lack = [c.name for c in table.columns if c.name not in have]
        if lack:
            out[table.name] = lack
    return out


def migrate_add_columns(verbose: bool = True) -> int:
    lacks = missing_columns()
    if not lacks:
        return 0
    n = 0
    tables = {t.name: t for t in Base.metadata.sorted_tables}
    with engine.begin() as conn:
        for tname, cols in lacks.items():
            for cname in cols:
                col = tables[tname].columns[cname]
                ddl = col.type.compile(engine.dialect)
                default_sql = _server_default_sql(col)
                if default_sql:
                    ddl = f"{ddl} DEFAULT {default_sql}"
                conn.execute(text(f'ALTER TABLE {tname} ADD COLUMN "{cname}" {ddl}'))
                if verbose:
                    print(f"  列を追加: {tname}.{cname} ({ddl})")
                n += 1
    return n


XBRL_FINANCIALS_UNIQUE_COLS = (
    "filing_id",
    "std_item_id",
    "is_consolidated",
    "period_end",
    "value_kind",
    "range_side",
    "target_period",
)


def _xbrl_financials_unique_indexes(conn) -> list[dict]:
    rows = conn.execute(text("PRAGMA index_list('xbrl_financials')")).fetchall()
    out = []
    for row in rows:
        name = row[1]
        unique = row[2]
        origin = row[3] if len(row) > 3 else ""
        if not unique:
            continue
        cols = [
            r[2]
            for r in conn.execute(text(f'PRAGMA index_info("{name}")')).fetchall()
        ]
        out.append({"name": name, "origin": origin, "cols": cols})
    return out


def migrate_xbrl_financials_source_layer() -> int:
    insp = inspect(engine)
    if "xbrl_financials" not in insp.get_table_names():
        return 0
    cols = {c["name"] for c in insp.get_columns("xbrl_financials")}
    if "source_layer" not in cols:
        return 0
    elem_tables = insp.get_table_names()
    if "xbrl_elements" not in elem_tables:
        return 0
    with engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE xbrl_financials SET source_layer = CASE "
                "WHEN ("
                "  SELECT namespace_key FROM xbrl_elements"
                "  WHERE xbrl_elements.id = xbrl_financials.source_element_id"
                ") = 'tse-ed-t' THEN 'summary' "
                "WHEN source_element_id IS NOT NULL THEN 'primary' "
                "ELSE source_layer END "
                "WHERE source_layer IS NULL"
            )
        )
        return int(result.rowcount or 0)


def migrate_xbrl_filings_disclosure_no() -> int:
    with engine.begin() as conn:
        result = conn.execute(text(
            "UPDATE xbrl_filings SET disclosure_no = CASE source "
            "WHEN 'tdnet' THEN substr(doc_id, -14) WHEN 'tdnet_pdf' THEN doc_id END "
            "WHERE disclosure_no IS NULL AND source IN ('tdnet', 'tdnet_pdf')"
        ))
        return int(result.rowcount or 0)


def migrate_xbrl_elements_is_custom() -> dict[str, int]:
    from app.xbrl.parser import namespace_is_standard

    out = {"to_custom": 0, "to_standard": 0}
    if "xbrl_elements" not in inspect(engine).get_table_names():
        return out
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT DISTINCT namespace_key, namespace_uri, is_custom FROM xbrl_elements"
        )).fetchall()
        for key, uri, is_custom in rows:
            want = not namespace_is_standard(key, uri)
            if bool(is_custom) == want:
                continue
            n = conn.execute(
                text("UPDATE xbrl_elements SET is_custom = :c "
                     "WHERE namespace_key = :k AND namespace_uri = :u AND is_custom = :old"),
                {"c": want, "k": key, "u": uri, "old": is_custom},
            ).rowcount or 0
            out["to_custom" if want else "to_standard"] += int(n)
    return out


def migrate_xbrl_financials_unique() -> bool:
    insp = inspect(engine)
    if "xbrl_financials" not in insp.get_table_names():
        return False
    wanted = list(XBRL_FINANCIALS_UNIQUE_COLS)
    with engine.begin() as conn:
        indexes = _xbrl_financials_unique_indexes(conn)
        if any(idx["cols"] == wanted for idx in indexes):
            conn.execute(
                text(
                    "UPDATE xbrl_financials SET target_period = COALESCE("
                    "NULLIF(target_period, ''), NULLIF(period_type, ''), 'FY') "
                    "WHERE target_period IS NULL OR target_period = ''"
                )
            )
            return False
        stale = [
            idx for idx in indexes
            if idx["cols"] != ["id"]
            and "filing_id" in idx["cols"]
            and "value_kind" not in idx["cols"]
        ]
        if not stale:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_xbrl_financials_key "
                    "ON xbrl_financials ("
                    "filing_id, std_item_id, is_consolidated, period_end, "
                    "value_kind, range_side, target_period)"
                )
            )
            return True
        table_constraint = any(idx["origin"] == "u" for idx in stale)
        if not table_constraint:
            for idx in stale:
                conn.execute(text(f'DROP INDEX IF EXISTS "{idx["name"]}"'))
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_xbrl_financials_key "
                    "ON xbrl_financials ("
                    "filing_id, std_item_id, is_consolidated, period_end, "
                    "value_kind, range_side, target_period)"
                )
            )
            conn.execute(
                text(
                    "UPDATE xbrl_financials SET target_period = COALESCE("
                    "NULLIF(target_period, ''), NULLIF(period_type, ''), 'FY') "
                    "WHERE target_period IS NULL OR target_period = ''"
                )
            )
            return True
        _recreate_xbrl_financials_table(conn)
        return True


def _recreate_xbrl_financials_table(conn) -> None:
    from app.models import XbrlFinancial

    old_cols = [
        r[1] for r in conn.execute(text("PRAGMA table_info(xbrl_financials)")).fetchall()
    ]
    conn.execute(text("ALTER TABLE xbrl_financials RENAME TO xbrl_financials__old"))
    for row in conn.execute(text("PRAGMA index_list('xbrl_financials__old')")).fetchall():
        name = row[1]
        if name in (
            "uq_xbrl_financials_key",
            "idx_xbrl_financials_lookup",
            "idx_xbrl_financials_gp_cover",
        ):
            conn.execute(text(f'DROP INDEX IF EXISTS "{name}"'))
    XbrlFinancial.__table__.create(bind=conn)
    new_cols = [
        r[1] for r in conn.execute(text("PRAGMA table_info(xbrl_financials)")).fetchall()
    ]
    shared = [c for c in new_cols if c in old_cols and c != "id"]
    select_bits = []
    for c in shared:
        ident = '"' + c.replace('"', '""') + '"'
        if c == "target_period":
            select_bits.append(
                f"COALESCE(NULLIF({ident}, ''), NULLIF(\"period_type\", ''), 'FY')"
            )
        elif c == "value_kind":
            select_bits.append(f"COALESCE(NULLIF({ident}, ''), 'actual')")
        elif c == "range_side":
            select_bits.append(f"COALESCE(NULLIF({ident}, ''), 'point')")
        else:
            select_bits.append(ident)
    dest_sql = ", ".join('"' + c.replace('"', '""') + '"' for c in shared)
    src_sql = ", ".join(select_bits)
    conn.execute(
        text(
            f"INSERT INTO xbrl_financials ({dest_sql}) "
            f"SELECT {src_sql} FROM xbrl_financials__old"
        )
    )
    conn.execute(text("DROP TABLE xbrl_financials__old"))


FIN_MODELS_UNIQUE_COLS = ("code", "model_key", "revision")


def migrate_fin_models_series() -> bool:
    from app.models import FinModel

    insp = inspect(engine)
    if "fin_models" not in insp.get_table_names():
        return False
    wanted = list(FIN_MODELS_UNIQUE_COLS)
    with engine.begin() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(fin_models)")).fetchall()]
        unique_cols: list[list[str]] = []
        for row in conn.execute(text("PRAGMA index_list('fin_models')")).fetchall():
            if not row[2]:
                continue
            iname = row[1]
            icols = [c[2] for c in conn.execute(text(f'PRAGMA index_info("{iname}")')).fetchall()]
            unique_cols.append(icols)
        if "model_key" in cols and wanted in unique_cols:
            return False
        conn.execute(text("ALTER TABLE fin_models RENAME TO fin_models__old"))
        FinModel.__table__.create(bind=conn)
        has_key = "model_key" in cols
        key_expr = "COALESCE(NULLIF(model_key, ''), 'default')" if has_key else "'default'"
        has_author = "author_ai" in cols
        author_expr = "author_ai" if has_author else "NULL"
        conn.execute(
            text(
                "INSERT INTO fin_models (code, model_key, revision, author_ai, doc_json, doc_hash, saved_at) "
                f"SELECT code, {key_expr}, revision, {author_expr}, doc_json, doc_hash, saved_at "
                "FROM fin_models__old"
            )
        )
        conn.execute(text("DROP TABLE fin_models__old"))
        return True


LIMIT_MOVE_REASONS_AUTHOR_COLS = ("ai_vendor", "ai_model", "ai_version", "author_ai")


def migrate_limit_move_reasons_drop_author() -> bool:
    from app.models import LimitMoveReason

    insp = inspect(engine)
    if "limit_move_reasons" not in insp.get_table_names():
        return False
    with engine.begin() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(limit_move_reasons)")).fetchall()]
        if not any(c in cols for c in LIMIT_MOVE_REASONS_AUTHOR_COLS):
            return False
        conn.execute(text("ALTER TABLE limit_move_reasons RENAME TO limit_move_reasons__old"))
        conn.execute(text('DROP INDEX IF EXISTS "ix_limit_move_reasons_date_code"'))
        LimitMoveReason.__table__.create(bind=conn)
        conn.execute(
            text(
                "INSERT INTO limit_move_reasons (id, code, date, side, reason, sources_json, doc_hash, saved_at) "
                "SELECT id, code, date, side, reason, sources_json, doc_hash, saved_at "
                "FROM limit_move_reasons__old"
            )
        )
        conn.execute(text("DROP TABLE limit_move_reasons__old"))
        return True


def _server_default_sql(col) -> str | None:
    default = col.server_default
    if default is None or default.arg is None:
        return None
    arg = default.arg
    if isinstance(arg, str):
        return "'" + arg.replace("'", "''") + "'"
    return str(arg)


_OBSOLETE_INDEXES = ("idx_xbrl_financials_lookup", "idx_xbrl_filings_id_cover", "idx_xbrl_filings_standard_cover")


def _sqlite_index_names(conn) -> dict[str, set[str]]:
    rows = conn.execute(
        text("SELECT tbl_name, name FROM sqlite_master WHERE type='index' AND name IS NOT NULL")
    ).fetchall()
    out: dict[str, set[str]] = {}
    for tbl, name in rows:
        out.setdefault(tbl, set()).add(name)
    return out


def ensure_indexes() -> None:
    with engine.connect() as conn:
        existing = _sqlite_index_names(conn)
    lacks = missing_columns()
    created_tables: set[str] = set()
    for table in Base.metadata.sorted_tables:
        have = existing.get(table.name, set())
        for idx in table.indexes:
            if idx.name in have or any(c.name in lacks.get(table.name, ()) for c in idx.columns):
                continue
            created_tables.add(table.name)
            try:
                idx.create(bind=engine)
            except OperationalError as exc:
                if not is_already_exists(exc):
                    raise
    created_tables.update(_drop_obsolete_indexes())
    for name in sorted(created_tables):
        with engine.begin() as conn:
            conn.execute(text(f'ANALYZE "{name}"'))


def _drop_obsolete_indexes() -> set[str]:
    dropped: set[str] = set()
    with engine.begin() as conn:
        for name in _OBSOLETE_INDEXES:
            row = conn.execute(
                text("SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=:n"),
                {"n": name},
            ).fetchone()
            conn.execute(text(f'DROP INDEX IF EXISTS "{name}"'))
            if row:
                dropped.add(row[0])
    return dropped


MONTHLY_LIST_VERSION = "monthly_list"
_MONTHLY_LIST_TABLES = (
    "monthly_tables",
    "monthly_elements",
    "monthly_values",
    "monthly_issuers",
    "stocks",
)
_TRIGGER_EVENTS = (("INSERT", "ai"), ("UPDATE", "au"), ("DELETE", "ad"))


def monthly_list_version(db: Session) -> int:
    row = db.execute(
        text("SELECT version FROM data_versions WHERE name = :name"),
        {"name": MONTHLY_LIST_VERSION},
    ).scalar()
    return int(row or 0)


def ensure_data_versions() -> None:
    for attempt in range(1, SCHEMA_DDL_ATTEMPTS + 1):
        try:
            _ensure_data_versions_once()
            break
        except OperationalError as exc:
            if not is_already_exists(exc) or attempt >= SCHEMA_DDL_ATTEMPTS:
                raise
    from .monthly.list_cache import clear as clear_monthly_list_cache
    clear_monthly_list_cache()


def _ensure_data_versions_once() -> None:
    for table in _MONTHLY_LIST_TABLES:
        if not _TABLE_NAME_RE.fullmatch(table):
            raise ValueError(f"unsafe table name: {table!r}")
    bump = (
        "INSERT INTO data_versions (name, version) VALUES "
        f"('{MONTHLY_LIST_VERSION}', 1) "
        "ON CONFLICT(name) DO UPDATE SET version = version + 1"
    )
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS data_versions ("
            "name TEXT PRIMARY KEY, version INTEGER NOT NULL DEFAULT 0)"
        ))
        for table in _MONTHLY_LIST_TABLES:
            for event, suffix in _TRIGGER_EVENTS:
                name = f"trg_{table}_{suffix}_monthly_list"
                conn.execute(text(
                    f"CREATE TRIGGER IF NOT EXISTS {name} "
                    f"AFTER {event} ON {table} "
                    f"BEGIN {bump}; END"
                ))


def ensure_views() -> None:
    from .xbrl.statement_values import VIEW_NAME, view_sql

    sql = view_sql()
    for attempt in range(1, SCHEMA_DDL_ATTEMPTS + 1):
        try:
            with engine.begin() as conn:
                row = conn.exec_driver_sql(
                    "SELECT sql FROM sqlite_master WHERE type = 'view' AND name = ?", (VIEW_NAME,)
                ).fetchone()
                if row is not None and row[0] == sql:
                    return
                conn.exec_driver_sql(f"DROP VIEW IF EXISTS {VIEW_NAME}")
                conn.exec_driver_sql(sql)
            return
        except OperationalError as exc:
            if not is_already_exists(exc) or attempt >= SCHEMA_DDL_ATTEMPTS:
                raise


def init_db(strict: bool = False):
    for attempt in range(1, SCHEMA_DDL_ATTEMPTS + 1):
        try:
            Base.metadata.create_all(engine)
            break
        except OperationalError as exc:
            if not is_already_exists(exc) or attempt >= SCHEMA_DDL_ATTEMPTS:
                raise
    ensure_indexes()
    ensure_data_versions()
    ensure_views()
    if strict:
        lacks = missing_columns()
        if lacks:
            detail = "\n".join(f"  {t}: {', '.join(c)}" for t, c in lacks.items())
            raise SchemaMismatch(
                "既存DBのスキーマが古く、以下の列がありません:\n" + detail +
                "\n\n対処法 (どちらか):\n"
                "  A) .\\run.ps1 reset      DBを削除して作り直す (推奨・データは再取得)\n"
                "  B) .\\run.ps1 migrate    列だけ追加して既存データを残す (追加列は空のまま)\n"
            )


def get_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
