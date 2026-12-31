from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SH = ROOT / "deploy" / "certbot.sh"
PROVISION = ROOT / "deploy" / "provision.sh"
DOMAIN = "kabukpi.test"
WWW = "www.kabukpi.test"

_CERTBOT = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "${CERTBOT_LOG}"
n=0
if [[ -f "${CERTBOT_COUNT}" ]]; then
  n="$(tr -d '\n' < "${CERTBOT_COUNT}")"
fi
n=$((n + 1))
printf '%s\n' "$n" > "${CERTBOT_COUNT}"
mode="${CERTBOT_STUB_MODE:-ok}"
if [[ "$mode" == "lock_then_ok" && "$n" -lt 3 ]]; then
  echo "Another instance of Certbot is already running." >&2
  exit 1
fi
if [[ "$mode" == "lock" ]]; then
  echo "Another instance of Certbot is already running." >&2
  exit 1
fi
if [[ "$mode" == "fail" ]]; then
  echo "certbot failed for another reason" >&2
  exit 1
fi
if [[ "$mode" == "lock_then_ready" ]]; then
  mkdir -p "${CERT_LIVE}"
  cp "${CERT_READY_SRC}/fullchain.pem" "${CERT_LIVE}/fullchain.pem"
  cp "${CERT_READY_SRC}/privkey.pem" "${CERT_LIVE}/privkey.pem"
  echo "Another instance of Certbot is already running." >&2
  exit 1
fi
exit 0
"""


def _fail(msg: str) -> None:
    raise AssertionError(msg)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _openssl(*args: str) -> None:
    proc = subprocess.run(
        ["openssl", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        _fail(f"openssl {' '.join(args)} failed: {proc.stderr or proc.stdout}")


def _self_signed(live: Path, names: tuple[str, ...], *, expired: bool = False) -> None:
    live.mkdir(parents=True, exist_ok=True)
    key = live / "privkey.pem"
    cert = live / "fullchain.pem"
    req = live / "req.pem"
    san = ",".join(f"DNS:{name}" for name in names)
    _openssl(
        "req", "-new", "-newkey", "rsa:2048", "-nodes",
        "-subj", f"/CN={names[0]}",
        "-addext", f"subjectAltName={san}",
        "-keyout", str(key), "-out", str(req),
    )
    if expired:
        _sign_expired(live, req, cert)
    else:
        _openssl(
            "x509", "-req", "-in", str(req), "-signkey", str(key),
            "-out", str(cert), "-days", "2", "-copy_extensions", "copy",
        )
    req.unlink()


def _sign_expired(live: Path, req: Path, cert: Path) -> None:
    ca_key = live / "ca.key"
    ca_cert = live / "ca.pem"
    index = live / "index.txt"
    serial = live / "serial"
    cnf = live / "openssl.cnf"
    index.write_text("", encoding="utf-8")
    serial.write_text("1000\n", encoding="utf-8")
    cnf.write_text(
        "\n".join(
            [
                "[ ca ]",
                "default_ca = CA_default",
                "[ CA_default ]",
                f"dir = {live}",
                "database = $dir/index.txt",
                "serial = $dir/serial",
                "new_certs_dir = $dir",
                "certificate = $dir/ca.pem",
                "private_key = $dir/ca.key",
                "default_md = sha256",
                "policy = policy_any",
                "copy_extensions = copy",
                "[ policy_any ]",
                "commonName = supplied",
                "",
            ]
        ),
        encoding="utf-8",
    )
    _openssl(
        "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
        "-subj", "/CN=test-ca",
        "-keyout", str(ca_key), "-out", str(ca_cert),
    )
    _openssl(
        "ca", "-batch", "-config", str(cnf),
        "-in", str(req), "-out", str(cert),
        "-startdate", "20200101000000Z", "-enddate", "20200102000000Z",
    )
    for leftover in (ca_key, ca_cert, index, serial, cnf, live / "index.txt.attr", live / "1000.pem"):
        leftover.unlink(missing_ok=True)


def _world(tmp_path: Path, *, mode: str = "ok") -> dict[str, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write(bin_dir / "certbot", _CERTBOT)
    live = tmp_path / "live"
    live.mkdir()
    acme = tmp_path / "acme"
    acme.mkdir()
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join([str(bin_dir), env.get("PATH", "")])
    env["DOMAIN"] = DOMAIN
    env["WWW"] = WWW
    env["CERT_LIVE"] = str(live)
    env["ACME_ROOT"] = str(acme)
    env["CERTBOT_BIN"] = str(bin_dir / "certbot")
    env["CERTBOT_LOG"] = str(tmp_path / "certbot.log")
    env["CERTBOT_COUNT"] = str(tmp_path / "certbot.count")
    env["CERTBOT_STUB_MODE"] = mode
    env["CERTBOT_LOCK_TRIES"] = "3"
    env["CERTBOT_LOCK_SLEEP"] = "0"
    env.pop("CERTBOT_EMAIL", None)
    return env


def _ensure(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; certbot_ensure',
            "bash",
            str(SH),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _log_lines(env: dict[str, str]) -> list[str]:
    path = Path(env["CERTBOT_LOG"])
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line]


def _count(env: dict[str, str]) -> int:
    path = Path(env["CERTBOT_COUNT"])
    if not path.is_file():
        return 0
    return int(path.read_text(encoding="utf-8").strip() or "0")


def test_shell_syntax() -> None:
    for path in (SH, PROVISION):
        chk = subprocess.run(
            ["bash", "-n", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if chk.returncode != 0:
            _fail(f"bash -n {path.name} failed: {chk.stderr or chk.stdout}")


def test_provision_ensures_certificate_via_helper() -> None:
    text = PROVISION.read_text(encoding="utf-8")
    source_at = text.find('source "$APP_DIR/deploy/certbot.sh"')
    call_at = text.find("\n  certbot_ensure\n")
    if source_at < 0 or call_at < 0:
        _fail("provision.sh must source deploy/certbot.sh and call certbot_ensure")
    if "certbot certonly" in text:
        _fail("provision.sh must not invoke certbot certonly itself")
    if source_at > call_at:
        _fail("certbot.sh must be sourced before certbot_ensure")


def test_valid_cert_skips_certbot(tmp_path: Path) -> None:
    env = _world(tmp_path, mode="fail")
    _self_signed(Path(env["CERT_LIVE"]), (DOMAIN, WWW))
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"valid cert should skip certbot: {proc.stderr or proc.stdout}")
    if _count(env) != 0:
        _fail(f"valid cert still started certbot: {_log_lines(env)}")
    if "certbot: keep" not in proc.stdout:
        _fail(f"skip path should say keep: {proc.stdout}")


def test_missing_cert_runs_certbot(tmp_path: Path) -> None:
    env = _world(tmp_path)
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"missing cert should issue: {proc.stderr or proc.stdout}")
    lines = _log_lines(env)
    if len(lines) != 1:
        _fail(f"missing cert should start certbot once: {lines}")
    joined = lines[0]
    if f"-d {DOMAIN}" not in joined or f"-d {WWW}" not in joined:
        _fail(f"issue must request apex and www: {joined}")
    if "--expand" not in joined or f"--cert-name {DOMAIN}" not in joined:
        _fail(f"issue must expand the named cert: {joined}")


def test_cert_without_www_runs_certbot(tmp_path: Path) -> None:
    env = _world(tmp_path)
    _self_signed(Path(env["CERT_LIVE"]), (DOMAIN,))
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"cert missing www should issue: {proc.stderr or proc.stdout}")
    if _count(env) != 1:
        _fail(f"cert missing www should start certbot: {_log_lines(env)}")


def test_expired_cert_runs_certbot(tmp_path: Path) -> None:
    env = _world(tmp_path)
    _self_signed(Path(env["CERT_LIVE"]), (DOMAIN, WWW), expired=True)
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"expired cert should issue: {proc.stderr or proc.stdout}")
    if _count(env) != 1:
        _fail(f"expired cert should start certbot: {_log_lines(env)}")


def test_missing_privkey_runs_certbot(tmp_path: Path) -> None:
    env = _world(tmp_path)
    live = Path(env["CERT_LIVE"])
    _self_signed(live, (DOMAIN, WWW))
    (live / "privkey.pem").unlink()
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"missing privkey should issue: {proc.stderr or proc.stdout}")
    if _count(env) != 1:
        _fail(f"missing privkey should start certbot: {_log_lines(env)}")


def test_sslip_domain_does_not_require_www(tmp_path: Path) -> None:
    env = _world(tmp_path, mode="fail")
    env["DOMAIN"] = "133.18.154.227.sslip.io"
    env["WWW"] = ""
    _self_signed(Path(env["CERT_LIVE"]), ("133.18.154.227.sslip.io",))
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"sslip cert should skip certbot: {proc.stderr or proc.stdout}")
    if _count(env) != 0:
        _fail(f"sslip cert still started certbot: {_log_lines(env)}")


def test_lock_retries_then_succeeds(tmp_path: Path) -> None:
    env = _world(tmp_path, mode="lock_then_ok")
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"lock then success should finish: {proc.stderr or proc.stdout}")
    if _count(env) != 3:
        _fail(f"lock should retry until certbot runs: count={_count(env)} log={_log_lines(env)}")
    if "another instance is running" not in proc.stdout:
        _fail(f"retry path should say it waited: {proc.stdout}")


def test_lock_exhausted_fails(tmp_path: Path) -> None:
    env = _world(tmp_path, mode="lock")
    proc = _ensure(env)
    if proc.returncode == 0:
        _fail("persistent lock must fail the deploy")
    if _count(env) != 3:
        _fail(f"persistent lock should use all tries: count={_count(env)}")
    if "still running" not in (proc.stderr + proc.stdout):
        _fail(f"exhausted lock should say so: {proc.stderr or proc.stdout}")


def test_other_certbot_error_does_not_retry(tmp_path: Path) -> None:
    env = _world(tmp_path, mode="fail")
    proc = _ensure(env)
    if proc.returncode == 0:
        _fail("non-lock certbot failure must fail the deploy")
    if _count(env) != 1:
        _fail(f"non-lock failure must not retry: count={_count(env)}")


def test_lock_wait_keeps_cert_if_other_instance_finished(tmp_path: Path) -> None:
    env = _world(tmp_path, mode="lock_then_ready")
    ready = tmp_path / "ready"
    _self_signed(ready, (DOMAIN, WWW))
    env["CERT_READY_SRC"] = str(ready)
    proc = _ensure(env)
    if proc.returncode != 0:
        _fail(f"lock wait should keep a cert the other instance wrote: {proc.stderr or proc.stdout}")
    if _count(env) != 1:
        _fail(f"after the other instance wrote a valid cert, certbot must stop: count={_count(env)}")
    if "certbot: keep" not in proc.stdout:
        _fail(f"ready cert after wait should say keep: {proc.stdout}")
