from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOXRO_SH = ROOT / "deploy" / "boxro.sh"
KEYS = ROOT / "deploy" / "ssh" / "boxro_authorized_keys"
PROVISION = ROOT / "deploy" / "provision.sh"
KEY_LINE = (
    "restrict ssh-ed25519 "
    "AAAAC3NzaC1lZDI1NTE5AAAAIAX/NTi1DbHtuQxf4Oig6cjtn2MzcHqMlsShA92t0LkI "
    "grokbot-box-vps-ro"
)
CURSOR_KEY_LINE = (
    "restrict ssh-ed25519 "
    "AAAAC3NzaC1lZDI1NTE5AAAAIMpgCZvddCA++Qu67D2+5fmIBi5tV/BTCG5N1qDW/a+3 "
    "cursor-vps-ro"
)
AZURE_KEY_LINE = (
    'restrict,from="74.235.120.220" ssh-ed25519 '
    "AAAAC3NzaC1lZDI1NTE5AAAAIB+iB6mk3ya69NHb4G4GFiS9NUNv/8iXMXu1UKKbHh0N "
    "azure-vm-vps-data-ro"
)
AZURE_TAILSCALE_KEY_LINE = (
    "restrict ssh-ed25519 "
    "AAAAC3NzaC1lZDI1NTE5AAAAIB+iB6mk3ya69NHb4G4GFiS9NUNv/8iXMXu1UKKbHh0N "
    "azure-vm-vps-data-ro"
)
KEY_LINES = (KEY_LINE, CURSOR_KEY_LINE, AZURE_KEY_LINE, AZURE_TAILSCALE_KEY_LINE)
DROPIN = """\
Match User boxro
    AuthorizedKeysFile /etc/ssh/authorized_keys/boxro
    ChrootDirectory /srv/boxro
    ForceCommand internal-sftp -R
    AllowTcpForwarding no
    X11Forwarding no
    PermitTTY no
    PasswordAuthentication no
"""


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _chmod_x(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_static_contracts() -> None:
    if not KEYS.is_file():
        _fail("deploy/ssh/boxro_authorized_keys missing")
    keys = KEYS.read_text(encoding="utf-8")
    live = [
        line
        for line in keys.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if live != list(KEY_LINES):
        _fail(f"expected restrict keys {list(KEY_LINES)!r}, got {live!r}")
    for line in live:
        if not (line.startswith("restrict ") or line.startswith("restrict,")):
            _fail(f"key line must start with restrict: {line!r}")

    provision = PROVISION.read_text(encoding="utf-8")
    if "source \"$APP_DIR/deploy/boxro.sh\"" not in provision:
        _fail("provision.sh must source deploy/boxro.sh")
    if "if ! boxro_apply; then" not in provision:
        _fail("provision.sh must catch boxro_apply so a jail failure cannot abort app deploy")
    if re.search(r"^boxro_apply$", provision, re.M):
        _fail("bare boxro_apply would abort provision under set -e")
    if "systemctl restart ssh" in provision or "systemctl restart sshd" in provision:
        _fail("provision.sh must not restart ssh")

    script = BOXRO_SH.read_text(encoding="utf-8")
    if "systemctl restart ssh" in script or "systemctl restart sshd" in script:
        _fail("boxro.sh must not restart ssh")
    code = "\n".join(
        line
        for line in script.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    for forbidden in (
        "/home/stock/backups",
        "r2-share",
        "stock.db",
        ".env",
        "rclone.conf",
    ):
        if forbidden in code:
            _fail(f"boxro.sh must not bind {forbidden}")
    if "internal-sftp -R" not in script:
        _fail("boxro.sh must ForceCommand internal-sftp -R")
    if "AuthorizedKeysFile /etc/ssh/authorized_keys/boxro" not in script:
        _fail("boxro.sh must pin AuthorizedKeysFile")
    if "useradd --system --shell" not in script or "--no-create-home" not in script:
        _fail("boxro.sh must create a system user without a home")
    if "findmnt -n --target" in script or "findmnt --target" in script:
        _fail("findmnt --target matches parent /; use mountpoint or --mountpoint")
    if "mountpoint -q" not in script:
        _fail("boxro.sh must detect the exact mount with mountpoint -q")
    if "boxro_drop_logs_bind" not in script:
        _fail("boxro.sh must clean up the former logs bind")
    if "boxro_mount_ro_bind \"$BOXRO_LOGS_SRC\"" in script:
        _fail("boxro.sh must not bind logs")
    if 'boxro_ensure_fstab_line "$(boxro_fstab_line "$BOXRO_LOGS_SRC"' in script:
        _fail("boxro.sh must not add a logs fstab line")

    chk = subprocess.run(
        ["bash", "-n", str(BOXRO_SH)],
        capture_output=True,
        text=True,
        check=False,
    )
    if chk.returncode != 0:
        _fail(f"bash -n boxro.sh failed: {chk.stderr or chk.stdout}")
    chk = subprocess.run(
        ["bash", "-n", str(PROVISION)],
        capture_output=True,
        text=True,
        check=False,
    )
    if chk.returncode != 0:
        _fail(f"bash -n provision.sh failed: {chk.stderr or chk.stdout}")
    sc = shutil.which("shellcheck")
    if sc:
        proc = subprocess.run(
            [sc, "-x", str(BOXRO_SH)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            _fail(f"shellcheck boxro.sh failed:\n{proc.stdout}{proc.stderr}")


def _write_stubs(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "getent").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [[ "${1:-}" == passwd && "${2:-}" == "${BOXRO_USER:-boxro}" '
        '&& -f "${BOXRO_TEST_USER_FLAG}" ]]; then\n'
        '  echo "${2}:x:999:999::/nonexistent:/usr/sbin/nologin"\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (bin_dir / "useradd").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "useradd %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n'
        'touch "${BOXRO_TEST_USER_FLAG}"\n',
        encoding="utf-8",
    )
    (bin_dir / "passwd").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "passwd %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n',
        encoding="utf-8",
    )
    (bin_dir / "mountpoint").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "path=\n"
        "while [[ $# -gt 0 ]]; do\n"
        '  case "$1" in\n'
        "    -q|--quiet) shift ;;\n"
        "    --) shift ;;\n"
        "    *) path=\"$1\"; shift ;;\n"
        "  esac\n"
        "done\n"
        '[[ -n "$path" ]] || exit 1\n'
        '[[ -f "${BOXRO_TEST_MOUNTED}" ]] || exit 1\n'
        'grep -qxF "$path" "${BOXRO_TEST_MOUNTED}"\n',
        encoding="utf-8",
    )
    (bin_dir / "findmnt").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "target=\n"
        "mp=\n"
        "want_opts=0\n"
        "while [[ $# -gt 0 ]]; do\n"
        '  case "$1" in\n'
        "    --target) target=\"$2\"; shift 2 ;;\n"
        "    --target=*) target=\"${1#--target=}\"; shift ;;\n"
        "    --mountpoint) mp=\"$2\"; shift 2 ;;\n"
        "    --mountpoint=*) mp=\"${1#--mountpoint=}\"; shift ;;\n"
        "    -o) [[ \"${2:-}\" == OPTIONS ]] && want_opts=1; shift 2 ;;\n"
        "    -o*) [[ \"$1\" == -oOPTIONS ]] && want_opts=1; shift ;;\n"
        "    -n) shift ;;\n"
        "    *) shift ;;\n"
        "  esac\n"
        "done\n"
        "listed() {\n"
        '  [[ -f "${BOXRO_TEST_MOUNTED}" ]] && grep -qxF "$1" "${BOXRO_TEST_MOUNTED}"\n'
        "}\n"
        "if [[ -n \"$mp\" ]]; then\n"
        '  listed "$mp" || exit 1\n'
        "  if [[ \"$want_opts\" == 1 ]]; then echo ro,relatime,bind; fi\n"
        "  exit 0\n"
        "fi\n"
        '[[ -n "$target" ]] || exit 1\n'
        'if listed "$target"; then\n'
        "  if [[ \"$want_opts\" == 1 ]]; then echo ro,relatime,bind; fi\n"
        "  exit 0\n"
        "fi\n"
        "# util-linux findmnt --target: any existing path on / succeeds.\n"
        'if [[ -e "$target" ]]; then\n'
        "  if [[ \"$want_opts\" == 1 ]]; then echo rw,relatime; fi\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    real_install = "/usr/bin/install"
    real_chown = "/usr/bin/chown"
    real_chmod = "/usr/bin/chmod"
    (bin_dir / "install").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'dest="${@: -1}"\n'
        'if [[ -f "${BOXRO_TEST_MOUNTED}" ]] && grep -qxF "$dest" "${BOXRO_TEST_MOUNTED}"; then\n'
        '  printf "install %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n'
        '  echo "install: cannot create directory \'$dest\': Read-only file system" >&2\n'
        "  exit 1\n"
        "fi\n"
        f"exec {real_install} \"$@\"\n",
        encoding="utf-8",
    )
    for name, real in (("chown", real_chown), ("chmod", real_chmod)):
        (bin_dir / name).write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'dest="${@: -1}"\n'
            'if [[ -f "${BOXRO_TEST_MOUNTED}" ]] && grep -qxF "$dest" "${BOXRO_TEST_MOUNTED}"; then\n'
            f'  printf "{name} %s\\n" "$*" >> "${{BOXRO_TEST_LOG}}"\n'
            f'  echo "{name}: changing permissions of \'$dest\': Read-only file system" >&2\n'
            "  exit 1\n"
            "fi\n"
            f"exec {real} \"$@\"\n",
            encoding="utf-8",
        )
    (bin_dir / "umount").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "umount %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n'
        "dest=\"${@: -1}\"\n"
        '[[ "$dest" == -- ]] && exit 1\n'
        'if [[ -f "${BOXRO_TEST_MOUNTED}" ]]; then\n'
        '  grep -vxF "$dest" "${BOXRO_TEST_MOUNTED}" > "${BOXRO_TEST_MOUNTED}.tmp" || true\n'
        '  mv "${BOXRO_TEST_MOUNTED}.tmp" "${BOXRO_TEST_MOUNTED}"\n'
        "fi\n",
        encoding="utf-8",
    )
    (bin_dir / "mount").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "mount %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n'
        "dest=\n"
        'if [[ "${1:-}" == --bind ]]; then dest="${3:-}"; fi\n'
        "if [[ \"$*\" == *remount* ]]; then\n"
        "  dest=\"${@: -1}\"\n"
        "fi\n"
        'if [[ -n "$dest" ]]; then\n'
        '  grep -qxF "$dest" "${BOXRO_TEST_MOUNTED}" 2>/dev/null '
        '|| printf "%s\\n" "$dest" >> "${BOXRO_TEST_MOUNTED}"\n'
        "fi\n",
        encoding="utf-8",
    )
    (bin_dir / "sshd").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "sshd %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n'
        'if [[ "${BOXRO_TEST_SSHD_FAIL:-0}" == 1 ]]; then exit 1; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (bin_dir / "systemctl").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "systemctl %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n'
        'if [[ "$*" == *restart* ]]; then\n'
        '  echo "unexpected restart: $*" >&2\n'
        "  exit 1\n"
        "fi\n"
        'if [[ "${1:-}" == reload && ( "${2:-}" == ssh || "${2:-}" == sshd ) ]]; then\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    (bin_dir / "setfacl").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "setfacl %s\\n" "$*" >> "${BOXRO_TEST_LOG}"\n',
        encoding="utf-8",
    )
    for name in (
        "getent",
        "useradd",
        "passwd",
        "mountpoint",
        "findmnt",
        "install",
        "chown",
        "chmod",
        "mount",
        "umount",
        "sshd",
        "systemctl",
        "setfacl",
    ):
        _chmod_x(bin_dir / name)


def _env(tmp: Path, app: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{tmp / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    env["APP_DIR"] = str(app)
    env["BOXRO_USER"] = "boxro"
    env["BOXRO_SRV"] = str(tmp / "srv")
    env["BOXRO_CHROOT"] = str(tmp / "srv" / "boxro")
    env["BOXRO_DATA_SRC"] = str(app / "data")
    env["BOXRO_LOGS_SRC"] = str(tmp / "var" / "log" / "app")
    env["BOXRO_FSTAB"] = str(tmp / "etc" / "fstab")
    env["BOXRO_SSHD_DROPIN"] = str(tmp / "etc" / "ssh" / "sshd_config.d" / "90-boxro.conf")
    env["BOXRO_AUTH_DIR"] = str(tmp / "etc" / "ssh" / "authorized_keys")
    env["BOXRO_AUTH_DEST"] = str(tmp / "etc" / "ssh" / "authorized_keys" / "boxro")
    env["BOXRO_AUTH_SRC"] = str(app / "deploy" / "ssh" / "boxro_authorized_keys")
    env["BOXRO_SSHD"] = str(tmp / "bin" / "sshd")
    env["BOXRO_SYSTEMCTL"] = str(tmp / "bin" / "systemctl")
    env["BOXRO_TEST_LOG"] = str(tmp / "calls.log")
    env["BOXRO_TEST_USER_FLAG"] = str(tmp / "user.flag")
    env["BOXRO_TEST_MOUNTED"] = str(tmp / "mounted")
    env["BOXRO_TEST_SSHD_FAIL"] = "0"
    return env


def _seed_app(tmp: Path) -> Path:
    app = tmp / "app"
    (app / "data" / "monthly").mkdir(parents=True)
    (app / "data" / "monthly" / "README.md").write_text("monthly\n", encoding="utf-8")
    keys_dir = app / "deploy" / "ssh"
    keys_dir.mkdir(parents=True)
    shutil.copy(KEYS, keys_dir / "boxro_authorized_keys")
    (tmp / "var" / "log" / "app").mkdir(parents=True)
    (tmp / "var" / "log" / "app" / "stock-analyzer.log").write_text("log\n", encoding="utf-8")
    (tmp / "etc").mkdir(parents=True)
    (tmp / "etc" / "fstab").write_text("proc /proc proc defaults 0 0\n", encoding="utf-8")
    (tmp / "calls.log").write_text("", encoding="utf-8")
    (tmp / "mounted").write_text("", encoding="utf-8")
    return app


def _run(env: dict[str, str], func: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bash",
            "-c",
            f"set -euo pipefail; source {BOXRO_SH.as_posix()!r}; {func}",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _assert_ok(proc: subprocess.CompletedProcess[str], label: str) -> None:
    if proc.returncode != 0:
        _fail(
            f"{label} rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
        )


def test_apply_idempotent_and_isolated(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    first = _run(env, "boxro_apply")
    _assert_ok(first, "first boxro_apply")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if "useradd --system --shell /usr/sbin/nologin --no-create-home boxro" not in log:
        _fail(f"missing useradd: {log!r}")
    if "passwd -l boxro" not in log:
        _fail(f"password not locked: {log!r}")
    if "systemctl reload ssh" not in log:
        _fail(f"first apply must reload ssh: {log!r} {first.stdout!r}")
    if "restart" in log:
        _fail(f"must not restart: {log!r}")
    fstab = Path(env["BOXRO_FSTAB"]).read_text(encoding="utf-8")
    data_line = (
        f"{env['BOXRO_DATA_SRC']} {env['BOXRO_CHROOT']}/data none bind,ro 0 0"
    )
    logs_line = (
        f"{env['BOXRO_LOGS_SRC']} {env['BOXRO_CHROOT']}/logs none bind,ro 0 0"
    )
    if data_line not in fstab:
        _fail(f"fstab missing data bind: {fstab!r}")
    if logs_line in fstab or "/logs none bind,ro" in fstab:
        _fail(f"fstab must not bind logs: {fstab!r}")
    if "backups" in fstab or "r2-share" in fstab:
        _fail(f"fstab must not bind secrets: {fstab!r}")
    dest = Path(env["BOXRO_AUTH_DEST"])
    src_keys = (app / "deploy" / "ssh" / "boxro_authorized_keys").read_text(
        encoding="utf-8"
    )
    dest_keys = dest.read_text(encoding="utf-8")
    if dest_keys != src_keys:
        _fail("authorized_keys not synced as-is")
    if AZURE_KEY_LINE not in dest_keys:
        _fail("restrict,from= Azure key missing from dest")
    dropin = Path(env["BOXRO_SSHD_DROPIN"]).read_text(encoding="utf-8")
    if dropin != DROPIN:
        _fail(f"drop-in mismatch: {dropin!r}")
    Path(env["BOXRO_TEST_LOG"]).write_text("", encoding="utf-8")
    second = _run(env, "boxro_apply")
    _assert_ok(second, "second boxro_apply")
    log2 = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if "useradd" in log2:
        _fail(f"idempotent apply must not useradd again: {log2!r}")
    if "systemctl reload" in log2:
        _fail(f"unchanged drop-in must not reload ssh: {log2!r} {second.stdout!r}")
    if Path(env["BOXRO_FSTAB"]).read_text(encoding="utf-8").count(data_line) != 1:
        _fail(f"fstab duplicated: {Path(env['BOXRO_FSTAB']).read_text()!r}")
    if "boxro: sshd drop-in unchanged" not in second.stdout:
        _fail(f"second apply should skip drop-in: {second.stdout!r}")


def test_rejects_key_without_restrict(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    _assert_ok(_run(env, "boxro_apply"), "seed")
    src = Path(env["BOXRO_AUTH_SRC"])
    src.write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAX/NTi1DbHtuQxf4Oig6cjtn2MzcHqMlsShA92t0LkI x\n",
        encoding="utf-8",
    )
    before = Path(env["BOXRO_AUTH_DEST"]).read_text(encoding="utf-8")
    proc = _run(env, "boxro_sync_authorized_keys")
    if proc.returncode == 0:
        _fail("key without restrict must fail")
    if "must start with restrict" not in proc.stderr:
        _fail(f"expected restrict error: {proc.stderr!r}")
    after = Path(env["BOXRO_AUTH_DEST"]).read_text(encoding="utf-8")
    if after != before:
        _fail("failed sync must not rewrite dest")


def test_syncs_additional_restrict_key(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    _assert_ok(_run(env, "boxro_apply"), "seed")
    extra = (
        "restrict ssh-ed25519 "
        "AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA "
        "claude-box-vps-ro"
    )
    src = Path(env["BOXRO_AUTH_SRC"])
    src.write_text(f"{KEY_LINE}\n{extra}\n", encoding="utf-8")
    proc = _run(env, "boxro_sync_authorized_keys")
    _assert_ok(proc, "sync two keys")
    dest = Path(env["BOXRO_AUTH_DEST"]).read_text(encoding="utf-8")
    if KEY_LINE not in dest or extra not in dest:
        _fail(f"dest missing keys: {dest!r}")
    Path(env["BOXRO_TEST_LOG"]).write_text("", encoding="utf-8")
    proc = _run(env, "boxro_sync_authorized_keys")
    _assert_ok(proc, "sync unchanged keys")
    if "systemctl" in Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8"):
        _fail("keys sync must not call systemctl")


def test_syncs_restrict_from_key_as_is(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    _assert_ok(_run(env, "boxro_apply"), "seed")
    extra = (
        'restrict,from="203.0.113.10" ssh-ed25519 '
        "AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA "
        "from-ip-box-vps-ro"
    )
    src = Path(env["BOXRO_AUTH_SRC"])
    body = src.read_text(encoding="utf-8")
    if not body.endswith("\n"):
        body += "\n"
    expected = f"{body}{extra}\n"
    src.write_text(expected, encoding="utf-8")
    proc = _run(env, "boxro_sync_authorized_keys")
    _assert_ok(proc, "sync restrict,from= key")
    dest = Path(env["BOXRO_AUTH_DEST"]).read_text(encoding="utf-8")
    if dest != expected:
        _fail(f"dest must match src as-is: {dest!r}")
    if extra not in dest or KEY_LINE not in dest or CURSOR_KEY_LINE not in dest:
        _fail(f"dest missing keys: {dest!r}")
    Path(env["BOXRO_TEST_LOG"]).write_text("", encoding="utf-8")
    proc = _run(env, "boxro_sync_authorized_keys")
    _assert_ok(proc, "sync unchanged restrict,from= keys")
    if "systemctl" in Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8"):
        _fail("keys sync must not call systemctl")


def test_sshd_t_failure_restores_previous(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    _assert_ok(_run(env, "boxro_apply"), "seed")
    dest = Path(env["BOXRO_SSHD_DROPIN"])
    dest.write_text("Match User boxro\n    PermitTTY no\n", encoding="utf-8")
    env["BOXRO_TEST_SSHD_FAIL"] = "1"
    Path(env["BOXRO_TEST_LOG"]).write_text("", encoding="utf-8")
    proc = _run(env, "boxro_apply_sshd_dropin")
    if proc.returncode == 0:
        _fail("sshd -t failure must abort")
    if "sshd -t failed; restoring" not in proc.stderr:
        _fail(f"expected restore message: {proc.stderr!r} {proc.stdout!r}")
    restored = dest.read_text(encoding="utf-8")
    if restored != "Match User boxro\n    PermitTTY no\n":
        _fail(f"must restore previous drop-in, got {restored!r}")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if "systemctl reload" in log:
        _fail(f"failed sshd -t must not reload: {log!r}")


def test_sshd_t_failure_removes_new_dropin(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    env["BOXRO_TEST_SSHD_FAIL"] = "1"
    proc = _run(env, "boxro_apply_sshd_dropin")
    if proc.returncode == 0:
        _fail("first-install sshd -t failure must abort")
    dest = Path(env["BOXRO_SSHD_DROPIN"])
    if dest.exists():
        _fail("failed first write must remove drop-in")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if "systemctl reload" in log:
        _fail(f"failed first write must not reload: {log!r}")


def test_unmounted_dir_on_root_is_bind_mounted(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    dest = Path(env["BOXRO_CHROOT"]) / "data"
    dest.mkdir(parents=True)
    (dest / "already-there").write_text("x\n", encoding="utf-8")
    proc = _run(
        env,
        'boxro_mount_ro_bind "$BOXRO_DATA_SRC" "${BOXRO_CHROOT}/data"',
    )
    _assert_ok(proc, "bind unmounted dest")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    bind = f"mount --bind {env['BOXRO_DATA_SRC']} {dest}"
    if bind not in log:
        _fail(f"unmounted dest must mount --bind first: {log!r}")
    first_mount = next(
        (line for line in log.splitlines() if line.startswith("mount ")),
        "",
    )
    if "remount" in first_mount:
        _fail(f"must not remount before bind: {log!r}")
    if "remount,bind,ro" not in log:
        _fail(f"must remount ro after bind: {log!r}")
    mounted = Path(env["BOXRO_TEST_MOUNTED"]).read_text(encoding="utf-8")
    if str(dest) not in mounted.splitlines():
        _fail(f"dest should be recorded as mounted: {mounted!r}")


def test_already_mounted_remounts_ro(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    dest = Path(env["BOXRO_CHROOT"]) / "data"
    dest.mkdir(parents=True)
    Path(env["BOXRO_TEST_MOUNTED"]).write_text(f"{dest}\n", encoding="utf-8")
    proc = _run(
        env,
        'boxro_mount_ro_bind "$BOXRO_DATA_SRC" "${BOXRO_CHROOT}/data"',
    )
    _assert_ok(proc, "remount existing")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if f"mount --bind {env['BOXRO_DATA_SRC']} {dest}" in log:
        _fail(f"already mounted dest must not bind again: {log!r}")
    if "remount,bind,ro" not in log:
        _fail(f"already mounted dest must remount ro: {log!r}")


def test_partial_vps_state_is_idempotent(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    Path(env["BOXRO_TEST_USER_FLAG"]).write_text("", encoding="utf-8")
    data_dest = Path(env["BOXRO_CHROOT"]) / "data"
    logs_dest = Path(env["BOXRO_CHROOT"]) / "logs"
    data_dest.mkdir(parents=True)
    logs_dest.mkdir(parents=True)
    data_line = f"{env['BOXRO_DATA_SRC']} {data_dest} none bind,ro 0 0"
    logs_line = f"{env['BOXRO_LOGS_SRC']} {logs_dest} none bind,ro 0 0"
    Path(env["BOXRO_FSTAB"]).write_text(
        f"proc /proc proc defaults 0 0\n{data_line}\n{logs_line}\n",
        encoding="utf-8",
    )
    proc = _run(env, "boxro_apply")
    _assert_ok(proc, "partial-state boxro_apply")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if "useradd" in log:
        _fail(f"existing user must not useradd: {log!r}")
    if f"mount --bind {env['BOXRO_DATA_SRC']} {data_dest}" not in log:
        _fail(f"partial state must bind data: {log!r}")
    if f"mount --bind {env['BOXRO_LOGS_SRC']} {logs_dest}" in log:
        _fail(f"must not bind logs: {log!r}")
    fstab = Path(env["BOXRO_FSTAB"]).read_text(encoding="utf-8")
    if fstab.count(data_line) != 1:
        _fail(f"data fstab duplicated on resume: {fstab!r}")
    if logs_line in fstab:
        _fail(f"logs fstab line must be removed: {fstab!r}")
    if logs_dest.exists():
        _fail("empty logs dest must be rmdir'd")
    if not Path(env["BOXRO_AUTH_DEST"]).is_file():
        _fail("partial state must sync authorized_keys")
    if Path(env["BOXRO_SSHD_DROPIN"]).read_text(encoding="utf-8") != DROPIN:
        _fail("partial state must write sshd drop-in")
    if "systemctl reload ssh" not in log:
        _fail(f"partial state must reload ssh once: {log!r}")


def test_drops_existing_logs_bind_without_touching_app_logs(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    Path(env["BOXRO_TEST_USER_FLAG"]).write_text("", encoding="utf-8")
    data_dest = Path(env["BOXRO_CHROOT"]) / "data"
    logs_dest = Path(env["BOXRO_CHROOT"]) / "logs"
    data_dest.mkdir(parents=True)
    logs_dest.mkdir(parents=True)
    app_log = Path(env["BOXRO_LOGS_SRC"]) / "stock-analyzer.log"
    marker = "keep-app-log\n"
    app_log.write_text(marker, encoding="utf-8")
    data_line = f"{env['BOXRO_DATA_SRC']} {data_dest} none bind,ro 0 0"
    logs_line = f"{env['BOXRO_LOGS_SRC']} {logs_dest} none bind,ro 0 0"
    prod_line = "/var/log/app /srv/boxro/logs none bind,ro 0 0"
    Path(env["BOXRO_FSTAB"]).write_text(
        f"proc /proc proc defaults 0 0\n{data_line}\n{logs_line}\n{prod_line}\n",
        encoding="utf-8",
    )
    Path(env["BOXRO_TEST_MOUNTED"]).write_text(f"{logs_dest}\n", encoding="utf-8")
    proc = _run(env, "boxro_apply")
    _assert_ok(proc, "drop logs bind")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if f"umount -- {logs_dest}" not in log and f"umount {logs_dest}" not in log:
        _fail(f"must umount logs dest: {log!r}")
    if env["BOXRO_LOGS_SRC"] in log and "umount" in log:
        for line in log.splitlines():
            if line.startswith("umount ") and env["BOXRO_LOGS_SRC"] in line.split():
                _fail(f"must not umount /var/log/app: {log!r}")
    if f"mount --bind {env['BOXRO_LOGS_SRC']}" in log:
        _fail(f"must not bind logs: {log!r}")
    fstab = Path(env["BOXRO_FSTAB"]).read_text(encoding="utf-8")
    if logs_line in fstab or prod_line in fstab:
        _fail(f"logs fstab lines must be gone: {fstab!r}")
    if data_line not in fstab or "proc /proc proc defaults 0 0" not in fstab:
        _fail(f"must keep data and unrelated fstab lines: {fstab!r}")
    bak = Path(str(env["BOXRO_FSTAB"]) + ".boxro.bak")
    if not bak.is_file():
        _fail("must back up fstab before editing")
    if logs_line not in bak.read_text(encoding="utf-8"):
        _fail("backup must contain the removed logs line")
    if logs_dest.exists():
        _fail("empty logs dest must be removed")
    if app_log.read_text(encoding="utf-8") != marker:
        _fail("must not touch /var/log/app contents")
    Path(env["BOXRO_TEST_LOG"]).write_text("", encoding="utf-8")
    again = _run(env, "boxro_apply")
    _assert_ok(again, "second drop is idempotent")
    log2 = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    if "umount" in log2:
        _fail(f"already dropped logs must not umount again: {log2!r}")
    if f"mount --bind {env['BOXRO_LOGS_SRC']}" in log2:
        _fail(f"second apply must not bind logs: {log2!r}")


def test_already_applied_host_skips_perms_on_ro_binds(tmp_path: Path) -> None:
    _write_stubs(tmp_path / "bin")
    app = _seed_app(tmp_path)
    env = _env(tmp_path, app)
    Path(env["BOXRO_TEST_USER_FLAG"]).write_text("", encoding="utf-8")
    data_dest = Path(env["BOXRO_CHROOT"]) / "data"
    logs_dest = Path(env["BOXRO_CHROOT"]) / "logs"
    data_dest.mkdir(parents=True)
    logs_dest.mkdir(parents=True)
    data_line = f"{env['BOXRO_DATA_SRC']} {data_dest} none bind,ro 0 0"
    logs_line = f"{env['BOXRO_LOGS_SRC']} {logs_dest} none bind,ro 0 0"
    Path(env["BOXRO_FSTAB"]).write_text(
        f"proc /proc proc defaults 0 0\n{data_line}\n{logs_line}\n",
        encoding="utf-8",
    )
    Path(env["BOXRO_TEST_MOUNTED"]).write_text(
        f"{data_dest}\n{logs_dest}\n", encoding="utf-8"
    )
    Path(env["BOXRO_AUTH_DIR"]).mkdir(parents=True)
    Path(env["BOXRO_AUTH_DEST"]).write_text(
        Path(env["BOXRO_AUTH_SRC"]).read_text(encoding="utf-8"), encoding="utf-8"
    )
    Path(env["BOXRO_SSHD_DROPIN"]).parent.mkdir(parents=True)
    Path(env["BOXRO_SSHD_DROPIN"]).write_text(DROPIN, encoding="utf-8")
    proc = _run(env, "boxro_apply")
    _assert_ok(proc, "already-applied boxro_apply")
    err = proc.stderr
    if "Read-only file system" in err:
        _fail(f"re-run must not hit ro mount: {err!r} {proc.stdout!r}")
    log = Path(env["BOXRO_TEST_LOG"]).read_text(encoding="utf-8")
    for line in log.splitlines():
        if line.startswith("install ") and str(data_dest) in line.split():
            _fail(f"must not install on mounted data: {log!r}")
        if line.startswith("install ") and str(logs_dest) in line.split():
            _fail(f"must not install on mounted logs: {log!r}")
        if line.startswith(("chown ", "chmod ")) and (
            str(data_dest) in line.split() or str(logs_dest) in line.split()
        ):
            _fail(f"must not chown/chmod ro bind: {log!r}")
    if f"mount --bind {env['BOXRO_DATA_SRC']} {data_dest}" in log:
        _fail(f"already mounted data must not bind again: {log!r}")
    if "systemctl reload" in log:
        _fail(f"unchanged drop-in must not reload: {log!r}")
    if logs_line in Path(env["BOXRO_FSTAB"]).read_text(encoding="utf-8"):
        _fail("logs fstab line must still be cleaned up")
    if logs_dest.exists():
        _fail("logs dest must be unmounted and rmdir'd")


def test_provision_continues_after_boxro_failure(tmp_path: Path) -> None:
    script = tmp_path / "run.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "boxro_apply() { echo boxro-fail >&2; return 1; }\n"
        "if ! boxro_apply; then\n"
        '  echo "boxro: apply failed (sftp jail incomplete; app deploy continues)" >&2\n'
        "fi\n"
        "echo app-deploy-ok\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        _fail(f"boxro failure must not abort: rc={proc.returncode} {proc.stderr!r}")
    if "app-deploy-ok" not in proc.stdout:
        _fail(f"app deploy must continue: {proc.stdout!r}")
    if "sftp jail incomplete" not in proc.stderr:
        _fail(f"must report boxro failure: {proc.stderr!r}")


def _acl_perm(path: Path, user: str) -> str | None:
    proc = subprocess.run(
        ["getfacl", "-cp", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        _fail(f"getfacl failed: {proc.stderr or proc.stdout}")
    prefix = f"user:{user}:"
    found: str | None = None
    for line in proc.stdout.splitlines():
        if not line.startswith(prefix):
            continue
        if found is not None:
            _fail(f"duplicate ACL for {user} on {path}")
        body = line[len(prefix):]
        perm, _, effective = body.partition("#effective:")
        found = (effective or perm).strip()
    return found


def _sudo_ok(user: str, flag: str, path: Path) -> bool:
    proc = subprocess.run(
        [
            "sudo", "-n", "-u", user, "/bin/bash", "-c",
            f'[[ {flag} "$1" ]]', "_", str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _ensure_boxro_user() -> bool:
    if subprocess.run(
        ["getent", "passwd", "boxro"], capture_output=True, check=False,
    ).returncode == 0:
        return True
    proc = subprocess.run(
        [
            "sudo", "-n", "useradd", "--system",
            "--shell", "/usr/sbin/nologin", "--no-create-home", "boxro",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if subprocess.run(
        ["getent", "passwd", "boxro"], capture_output=True, check=False,
    ).returncode == 0:
        return True
    if os.environ.get("CI"):
        _fail(f"CI では boxro ユーザーが要る: {proc.stderr or proc.stdout}")
    print(f"skip: boxro を作れない: {proc.stderr or proc.stdout}")
    return False


def test_chroot_blocks_other_users() -> None:
    if shutil.which("setfacl") is None or shutil.which("getfacl") is None:
        if os.environ.get("CI"):
            _fail("CI では setfacl が要る（apt-get install acl）")
        print("skip: setfacl が無い")
        return
    if not _ensure_boxro_user():
        return
    if subprocess.run(
        ["sudo", "-n", "-u", "nobody", "true"],
        capture_output=True, check=False,
    ).returncode != 0 or subprocess.run(
        ["sudo", "-n", "-u", "boxro", "true"],
        capture_output=True, check=False,
    ).returncode != 0:
        if os.environ.get("CI"):
            _fail("CI では sudo -n -u nobody / boxro が要る")
        print("skip: sudo -n -u nobody / boxro が無い")
        return
    tmp = Path(tempfile.mkdtemp(prefix="boxro-chroot-", dir="/tmp"))
    try:
        srv = tmp / "srv"
        chroot = srv / "boxro"
        secret = chroot / "data" / "forecast" / "forecasts.db"
        secret.parent.mkdir(parents=True)
        secret.write_text("secret\n", encoding="utf-8")
        tmp.chmod(0o755)
        srv.chmod(0o755)
        chroot.chmod(0o755)
        (chroot / "data").chmod(0o755)
        secret.parent.chmod(0o755)
        secret.chmod(0o644)
        env = os.environ.copy()
        env["BOXRO_USER"] = "boxro"
        env["BOXRO_SRV"] = str(srv)
        env["BOXRO_CHROOT"] = str(chroot)
        for _ in range(2):
            proc = subprocess.run(
                [
                    "bash", "-c",
                    f"set -euo pipefail; source {BOXRO_SH.as_posix()!r}; boxro_ensure_chroot",
                ],
                capture_output=True,
                text=True,
                check=False,
                env=env,
            )
            _assert_ok(proc, "boxro_ensure_chroot")
        mode = stat.S_IMODE(chroot.stat().st_mode)
        if mode != 0o750 or mode & 0o022:
            _fail(f"chroot must be 750 with no group/other write, mode={oct(mode)}")
        if stat.S_IMODE(srv.stat().st_mode) & 0o022:
            _fail(f"/srv must stay free of group/other write, mode={oct(stat.S_IMODE(srv.stat().st_mode))}")
        if _acl_perm(chroot, "boxro") != "--x":
            _fail(f"boxro must have only search on the chroot, acl={_acl_perm(chroot, 'boxro')!r}")
        if not _sudo_ok("nobody", "-x", srv):
            _fail("nobody must reach the parent of the chroot, or the denial is not the chroot")
        if _sudo_ok("nobody", "-x", chroot) or _sudo_ok("nobody", "-r", secret):
            _fail("an unrelated user must not traverse the chroot or read the db")
        if not _sudo_ok("boxro", "-x", chroot) or not _sudo_ok("boxro", "-r", secret):
            _fail("boxro must traverse the chroot and read a file under data/")
        if _sudo_ok("boxro", "-r", chroot):
            _fail("boxro must not list the chroot root")
        print("ok: boxro chroot acl")
    finally:
        tmp.chmod(0o755)
        shutil.rmtree(tmp, ignore_errors=True)


def test_dropin_body() -> None:
    proc = subprocess.run(
        [
            "bash",
            "-c",
            f"set -euo pipefail; source {BOXRO_SH.as_posix()!r}; boxro_sshd_dropin_body",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        _fail(f"dropin body rc={proc.returncode} {proc.stderr!r}")
    if proc.stdout != DROPIN:
        _fail(f"drop-in body mismatch: {proc.stdout!r}")
