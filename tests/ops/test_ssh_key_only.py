from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "ssh_key_only.sh"
PROVISION = ROOT / "deploy" / "provision.sh"
FIRST = "00-key-only.conf"
LEGACY = "99-key-only.conf"
CLOUD_INIT = "50-cloud-init.conf"
BODY = """\
PermitRootLogin prohibit-password
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
"""
BOXRO = "Match User boxro\n    ForceCommand internal-sftp -R\n    PasswordAuthentication no\n"


class Host:
    def __init__(self, tmp: Path, sshd: str) -> None:
        self.dropins = tmp / "sshd_config.d"
        self.backups = tmp / "backups"
        self.log = tmp / "systemctl.log"
        self.config = tmp / "sshd_config"
        self.sshd = sshd
        self.dropins.mkdir()
        key = tmp / "hostkey"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        self.config.write_text(f"HostKey {key}\nInclude {self.dropins}/*.conf\n", encoding="utf-8")
        self.put(CLOUD_INIT, "PasswordAuthentication yes\n")
        self.put("90-boxro.conf", BOXRO)
        wrapper = tmp / "sshd"
        wrapper.write_text(f'#!/usr/bin/env bash\nexec {sshd} -f {self.config} "$@"\n', encoding="utf-8")
        systemctl = tmp / "systemctl"
        systemctl.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {self.log}\n', encoding="utf-8")
        for path in (wrapper, systemctl):
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "SSH_KEY_ONLY_DIR": str(self.dropins),
            "SSH_KEY_ONLY_BACKUP_DIR": str(self.backups),
            "SSH_KEY_ONLY_SSHD": str(wrapper),
            "SSH_KEY_ONLY_SYSTEMCTL": str(systemctl),
        }

    def put(self, name: str, text: str) -> None:
        (self.dropins / name).write_text(text, encoding="utf-8")

    def files(self) -> dict[str, str]:
        return {p.name: p.read_text(encoding="utf-8") for p in self.dropins.iterdir()}

    def apply(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-c", f'set -euo pipefail; source "{SCRIPT}"; ssh_key_only_apply; echo reached'],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def effective(self, name: str) -> str:
        proc = subprocess.run(
            [self.sshd, "-f", str(self.config), "-T"], capture_output=True, text=True, check=True,
        )
        return next(line.split(" ", 1)[1] for line in proc.stdout.splitlines() if line.startswith(f"{name} "))

    def reloads(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


@pytest.fixture
def host(tmp_path: Path) -> Host:
    sshd = shutil.which("sshd", path=f"{os.environ.get('PATH', '')}:/usr/sbin")
    if sshd is None:
        pytest.skip("sshd is required to resolve the drop-in order")
    return Host(tmp_path, sshd)


def _assert_key_only(host: Host) -> None:
    assert host.files().keys() == {FIRST, CLOUD_INIT, "90-boxro.conf"}
    assert host.files()[FIRST] == BODY
    assert host.effective("passwordauthentication") == "no"
    assert host.effective("kbdinteractiveauthentication") == "no"
    assert host.effective("pubkeyauthentication") == "yes"
    assert host.effective("permitrootlogin") in {"without-password", "prohibit-password"}


def test_legacy_name_loses_to_cloud_init(host: Host) -> None:
    host.put(LEGACY, BODY)
    assert host.effective("passwordauthentication") == "yes"


def test_fresh_host_with_cloud_init_becomes_key_only(host: Host) -> None:
    proc = host.apply()
    assert proc.returncode == 0, proc.stderr
    assert "passwordauthentication no" in proc.stdout
    _assert_key_only(host)
    assert host.reloads() == ["reload ssh"]


def test_manual_first_and_legacy_converge(host: Host) -> None:
    host.put(FIRST, "PasswordAuthentication no\n")
    host.put(LEGACY, BODY)
    proc = host.apply()
    assert proc.returncode == 0, proc.stderr
    _assert_key_only(host)
    assert (host.backups / FIRST).read_text(encoding="utf-8") == "PasswordAuthentication no\n"
    assert (host.backups / LEGACY).read_text(encoding="utf-8") == BODY

    again = host.apply()
    assert again.returncode == 0, again.stderr
    assert "updated" not in again.stdout
    _assert_key_only(host)
    assert (host.backups / FIRST).read_text(encoding="utf-8") == "PasswordAuthentication no\n"


@pytest.mark.parametrize(
    ("name", "text"),
    [("10-broken.conf", "NoSuchDirective yes\n"), ("00-a.conf", "PasswordAuthentication yes\n"),
     ("00-b.conf", "PubkeyAuthentication no\n")],
)
@pytest.mark.parametrize("existing", [{}, {FIRST: "PasswordAuthentication no\n", LEGACY: BODY}])
def test_failed_check_restores_and_does_not_reload(
    host: Host, name: str, text: str, existing: dict[str, str],
) -> None:
    host.put(name, text)
    for key, value in existing.items():
        host.put(key, value)
    before = host.files()
    proc = host.apply()
    assert proc.returncode != 0
    assert "reached" not in proc.stdout
    assert host.files() == before
    assert host.reloads() == []


def test_failed_write_restores_and_does_not_reload(host: Host, tmp_path: Path) -> None:
    host.put(FIRST, "PasswordAuthentication no\n")
    host.put(LEGACY, BODY)
    before = host.files()
    shims = tmp_path / "shims"
    shims.mkdir()
    shim = shims / "install"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "${@: -1}" == "$SSH_KEY_ONLY_DIR/00-key-only.conf" && "${@: -2:1}" != "$SSH_KEY_ONLY_BACKUP_DIR"/* ]]; then\n'
        '  rm -f "${@: -1}"\n'
        "  exit 1\n"
        "fi\n"
        f'exec {shutil.which("install")} "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    host.env["PATH"] = f"{shims}:{host.env['PATH']}"
    proc = host.apply()
    assert proc.returncode != 0
    assert "restored" in proc.stderr
    assert host.files() == before
    assert host.reloads() == []


def test_provision_installs_admin_keys_before_key_only() -> None:
    provision = PROVISION.read_text(encoding="utf-8")
    keys = provision.index('done < "$APP_DIR/deploy/admin_keys"')
    assert keys < provision.index("\nssh_key_only_apply\n") < provision.index('source "$APP_DIR/deploy/boxro.sh"')
    assert LEGACY not in provision
