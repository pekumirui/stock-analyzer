from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "agent_users.sh"
USERS = ROOT / "deploy" / "agent_users"
KEYS = ROOT / "deploy" / "ssh" / "agent_users_authorized_keys"
OLD_KEY = "ssh-ed25519 AAAAOLD someone"
FAKES = {
    "getent": 'grep "^$2:" "$FAKE_ROOT/passwd"',
    "useradd": 'name="${@: -1}"; mkdir -p "$FAKE_ROOT/home/$name"; echo "$name:x:1:1::$FAKE_ROOT/home/$name:/bin/bash" >> "$FAKE_ROOT/passwd"; echo "$name" >> "$FAKE_ROOT/created"',
    "runuser": '[ "$1 $3" = "-u --" ]; echo "$2" >> "$FAKE_ROOT/ran_as"; shift 3; exec "$@"',
}


@pytest.fixture
def box(tmp_path: Path) -> Path:
    (tmp_path / "bin").mkdir()
    for name, body in FAKES.items():
        path = tmp_path / "bin" / name
        path.write_text(f"#!/usr/bin/env bash\nset -eu\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
    ssh = tmp_path / "home" / "ptagent" / ".ssh"
    ssh.mkdir(parents=True)
    (ssh / "authorized_keys").write_text(OLD_KEY, encoding="utf-8")
    (tmp_path / "passwd").write_text(f"ptagent:x:1:1::{tmp_path}/home/ptagent:/bin/bash\n", encoding="utf-8")
    return tmp_path


def _apply(box: Path, users: Path = USERS, keys: Path = KEYS) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", 'source "$0"; agent_users_apply', str(SCRIPT)],
        env={"PATH": f"{box}/bin:{os.environ['PATH']}", "FAKE_ROOT": str(box), "AGENT_USERS_SRC": str(users), "AGENT_USERS_AUTH_SRC": str(keys)},
        capture_output=True, text=True, check=False,
    )


def _keys(box: Path, name: str) -> list[str]:
    return (box / "home" / name / ".ssh" / "authorized_keys").read_text(encoding="utf-8").splitlines()


def test_missing_users_are_made_and_existing_keys_stay(box: Path) -> None:
    key = KEYS.read_text(encoding="utf-8").strip()
    users = USERS.read_text(encoding="utf-8").split()
    new = [u for u in users if u != "ptagent"]
    for _ in range(2):
        done = _apply(box)
        assert done.returncode == 0, done.stderr
        assert (box / "created").read_text().split() == new
        assert _keys(box, "ptagent") == [OLD_KEY, key]
        assert [_keys(box, u) for u in new] == [[key]] * len(new)
    assert stat.S_IMODE((box / "home" / "ptagent2").stat().st_mode) == 0o750
    assert stat.S_IMODE((box / "home" / "ptagent2" / ".ssh").stat().st_mode) == 0o700
    assert stat.S_IMODE((box / "home" / "ptagent2" / ".ssh" / "authorized_keys").stat().st_mode) == 0o600
    assert (box / "ran_as").read_text().split() == users * 2


@pytest.mark.parametrize("name", ["stock", "root", "ubuntu", "ptagent-x", "ptagent2 -o", ""])
def test_other_names_are_refused_before_anything_changes(box: Path, name: str) -> None:
    users = box / "users"
    users.write_text(f"ptagent2\n{name}\n", encoding="utf-8")
    done = _apply(box, users=users)
    assert done.returncode != 0 and "name not allowed" in done.stderr
    assert not (box / "created").exists() and not (box / "ran_as").exists()


@pytest.mark.parametrize("line", ["-----BEGIN OPENSSH PRIVATE KEY-----", 'command="x" ssh-ed25519 AAAA a', ""])
def test_anything_but_plain_public_keys_is_refused(box: Path, line: str) -> None:
    keys = box / "keys"
    keys.write_text(f"{line}\n", encoding="utf-8")
    done = _apply(box, keys=keys)
    assert done.returncode != 0 and "not a plain ssh-ed25519" in done.stderr
    assert line not in done.stderr or not line
    assert not (box / "created").exists()
