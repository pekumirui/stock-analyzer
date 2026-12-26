from __future__ import annotations

import argparse
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.offsite_settings import BackupError, OffsiteSettings, offsite_settings_from_env
from jobs.ops.backup_db import (
    RCLONE_CHECK_TIMEOUT_S,
    RCLONE_COPY_TIMEOUT_S,
    CmdResult,
    OffsiteSkip,
    RcloneRunFn,
    WhichFn,
    clip_cmd_output,
    make_rclone_runner,
    probe_offsite,
    rclone_flags,
)
from app.share_paths import share_path

KINDS = ("xbrl", "monthly", "company_excel", "edinet", "briefing", "timely", "logmi", "literature")
ARCHIVE_INCLUDE = {"edinet": "*.zip", "briefing": "*.pdf", "timely": "*.pdf", "logmi": "*.html.gz", "literature": "*.pdf"}
MOVE_KINDS = frozenset({"edinet"})
MOVED_BY_JOB = {"briefing": "briefing_offsite"}
MOVE_MIN_AGE = "10m"
RCLONE_MOVE_MAX_DURATION = "50m"
RCLONE_LIMIT_TRANSFER_EXIT = 8
RCLONE_LIMIT_DURATION_EXIT = 10
CHECK_LIST_ATTEMPTS = 3
CHECK_LIST_RETRY_SLEEP_S = 30.0
_LIST_ERROR_MARKERS = (
    "couldn't list files",
    "error reading destination directory:",
    "error reading destination root directory:",
    "error reading source directory:",
    "error reading source root directory:",
)


def remote_kind(kind: str) -> str:
    return f"data/{kind}"


def _count(local: Path, pattern: str) -> int:
    return sum(1 for p in local.rglob(pattern) if p.is_file())


def move_limit_reason(result: CmdResult) -> str | None:
    blob = f"{result.stdout}\n{result.stderr}".lower()
    if result.returncode == RCLONE_LIMIT_DURATION_EXIT or "max transfer duration reached" in blob:
        return "max-duration"
    if result.returncode == RCLONE_LIMIT_TRANSFER_EXIT or "max transfer limit reached" in blob:
        return "max-transfer"
    return None


def rclone_list_error(result: CmdResult) -> bool:
    blob = f"{result.stdout}\n{result.stderr}".lower()
    return any(marker in blob for marker in _LIST_ERROR_MARKERS)


def copy_dir(
    local: Path,
    kind: str,
    settings: OffsiteSettings,
    run: RcloneRunFn,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    if not local.is_dir():
        raise BackupError(f"missing {local}")
    dest = settings.dest(remote_kind(kind))
    flags = rclone_flags()
    copied = run(["copy", str(local), dest, *flags], RCLONE_COPY_TIMEOUT_S)
    if copied.returncode != 0:
        raise BackupError(
            f"rclone copy {kind} exit={copied.returncode} {clip_cmd_output(copied.stderr)}"
        )
    argv = ["check", str(local), dest, "--one-way", *flags]
    for attempt in range(1, CHECK_LIST_ATTEMPTS + 1):
        checked = run(argv, RCLONE_CHECK_TIMEOUT_S)
        if checked.returncode == 0:
            break
        if attempt == CHECK_LIST_ATTEMPTS or not rclone_list_error(checked):
            raise BackupError(
                f"rclone check {kind} exit={checked.returncode} "
                f"attempts={attempt} {clip_cmd_output(checked.stderr)}"
            )
        print(
            f"check {kind} list-error attempt={attempt}/{CHECK_LIST_ATTEMPTS} "
            f"exit={checked.returncode} {clip_cmd_output(checked.stderr)}",
            flush=True,
        )
        sleep(CHECK_LIST_RETRY_SLEEP_S)
    files = sum(1 for p in local.rglob("*") if p.is_file())
    print(f"offsite ok {kind} files={files} dest={dest}", flush=True)


def send_archive(local: Path, kind: str, settings: OffsiteSettings, run: RcloneRunFn, *, move: bool) -> None:
    if not local.is_dir():
        print(f"offsite ok {kind} files=0 (no {local})", flush=True)
        return
    pattern = ARCHIVE_INCLUDE[kind]
    verb = "move" if move else "copy"
    files = _count(local, pattern)
    dest = settings.dest(remote_kind(kind))
    sent = run(
        [
            verb,
            str(local),
            dest,
            "--include",
            pattern,
            "--min-age",
            MOVE_MIN_AGE,
            *(["--delete-empty-src-dirs"] if move else []),
            "--max-duration",
            RCLONE_MOVE_MAX_DURATION,
            "--cutoff-mode",
            "SOFT",
            *rclone_flags(),
        ],
        RCLONE_COPY_TIMEOUT_S,
    )
    capped = move_limit_reason(sent)
    if sent.returncode != 0 and capped is None:
        raise BackupError(
            f"rclone {verb} {kind} exit={sent.returncode} {clip_cmd_output(sent.stderr)}"
        )
    extra = f" capped={capped}" if capped else ""
    if not move:
        print(f"offsite ok {kind} copied files={files} dest={dest}{extra}", flush=True)
        return
    left = _count(local, pattern)
    moved = files - left
    if capped and moved == 0 and left > 0:
        raise BackupError(
            f"rclone move {kind} {capped} moved=0 left={left} {clip_cmd_output(sent.stderr)}"
        )
    print(f"offsite ok {kind} moved={moved} left={left} dest={dest}{extra}", flush=True)


def run(
    kinds: Sequence[str] = KINDS,
    *,
    environ: Mapping[str, str] | None = None,
    which: WhichFn = shutil.which,
    rclone: RcloneRunFn | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    settings = offsite_settings_from_env(environ)
    runner = rclone or make_rclone_runner(settings.rclone_bin)
    try:
        probe_offsite(settings, which=which, run=runner)
    except OffsiteSkip as exc:
        print(f"offsite skipped: {exc}", flush=True)
        return 0
    for kind in kinds:
        local = share_path(kind, environ=environ)
        if settings.move and kind in MOVED_BY_JOB:
            print(f"offsite skip {kind} moved by {MOVED_BY_JOB[kind]}", flush=True)
        elif kind in ARCHIVE_INCLUDE:
            send_archive(local, kind, settings, runner, move=settings.move and kind in MOVE_KINDS)
        else:
            copy_dir(local, kind, settings, runner, sleep=sleep)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Copy data/ to OneDrive. BACKUP_OFFSITE_MOVE=1 moves data/edinet and leaves data/briefing to briefing_offsite")
    ap.add_argument("--only", choices=KINDS, action="append", help="copy only this kind")
    args = ap.parse_args(argv)
    try:
        return run(args.only or KINDS)
    except Exception as exc:
        print(f"fail backup_data: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
