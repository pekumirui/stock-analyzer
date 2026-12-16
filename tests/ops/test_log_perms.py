from __future__ import annotations

import getpass
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROVISION = ROOT / "deploy" / "provision.sh"


def _log_block(log_dir: Path) -> str:
    text = PROVISION.read_text(encoding="utf-8")
    start = text.index('LOG_DIR="/var/log/app"')
    end = text.index("\ndone\n", start) + len("\ndone\n")
    return text[start:end].replace('LOG_DIR="/var/log/app"', f'LOG_DIR="{log_dir}"')


def _unit_logs() -> set[str]:
    names = set()
    for unit in (ROOT / "deploy").glob("*.service"):
        names |= set(re.findall(r"append:/var/log/app/([A-Za-z0-9_.-]+\.log)", unit.read_text(encoding="utf-8")))
    return names


def test_every_service_log_is_closed_to_other_users(tmp_path: Path) -> None:
    log_dir = tmp_path / "app"
    log_dir.mkdir()
    names = _unit_logs()
    assert {"mcp.log", "analyst-mcp.log", "paper-mcp.log"} <= names
    for name in sorted(names)[::2]:
        (log_dir / name).touch(mode=0o644)
        (log_dir / name).chmod(0o644)
    app = tmp_path / "repo"
    (app / "deploy").mkdir(parents=True)
    for unit in (ROOT / "deploy").glob("*.service"):
        (app / "deploy" / unit.name).write_text(unit.read_text(encoding="utf-8").replace("/var/log/app", str(log_dir)))
    script = f'set -euo pipefail\nSTOCK_USER="{getpass.getuser()}"\nAPP_DIR="{app}"\n{_log_block(log_dir)}'
    subprocess.run(["bash", "-c", script], check=True)
    modes = {p.name: p.stat().st_mode & 0o777 for p in log_dir.iterdir()}
    assert modes == {name: 0o640 for name in names | {"batch.log"}}
