from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "deploy" / "pit_command.sh"
KEYS = ROOT / "deploy" / "ssh" / "pit_authorized_keys"
PROD_RO_SH = ROOT / "deploy" / "prod_ro.sh"
RUN = "0123456789abcdef0123456789abcdef"
LEDGER = ["--db", "stock.db", "--share", "data", "--root", "data/forecast/targets", "--forecast-db", "data/forecast/forecasts.db"]


def _pit(tmp_path: Path, words: str) -> subprocess.CompletedProcess:
    py = tmp_path / "python"
    py.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$@"\n')
    py.chmod(0o755)
    env = {**os.environ, "PIT_APP_DIR": str(tmp_path), "PIT_PYTHON": str(py), "SSH_ORIGINAL_COMMAND": words}
    return subprocess.run(["bash", str(COMMAND)], capture_output=True, text=True, env=env, check=False)


@pytest.mark.parametrize(("words", "argv"), [
    ("list 2026-09-01", ["analyzer/agent_forecast/pit_run.py", *LEDGER, "list", "--cutoff-after", "2026-09-01"]),
    ("list 2026-09-01 2026-10-01", ["analyzer/agent_forecast/pit_run.py", *LEDGER, "list", "--cutoff-after",
                                    "2026-09-01", "--until", "2026-10-01"]),
    ("list 2026-09-01T15:00 6036,2780", ["analyzer/agent_forecast/pit_run.py", *LEDGER, "list", "--cutoff-after",
                                         "2026-09-01T15:00", "--codes", "6036,2780"]),
    ("list 2026-09-01T15:00 6036,2780 2026-10-01T15:00",
     ["analyzer/agent_forecast/pit_run.py", *LEDGER, "list", "--cutoff-after", "2026-09-01T15:00",
      "--codes", "6036,2780", "--until", "2026-10-01T15:00"]),
    ("start 7564 Q2 2026-09-30 2026-11-09T15:29 claude mcp claude-opus-5-5",
     ["analyzer/agent_forecast/pit_run.py", *LEDGER, "start", "--code", "7564", "--period-type", "Q2", "--period-end",
      "2026-09-30", "--as-of", "2026-11-09T15:29", "--vendor", "claude", "--condition", "mcp", "--model", "claude-opus-5-5"]),
    (f"mcp {RUN}", ["analyzer/agent_forecast/pit_mcp.py", "--db", "stock.db", "--share", "data", "--forecast-db",
                    "data/forecast/forecasts.db", "--run-id", RUN]),
    (f"finish {RUN} timeout", ["analyzer/agent_forecast/pit_run.py", *LEDGER, "finish", "--run-id", RUN, "--error", "timeout"]),
    ("report", ["analyzer/agent_forecast/pit_run.py", *LEDGER, "report"]),
])
def test_each_verb_runs_one_fixed_script_in_the_app_dir(tmp_path: Path, words: str, argv: list[str]) -> None:
    proc = _pit(tmp_path, words)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == [str(tmp_path), *argv]


@pytest.mark.parametrize("words", [
    "", "sh", "slice 6036", "report extra", "mcp ../../etc", f"mcp {RUN} --as-of 2099-01-01",
    "start 6036 Q2 2026-09-30 2026-11-09T15:29 claude", "start 6036 Q5 2026-09-30 2026-11-09T15:29 claude mcp",
    "start 6036;id Q2 2026-09-30 2026-11-09T15:29 claude mcp", "start 6036 Q2 2026-09-30 now claude mcp",
    f"finish {RUN} $(id)", "list 2026-09-01 6036,../x", "list 2026-09-01 2026-10-01 6036", "build 6036 Q2 2026-09-30",
])
def test_anything_else_is_refused_before_python_runs(tmp_path: Path, words: str) -> None:
    proc = _pit(tmp_path, words)
    assert proc.returncode == 2 and proc.stdout == ""


def test_repo_key_file_is_restricted_to_the_pit_command() -> None:
    text = KEYS.read_text(encoding="utf-8")
    assert "PRIVATE" not in text
    live = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert live and all(ln.startswith('restrict,command="/home/stock/stock-analyzer/deploy/pit_command.sh" ') for ln in live)
    proc = subprocess.run(
        ["bash", "-c", (f"set -euo pipefail; source {PROD_RO_SH.as_posix()!r}; "
                        f"PROD_RO_COMMAND=/home/stock/stock-analyzer/deploy/pit_command.sh "
                        f"prod_ro_validate_authorized_keys {KEYS.as_posix()!r}")],
        capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    provision = (ROOT / "deploy" / "provision.sh").read_text(encoding="utf-8")
    assert "if ! pit_apply; then" in provision
    assert os.access(COMMAND, os.X_OK)


def test_pit_apply_installs_the_pit_key_after_the_read_only_one(tmp_path: Path) -> None:
    pit_cmd = tmp_path / "pit_command.sh"
    ro_cmd = tmp_path / "prod_ro_command.sh"
    for cmd in (pit_cmd, ro_cmd):
        cmd.write_text("#!/bin/sh\n")
        cmd.chmod(0o755)
    ro_pub = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIC1s9nI8rGa78Ro/vU152FHM2kZ89UbCHNYLfgXQLhaE ro"
    pit_pub = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIB3GBy0000000000000000000000000000000000000000 pit"
    ro_src, pit_src, dest = tmp_path / "ro_keys", tmp_path / "pit_keys", tmp_path / "authorized_keys"
    ro_src.write_text(f'restrict,command="{ro_cmd}" {ro_pub}\n')
    pit_src.write_text(f'restrict,command="{pit_cmd}" {pit_pub}\n')
    dest.write_text("")
    env = {**os.environ, "PROD_RO_COMMAND": str(ro_cmd), "PROD_RO_AUTH_SRC": str(ro_src), "PROD_RO_AUTH_DEST": str(dest),
           "PROD_RO_USER": os.environ.get("USER", "nobody"), "PIT_COMMAND": str(pit_cmd), "PIT_AUTH_SRC": str(pit_src)}
    proc = subprocess.run(["bash", "-c", f"set -euo pipefail; source {PROD_RO_SH.as_posix()!r}; prod_ro_apply; pit_apply"],
                          capture_output=True, text=True, env=env, check=False)
    assert proc.returncode == 0, proc.stderr
    assert [ln for ln in dest.read_text().splitlines() if ln] == [f'restrict,command="{ro_cmd}" {ro_pub}', f'restrict,command="{pit_cmd}" {pit_pub}']
    pit_src.write_text(f'restrict,command="{ro_cmd}" {pit_pub}\n')
    proc = subprocess.run(["bash", "-c", f"set -euo pipefail; source {PROD_RO_SH.as_posix()!r}; pit_apply"],
                          capture_output=True, text=True, env=env, check=False)
    assert proc.returncode != 0
