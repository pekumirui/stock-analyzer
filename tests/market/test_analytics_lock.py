from __future__ import annotations

import io
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))

from alert_patterns import should_page
from app.db import apply_sqlite_pragmas, upsert
from app.market.analytics import compute_earnings_events, compute_indicators
from app.models import Base, DailyPrice, EarningsEvent, Indicator, Statement, Stock, Topix


def _fail(msg) -> None:
    raise SystemExit(msg)


def _engine(path: Path, timeout_s: float):
    eng = create_engine(
        f"sqlite:///{path}",
        future=True,
        poolclass=NullPool,
        connect_args={"timeout": timeout_s},
    )

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_connection, connection_record):
        apply_sqlite_pragmas(dbapi_connection)
        cur = dbapi_connection.cursor()
        try:
            cur.execute(f"PRAGMA busy_timeout={int(timeout_s * 1000)}")
        finally:
            cur.close()

    Base.metadata.create_all(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, future=True)


def _hold(
    path: Path,
    timeout_s: float,
    release: threading.Event,
    started: threading.Event,
    result: dict,
) -> None:
    conn = sqlite3.connect(path, timeout=timeout_s, check_same_thread=False)
    try:
        apply_sqlite_pragmas(conn)
        conn.execute(f"PRAGMA busy_timeout={int(timeout_s * 1000)}")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS lock_hold (id INTEGER)")
        conn.execute("INSERT INTO lock_hold (id) VALUES (1)")
        started.set()
        if not release.wait(10):
            result["holder"] = "timeout"
        else:
            conn.commit()
            result["holder"] = "ok"
    except Exception as exc:
        result["holder"] = f"{type(exc).__name__}: {exc}"
        started.set()
    finally:
        conn.close()


def _seed_market(db) -> None:
    upsert(db, Stock, [
        {"code": "11110", "name": "銘柄A", "product_category": "011"},
        {"code": "22220", "name": "銘柄B", "product_category": "011"},
        {"code": "33330", "name": "銘柄C", "product_category": "011"},
        {"code": "89510", "name": "REIT", "product_category": "013"},
    ])
    day0 = date(2026, 1, 5)
    trading_days = [day0 + timedelta(days=i) for i in range(70) if (day0 + timedelta(days=i)).weekday() < 5]
    topix_rows = []
    price_rows = []
    for idx, d in enumerate(trading_days):
        t_close = 2500.0 + idx * 2.0
        topix_rows.append({"date": d, "open": t_close - 1.0, "high": t_close + 2.0, "low": t_close - 2.0, "close": t_close})
        for code, base, step in (("11110", 100.0, 1.0), ("22220", 200.0, 0.5), ("33330", 300.0, -0.3), ("89510", 500.0, 0.1)):
            c = base + idx * step
            price_rows.append({
                "code": code,
                "date": d,
                "open": c - 0.5,
                "high": c + 1.0,
                "low": c - 1.0,
                "close": c,
                "volume": 10_000.0 + idx * 10,
                "turnover": c * (10_000.0 + idx * 10),
                "adj_factor": 1.0,
                "adj_open": c - 0.5,
                "adj_high": c + 1.0,
                "adj_low": c - 1.0,
                "adj_close": c,
                "adj_volume": 10_000.0 + idx * 10,
            })
    upsert(db, Topix, topix_rows)
    upsert(db, DailyPrice, price_rows)
    upsert(db, Indicator, [
        {"code": "11110", "date": date(2025, 1, 6), "close": 1.0},
        {"code": "11110", "date": trading_days[-1], "close": 9999.0},
        {"code": "22220", "date": date(2025, 1, 6), "close": 2.0},
        {"code": "89510", "date": trading_days[-1], "close": 500.0},
        {"code": "99990", "date": trading_days[-1], "close": 9.0},
    ])
    stmts = [
        {
            "disclosure_no": "D001", "code": "11110",
            "disclosed_date": trading_days[5], "disclosed_time": "16:00:00",
            "type_of_period": "1Q", "type_of_document": "1QFinancialStatements_Consolidated_JP",
            "fiscal_year_end": date(2026, 3, 31), "is_revision": False,
        },
        {
            "disclosure_no": "D002", "code": "11110",
            "disclosed_date": trading_days[20], "disclosed_time": "16:00:00",
            "type_of_period": "2Q", "type_of_document": "2QFinancialStatements_Consolidated_JP",
            "fiscal_year_end": date(2026, 3, 31), "is_revision": False,
        },
        {
            "disclosure_no": "D003", "code": "22220",
            "disclosed_date": trading_days[8], "disclosed_time": "16:00:00",
            "type_of_period": "1Q", "type_of_document": "1QFinancialStatements_Consolidated_JP",
            "fiscal_year_end": date(2026, 3, 31), "is_revision": False,
        },
        {
            "disclosure_no": "D004", "code": "22220",
            "disclosed_date": trading_days[15], "disclosed_time": "16:00:00",
            "type_of_period": "FY", "type_of_document": "EarnForecastRevision",
            "fiscal_year_end": date(2026, 3, 31), "is_revision": True,
        },
        {
            "disclosure_no": "D005", "code": "33330",
            "disclosed_date": trading_days[10], "disclosed_time": "16:00:00",
            "type_of_period": "3Q", "type_of_document": "3QFinancialStatements_Consolidated_JP",
            "fiscal_year_end": date(2026, 3, 31), "is_revision": False,
        },
    ]
    upsert(db, Statement, stmts)
    upsert(db, EarningsEvent, [
        {"code": "11110", "disclosed_date": trading_days[5], "base_date": trading_days[5], "base_price": 1.0, "return_1d": -99.0},
        {"code": "22220", "disclosed_date": trading_days[8], "base_date": trading_days[8], "base_price": 1.0, "return_1d": -99.0},
    ])


def _indicator_snapshot(db) -> list[tuple]:
    return sorted(
        (
            r.code, r.date, r.close, r.ma50, r.ma150, r.ma200, r.ma200_slope_1m,
            r.high_52w, r.low_52w, r.rs_raw, r.rs_rank, r.stage, r.avg_volume_50,
        )
        for r in db.query(Indicator).all()
    )


def _event_snapshot(db) -> list[tuple]:
    return sorted(
        (
            r.code, r.disclosed_date, r.base_date, r.base_price,
            r.return_1d, r.return_5d, r.return_20d, r.return_60d, r.return_to_date,
            r.alpha_1d, r.alpha_5d, r.alpha_20d, r.alpha_60d, r.alpha_to_date,
            r.disclosed_time, r.is_first, r.next_disclosed_date, r.end_date,
            r.return_to_next, r.alpha_to_next,
        )
        for r in db.query(EarningsEvent).all()
    )


def _baseline_snapshots() -> tuple[list[tuple], list[tuple]]:
    path = Path(tempfile.mkdtemp(prefix="analytics-base-")) / "stock.db"
    eng, Session = _engine(path, 1.0)
    db = Session()
    try:
        _seed_market(db)
        compute_indicators(db, keep_days=20, chunk_size=5, codes_per_chunk=1)
        compute_earnings_events(db, codes_per_chunk=1, chunk_size=1)
        return _indicator_snapshot(db), _event_snapshot(db)
    finally:
        db.close()
        eng.dispose()


def test_compute_indicators_retries_when_other_writer_outlasts_busy_timeout() -> None:
    want_ind, _ = _baseline_snapshots()
    path = Path(tempfile.mkdtemp(prefix="ind-lock-ok-")) / "stock.db"
    timeout_s = 0.2
    eng, Session = _engine(path, timeout_s)
    db = Session()
    release = threading.Event()
    started = threading.Event()
    result: dict = {}
    sleeps: list[float] = []

    def sleeper(delay: float) -> None:
        sleeps.append(delay)
        release.set()
        time.sleep(delay)

    t = threading.Thread(target=_hold, args=(path, timeout_s, release, started, result))
    try:
        got = int(db.execute(text("PRAGMA busy_timeout")).scalar())
        db.commit()
        if got > 1000:
            _fail(f"busy_timeout stayed at {got}")
        _seed_market(db)
        t.start()
        if not started.wait(2):
            _fail(f"holder did not lock: {result!r}")
        t0 = time.monotonic()
        buf = io.StringIO()
        with redirect_stdout(buf):
            compute_indicators(
                db, keep_days=20, chunk_size=5, codes_per_chunk=1,
                attempts=4, sleep=sleeper, lock_sleep_s=0.05, lock_sleep_cap_s=0.05,
            )
        waited = time.monotonic() - t0
        out = buf.getvalue()
        if waited < timeout_s * 0.6:
            _fail(f"did not wait for the lock: {waited:.3f}s")
        if not sleeps:
            _fail(f"finished without a locked retry: {out!r}")
        if "sync_indicators locked" not in out:
            _fail(f"missing retry log: {out!r}")
        for ln in out.splitlines():
            if "locked" in ln and should_page("batch", ln):
                _fail(f"retry log must not page: {ln!r}")
        actual = _indicator_snapshot(db)
        if actual != want_ind:
            _fail(f"indicators mismatch after lock retry: {len(actual)} != {len(want_ind)}")
        codes = {r[0] for r in actual}
        if "89510" in codes or "99990" in codes:
            _fail(f"stale codes remained: {codes}")
    finally:
        release.set()
        if t.ident is not None:
            t.join(timeout=3)
        db.close()
        eng.dispose()
    if result.get("holder") != "ok":
        _fail(f"holder: {result!r}")


def test_compute_indicators_rerun_after_partial_lock_failure_matches_clean_run() -> None:
    want_ind, _ = _baseline_snapshots()
    path = Path(tempfile.mkdtemp(prefix="ind-partial-")) / "stock.db"
    timeout_s = 0.15
    eng, Session = _engine(path, timeout_s)
    db = Session()
    release = threading.Event()
    started = threading.Event()
    result: dict = {}
    sleeps: list[float] = []
    t = threading.Thread(target=_hold, args=(path, timeout_s, release, started, result))
    try:
        _seed_market(db)
        orig_commit = db.commit
        writes_committed = {"n": 0}
        locked_once = {"done": False}

        def lock_after_first_chunk() -> None:
            orig_commit()
            if db.query(Indicator).filter(Indicator.code == "11110", Indicator.date == date(2025, 1, 6)).count() == 0:
                writes_committed["n"] += 1
                if not locked_once["done"] and writes_committed["n"] >= 2:
                    locked_once["done"] = True
                    t.start()
                    if not started.wait(2):
                        _fail(f"holder did not lock: {result!r}")

        buf = io.StringIO()
        db.commit = lock_after_first_chunk
        try:
            with redirect_stdout(buf):
                compute_indicators(
                    db, keep_days=20, chunk_size=5, codes_per_chunk=1,
                    attempts=2, sleep=lambda d: sleeps.append(d),
                    lock_sleep_s=0.02, lock_sleep_cap_s=0.02,
                )
        except OperationalError as exc:
            if "locked" not in str(exc).lower():
                _fail(exc)
        else:
            _fail("lock that outlasts retries must raise OperationalError")
        finally:
            db.commit = orig_commit

        if len(sleeps) != 1:
            _fail(f"expected 1 retry sleep before giving up, got {sleeps}")
        partial = _indicator_snapshot(db)
        if partial == want_ind:
            _fail("partial run unexpectedly matched full result before retry")

        release.set()
        t.join(timeout=3)
        if result.get("holder") != "ok":
            _fail(f"holder: {result!r}")

        compute_indicators(db, keep_days=20, chunk_size=5, codes_per_chunk=1)
        after = _indicator_snapshot(db)
        if after != want_ind:
            _fail(f"rerun from partial state diverged: {len(after)} != {len(want_ind)}")
    finally:
        release.set()
        if t.ident is not None:
            t.join(timeout=3)
        db.close()
        eng.dispose()


def test_compute_indicators_drop_stale_codes_retries_on_lock() -> None:
    want_ind, _ = _baseline_snapshots()
    path = Path(tempfile.mkdtemp(prefix="ind-drop-lock-")) / "stock.db"
    timeout_s = 0.15
    eng, Session = _engine(path, timeout_s)
    db = Session()
    release = threading.Event()
    started = threading.Event()
    result: dict = {}
    sleeps: list[float] = []
    t = threading.Thread(target=_hold, args=(path, timeout_s, release, started, result))
    try:
        _seed_market(db)
        compute_indicators(db, keep_days=20, chunk_size=5, codes_per_chunk=1)
        upsert(db, Indicator, [{"code": "99990", "date": date(2026, 2, 2), "close": 9.0}])
        t.start()
        if not started.wait(2):
            _fail(f"holder did not lock: {result!r}")

        def sleeper(delay: float) -> None:
            sleeps.append(delay)
            release.set()
            time.sleep(delay)

        buf = io.StringIO()
        with redirect_stdout(buf):
            compute_indicators(
                db, keep_days=20, chunk_size=5, codes_per_chunk=1,
                attempts=4, sleep=sleeper, lock_sleep_s=0.05, lock_sleep_cap_s=0.05,
            )
        out = buf.getvalue()
        if not sleeps or "compute_indicators locked" not in out:
            _fail(f"drop phase did not retry lock: sleeps={sleeps} out={out!r}")
        for ln in out.splitlines():
            if "locked" in ln and should_page("batch", ln):
                _fail(f"retry log must not page: {ln!r}")
        if _indicator_snapshot(db) != want_ind:
            _fail("stale code was not dropped cleanly")
    finally:
        release.set()
        if t.ident is not None:
            t.join(timeout=3)
        db.close()
        eng.dispose()
    if result.get("holder") != "ok":
        _fail(f"holder: {result!r}")


def test_compute_earnings_events_retries_when_other_writer_outlasts_busy_timeout() -> None:
    _, want_ev = _baseline_snapshots()
    path = Path(tempfile.mkdtemp(prefix="ev-lock-ok-")) / "stock.db"
    timeout_s = 0.2
    eng, Session = _engine(path, timeout_s)
    db = Session()
    release = threading.Event()
    started = threading.Event()
    result: dict = {}
    sleeps: list[float] = []

    def sleeper(delay: float) -> None:
        sleeps.append(delay)
        release.set()
        time.sleep(delay)

    t = threading.Thread(target=_hold, args=(path, timeout_s, release, started, result))
    try:
        got = int(db.execute(text("PRAGMA busy_timeout")).scalar())
        db.commit()
        if got > 1000:
            _fail(f"busy_timeout stayed at {got}")
        _seed_market(db)
        t.start()
        if not started.wait(2):
            _fail(f"holder did not lock: {result!r}")
        t0 = time.monotonic()
        buf = io.StringIO()
        with redirect_stdout(buf):
            compute_earnings_events(
                db, codes_per_chunk=1, chunk_size=1,
                attempts=4, sleep=sleeper, lock_sleep_s=0.05, lock_sleep_cap_s=0.05,
            )
        waited = time.monotonic() - t0
        out = buf.getvalue()
        if waited < timeout_s * 0.6:
            _fail(f"did not wait for the lock: {waited:.3f}s")
        if not sleeps:
            _fail(f"finished without a locked retry: {out!r}")
        if "compute_earnings_events locked" not in out:
            _fail(f"missing retry log: {out!r}")
        for ln in out.splitlines():
            if "locked" in ln and should_page("batch", ln):
                _fail(f"retry log must not page: {ln!r}")
        actual = _event_snapshot(db)
        if actual != want_ev:
            _fail(f"earnings_events mismatch after lock retry: {actual} != {want_ev}")
    finally:
        release.set()
        if t.ident is not None:
            t.join(timeout=3)
        db.close()
        eng.dispose()
    if result.get("holder") != "ok":
        _fail(f"holder: {result!r}")


def test_compute_earnings_events_rerun_after_partial_lock_failure_matches_clean_run() -> None:
    _, want_ev = _baseline_snapshots()
    path = Path(tempfile.mkdtemp(prefix="ev-partial-")) / "stock.db"
    timeout_s = 0.15
    eng, Session = _engine(path, timeout_s)
    db = Session()
    release = threading.Event()
    started = threading.Event()
    result: dict = {}
    sleeps: list[float] = []
    t = threading.Thread(target=_hold, args=(path, timeout_s, release, started, result))
    try:
        _seed_market(db)
        orig_commit = db.commit
        locked_once = {"done": False}
        commits = {"n": 0}

        def lock_after_first_event_write() -> None:
            orig_commit()
            commits["n"] += 1
            if not locked_once["done"] and commits["n"] >= 2:
                locked_once["done"] = True
                t.start()
                if not started.wait(2):
                    _fail(f"holder did not lock: {result!r}")

        buf = io.StringIO()
        db.commit = lock_after_first_event_write
        try:
            with redirect_stdout(buf):
                compute_earnings_events(
                    db, codes_per_chunk=1, chunk_size=1,
                    attempts=2, sleep=lambda d: sleeps.append(d),
                    lock_sleep_s=0.02, lock_sleep_cap_s=0.02,
                )
        except OperationalError as exc:
            if "locked" not in str(exc).lower():
                _fail(exc)
        else:
            _fail("lock that outlasts retries must raise OperationalError")
        finally:
            db.commit = orig_commit

        if len(sleeps) != 1:
            _fail(f"expected 1 retry sleep before giving up, got {sleeps}")
        partial = _event_snapshot(db)
        if partial == want_ev:
            _fail("partial run unexpectedly matched full result before retry")

        release.set()
        t.join(timeout=3)
        if result.get("holder") != "ok":
            _fail(f"holder: {result!r}")

        compute_earnings_events(db, codes_per_chunk=1, chunk_size=1)
        after = _event_snapshot(db)
        if after != want_ev:
            _fail(f"rerun from partial state diverged: {after} != {want_ev}")
    finally:
        release.set()
        if t.ident is not None:
            t.join(timeout=3)
        db.close()
        eng.dispose()


def test_analytics_writes_do_not_retry_non_lock_error() -> None:
    path = Path(tempfile.mkdtemp(prefix="analytics-nonlock-")) / "stock.db"
    eng, Session = _engine(path, 1.0)
    db = Session()
    sleeps: list[float] = []
    try:
        _seed_market(db)
        err = OperationalError("INSERT", {}, sqlite3.OperationalError("no such table: indicators"))
        with patch("app.market.analytics.upsert", side_effect=err):
            try:
                compute_indicators(
                    db, keep_days=20, chunk_size=5, codes_per_chunk=1,
                    attempts=4, sleep=lambda d: sleeps.append(d),
                )
            except OperationalError as exc:
                if "no such table" not in str(exc):
                    _fail(exc)
            else:
                _fail("non-lock OperationalError must propagate from compute_indicators")
        if sleeps:
            _fail(f"retried non-lock error in compute_indicators: {sleeps}")

        with patch("app.market.analytics.upsert", side_effect=err):
            try:
                compute_earnings_events(
                    db, codes_per_chunk=1, chunk_size=1,
                    attempts=4, sleep=lambda d: sleeps.append(d),
                )
            except OperationalError as exc:
                if "no such table" not in str(exc):
                    _fail(exc)
            else:
                _fail("non-lock OperationalError must propagate from compute_earnings_events")
        if sleeps:
            _fail(f"retried non-lock error in compute_earnings_events: {sleeps}")
    finally:
        db.close()
        eng.dispose()
