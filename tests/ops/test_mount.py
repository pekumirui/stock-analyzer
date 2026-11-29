from __future__ import annotations

import errno
import io
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "monthly"))

from jobs._r2common import (
    MOUNT_RETRIES,
    MOUNT_RETRY_WAIT_SEC,
    MountDisconnected,
    abort_if_disconnected,
    check_mount,
    fail_if_mount_down,
    is_mount_disconnect_error,
    with_mount_retry,
)


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _capture(fn):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fn()
    return rc, buf.getvalue()


def test_disconnect_errnos() -> None:
    if not is_mount_disconnect_error(OSError(errno.ECONNABORTED, "Software caused connection abort")):
        _fail("ECONNABORTED must be a mount disconnect")
    if not is_mount_disconnect_error(OSError(errno.ENOTCONN, "Transport endpoint is not connected")):
        _fail("ENOTCONN must be a mount disconnect")
    stale = getattr(errno, "ESTALE", 116)
    if not is_mount_disconnect_error(OSError(stale, "Stale file handle")):
        _fail("ESTALE must be a mount disconnect")
    if is_mount_disconnect_error(OSError(errno.ENOENT, "No such file or directory")):
        _fail("ENOENT alone is not a FUSE disconnect")
    if is_mount_disconnect_error(ValueError("no")):
        _fail("ValueError is not a disconnect")
    if not is_mount_disconnect_error(MountDisconnected("x")):
        _fail("MountDisconnected is a disconnect")


def test_check_retries_then_raises() -> None:
    sleeps: list[float] = []
    n = {"i": 0}

    def listdir(p: str) -> list[str]:
        n["i"] += 1
        raise OSError(errno.ECONNABORTED, "Software caused connection abort", p)

    try:
        check_mount(
            "/tmp/monthly-not-r2",
            retries=2,
            wait_sec=5.0,
            sleep=sleeps.append,
            listdir=listdir,
        )
    except MountDisconnected as e:
        if "マウント切断" not in str(e) or "Software caused connection abort" not in str(e):
            _fail(f"message {e}")
    else:
        _fail("expected MountDisconnected")
    if n["i"] != 3 or sleeps != [5.0, 5.0]:
        _fail(f"probes={n['i']} sleeps={sleeps}")


def test_check_recovers_after_wait() -> None:
    n = {"i": 0}

    def listdir(p: str) -> list[str]:
        n["i"] += 1
        if n["i"] == 1:
            raise OSError(errno.ECONNABORTED, "Software caused connection abort", p)
        return ["monthly"]

    check_mount("/tmp/x", retries=2, wait_sec=0.0, sleep=lambda _s: None, listdir=listdir)
    if n["i"] != 2:
        _fail(f"recover probes {n['i']}")


def test_check_local_missing_is_oserror() -> None:
    try:
        check_mount("/tmp/stock-analyzer-r2-missing-dest-xyz", retries=0, sleep=lambda _s: None)
    except MountDisconnected:
        _fail("local dest missing must not be MountDisconnected")
    except OSError:
        pass
    else:
        _fail("local dest missing must raise OSError")


def test_with_mount_retry_retries_fn() -> None:
    n = {"i": 0}

    def fn() -> str:
        n["i"] += 1
        if n["i"] == 1:
            raise OSError(errno.ECONNABORTED, "Software caused connection abort", "/x")
        return "ok"

    got = with_mount_retry(
        fn,
        "/tmp/dest",
        retries=0,
        sleep=lambda _s: None,
        listdir=lambda _p: ["ok"],
    )
    if got != "ok" or n["i"] != 2:
        _fail(f"got={got} n={n['i']}")


def test_with_mount_retry_unrelated_oserror() -> None:
    def fn() -> None:
        raise OSError(errno.EACCES, "Permission denied", "/x")

    try:
        with_mount_retry(fn, "/tmp/dest", retries=0, sleep=lambda _s: None, listdir=lambda _p: ["ok"])
    except OSError as e:
        if e.errno != errno.EACCES:
            _fail(f"errno {e.errno}")
    else:
        _fail("EACCES must propagate")


def test_fail_if_mount_down_prints_one_line() -> None:
    rc, out = _capture(
        lambda: fail_if_mount_down(
            "tdnet_monthly_pdf_sidecar",
            "/tmp/x",
            retries=0,
            sleep=lambda _s: None,
            listdir=lambda p: (_ for _ in ()).throw(
                OSError(errno.ECONNABORTED, "Software caused connection abort", p)
            ),
        )
    )
    if rc != 1:
        _fail(f"rc={rc}")
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if len(lines) != 1 or "マウント切断" not in lines[0] or not lines[0].startswith("tdnet_monthly_pdf_sidecar "):
        _fail(f"one line: {out!r}")
    if "fail " in out:
        _fail("must not look like per-issuer fail")


def test_abort_if_disconnected() -> None:
    exc = OSError(errno.ECONNABORTED, "Software caused connection abort")
    rc, out = _capture(
        lambda: abort_if_disconnected(
            "tdnet_monthly_r2",
            "/tmp/x",
            exc,
            retries=0,
            sleep=lambda _s: None,
            listdir=lambda p: (_ for _ in ()).throw(exc),
        )
    )
    if rc != 1 or "マウント切断" not in out:
        _fail(f"rc={rc} out={out!r}")
    if abort_if_disconnected("x", "/tmp", OSError(errno.EACCES, "no")) is not None:
        _fail("EACCES is not abort")


def test_sidecar_aborts_without_per_issuer_fail() -> None:
    import jobs.monthly.tdnet_monthly_pdf_sidecar as sc
    from test_tdnet_monthly_pdf_sidecar import (
        NEW,
        NEW_NAME,
        PREV,
        PREV_NAME,
        _db_rows,
        _dest,
        _seed_db,
    )

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _dest(tmp, {PREV_NAME: PREV, NEW_NAME: NEW})
        (dest / "6627").mkdir()
        (dest / "6627" / "20260804_6627_x.pdf").write_text("x", encoding="utf-8")
        db_path = _seed_db(tmp / "m.db", _db_rows())
        n = {"listdir": 0}

        def listdir(p: str) -> list[str]:
            n["listdir"] += 1
            if n["listdir"] == 1:
                return os.listdir(p)
            raise OSError(errno.ECONNABORTED, "Software caused connection abort", p)

        def read_lines(path: Path) -> list[sc.Line]:
            raise OSError(errno.ECONNABORTED, "Software caused connection abort", str(path))

        sleeps: list[float] = []
        rc, out = _capture(
            lambda: sc.run(dest, db_path, read_lines=read_lines, sleep=sleeps.append, listdir=listdir)
        )
        if rc == 0:
            _fail(f"must fail: {out}")
        if out.count("マウント切断") != 1 or "tdnet_monthly_pdf_sidecar マウント切断" not in out:
            _fail(f"one labeled line: {out!r}")
        if "fail 428A" in out or "fail 6627" in out or "failed=" in out:
            _fail(f"must not per-issuer fail: {out}")
        if sleeps != [MOUNT_RETRY_WAIT_SEC] * MOUNT_RETRIES:
            _fail(f"sleeps {sleeps}")


def test_sidecar_local_dest_missing_unchanged() -> None:
    import sqlite3
    import jobs.monthly.tdnet_monthly_pdf_sidecar as sc

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        db_path = tmp / "m.db"
        db = sqlite3.connect(db_path)
        db.execute("CREATE TABLE monthly_values (code TEXT)")
        db.close()
        rc, out = _capture(
            lambda: sc.run(tmp / "nope", db_path, read_lines=lambda _p: [], sleep=lambda _s: None)
        )
        if rc != 2 or "dest missing" not in out or "マウント切断" in out:
            _fail(f"local dest missing: {out!r}")


def test_sidecar_recovers_and_keeps_normal_output() -> None:
    import jobs.monthly.tdnet_monthly_pdf_sidecar as sc
    from test_tdnet_monthly_pdf_sidecar import (
        NEW,
        NEW_NAME,
        PREV,
        PREV_NAME,
        _db_rows,
        _dest,
        _read_layout,
        _seed_db,
    )

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        dest = _dest(tmp, {PREV_NAME: PREV, NEW_NAME: NEW})
        db_path = _seed_db(tmp / "m.db", _db_rows())
        n = {"i": 0}

        def read_lines(path: Path) -> list[sc.Line]:
            n["i"] += 1
            if n["i"] == 1:
                raise OSError(errno.ECONNABORTED, "Software caused connection abort", str(path))
            return _read_layout(path)

        rc, out = _capture(
            lambda: sc.run(dest, db_path, read_lines=read_lines, sleep=lambda _s: None)
        )
        if rc != 0 or "ok 428A" not in out or "マウント切断" in out:
            _fail(f"recovered run: {out}")


def test_ingest_aborts_on_discover_disconnect() -> None:
    import jobs.monthly.ir_monthly_html_ingest as ing

    with tempfile.TemporaryDirectory() as raw:
        dest = Path(raw) / "monthly"
        dest.mkdir()
        n = {"i": 0}

        def listdir(p: str) -> list[str]:
            n["i"] += 1
            if n["i"] == 1:
                return os.listdir(p)
            raise OSError(errno.ENOTCONN, "Transport endpoint is not connected", p)

        orig_glob = Path.glob

        def boom_glob(self: Path, pattern: str):
            raise OSError(errno.ENOTCONN, "Transport endpoint is not connected", str(self))

        Path.glob = boom_glob
        try:
            rc, out = _capture(
                lambda: ing.run(
                    dest,
                    registry=False,
                    empty_ok=True,
                    sleep=lambda _s: None,
                    listdir=listdir,
                )
            )
        finally:
            Path.glob = orig_glob
        if rc == 0 or "マウント切断" not in out:
            _fail(f"ingest abort: {out!r}")
        if "fail sidecar" in out or "done posted=" in out:
            _fail(f"must not per-sidecar fail: {out}")
