from __future__ import annotations

import gzip
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from sqlalchemy import Boolean, Date, DateTime, Float, Integer, Numeric, create_engine

from app.models import Base
from tools.prodslice import load as loader
from tools.prodslice.dump import dump
from tools.prodslice.plan import PLAN, PROD_USER_VERSION, ByCode, ChildOf, UsedBy, parse_codes

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "deploy" / "prod_ro_command.sh"
RUNNER = ROOT / "deploy" / "prod_ro_run.sh"
PROD_RO_SH = ROOT / "deploy" / "prod_ro.sh"
KEYS = ROOT / "deploy" / "ssh" / "prod_ro_authorized_keys"
PYTHON = Path(sys.executable)


def _dummy(col):
    t = col.type
    if isinstance(t, Boolean):
        return 0
    if isinstance(t, (Integer, Numeric, Float)):
        return 0
    if isinstance(t, DateTime):
        return "2026-01-01 00:00:00"
    if isinstance(t, Date):
        return "2026-01-01"
    enums = getattr(t, "enums", None)
    return enums[0] if enums else "x"


def _insert(con: sqlite3.Connection, table: str, **values) -> None:
    for col in Base.metadata.tables[table].columns:
        if col.name in values or col.nullable or col.server_default is not None:
            continue
        if col.primary_key and isinstance(col.type, Integer):
            continue
        arg = getattr(col.default, "arg", None)
        values[col.name] = arg if isinstance(arg, (str, int, float)) else _dummy(col)
    cols = ",".join(values)
    con.execute(f"INSERT INTO {table} ({cols}) VALUES ({','.join('?' * len(values))})", list(values.values()))


@pytest.fixture
def src_db(tmp_path: Path) -> Path:
    path = tmp_path / "prod.db"
    Base.metadata.create_all(create_engine(f"sqlite:///{path}"))
    con = sqlite3.connect(path)
    for code in ("68570", "72030", "99840"):
        _insert(con, "stocks", code=code, name=f"n{code}", edinet_code=f"E{code[:4]}0")
        _insert(con, "daily_prices", code=code, date="2026-11-27", close=1.0)
    _insert(con, "topix", date="2026-11-27", close=1.0)
    for fid, code in ((1, "68570"), (2, "72030")):
        _insert(con, "xbrl_filings", id=fid, code=code, doc_id=f"D{fid}", source="tdnet")
        _insert(con, "xbrl_contexts", id=fid, filing_id=fid, context_ref=f"c{fid}")
        _insert(con, "xbrl_elements", id=10 * fid, local_name=f"E{fid}", namespace_uri=f"u{fid}")
        _insert(con, "xbrl_facts", id=100 * fid, filing_id=fid, context_id=fid, element_id=10 * fid)
    _insert(con, "xbrl_elements", id=30, local_name="Unused", namespace_uri="u3")
    _insert(con, "xbrl_job_runs", id=1, job_name="j")
    for n in range(3):
        _insert(con, "edinet_filers", edinet_code=f"E{['6857', '7203', '9984'][n]}0")
    _insert(con, "edinet_filers", edinet_code="E99999")
    con.commit()
    con.close()
    return path


def _rows(path: Path, table: str, col: str) -> list:
    con = sqlite3.connect(path)
    try:
        return sorted(r[0] for r in con.execute(f"SELECT {col} FROM {table}"))
    finally:
        con.close()


def test_plan_covers_every_model_table_in_dependency_order():
    names = [t for t, _ in PLAN]
    assert len(names) == len(set(names))
    assert set(names) == set(Base.metadata.tables)
    seen: set[str] = set()
    for table, rule in PLAN:
        cols = {c.name for c in Base.metadata.tables[table].columns}
        if isinstance(rule, ByCode):
            assert set(rule.columns) <= cols, table
        if isinstance(rule, ChildOf):
            assert rule.parent in seen and rule.column in cols, table
            assert rule.parent_column in {c.name for c in Base.metadata.tables[rule.parent].columns}
        if isinstance(rule, UsedBy):
            assert rule.column in cols, table
            for t, c in rule.sources:
                assert t in seen and c in {x.name for x in Base.metadata.tables[t].columns}, (table, t, c)
        seen.add(table)


def test_parse_codes_normalizes_and_rejects():
    assert parse_codes("6857, 72030,262A") == ["68570", "72030", "262A0"]
    assert parse_codes("6857,68570") == ["68570"]
    for bad in ("", "6857;rm", "68", "abcd", ",".join(["1301"] * 51 + ["1332"])):
        with pytest.raises(ValueError):
            parse_codes(bad)


def test_dump_keeps_only_the_codes_and_what_they_reference(src_db: Path, tmp_path: Path):
    out = tmp_path / "slice.sqlite"
    counts = dump(src_db, out, ["68570"])
    assert _rows(out, "stocks", "code") == ["68570", "72030", "99840"]
    assert _rows(out, "daily_prices", "code") == ["68570"]
    assert _rows(out, "xbrl_filings", "id") == [1]
    assert _rows(out, "xbrl_contexts", "filing_id") == [1]
    assert _rows(out, "xbrl_facts", "id") == [100]
    assert _rows(out, "xbrl_elements", "id") == [10]
    assert _rows(out, "topix", "date") == ["2026-11-27"]
    assert "E99999" not in _rows(out, "edinet_filers", "edinet_code")
    assert "xbrl_job_runs" not in counts


def test_load_rebuilds_the_local_db_with_branch_schema(src_db: Path, tmp_path: Path):
    out = tmp_path / "slice.sqlite"
    dump(src_db, out, ["72030"])
    db = loader._db_path()
    counts = loader.load(out, db)
    assert counts["xbrl_facts"] == 1
    assert _rows(db, "xbrl_facts", "id") == [200]
    assert _rows(db, "daily_prices", "code") == ["72030"]
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA user_version").fetchone()[0] == PROD_USER_VERSION
    con.close()
    loader.guard(db, force=False)


def test_guard_refuses_a_backfilled_db(tmp_path: Path):
    db = tmp_path / "stock.db"
    Base.metadata.create_all(create_engine(f"sqlite:///{db}"))
    con = sqlite3.connect(db)
    _insert(con, "daily_prices", code="68570", date="2026-11-27", close=1.0)
    con.commit()
    con.close()
    with pytest.raises(SystemExit):
        loader.guard(db, force=False)
    loader.guard(db, force=True)


def test_full_key_fallback_quotes_the_remote_command(monkeypatch):
    monkeypatch.delenv("PROD_RO_SSH", raising=False)
    monkeypatch.setattr(loader, "_configured", lambda host: host == loader.FULL_HOST)
    cmd = loader.ssh_command(["get", "/api/x?a=1&b=2"])
    assert cmd[-3:] == [loader.REMOTE_COMMAND, "get", "'/api/x?a=1&b=2'"]
    monkeypatch.setattr(loader, "_configured", lambda host: host == loader.RO_HOST)
    assert loader.ssh_command(["get", "/api/x?a=1&b=2"])[-3:] == [loader.RO_HOST, "get", "/api/x?a=1&b=2"]


class _Api(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"path": self.path}).encode()
        self.send_response(404 if "missing" in self.path else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def upstream():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _command(original: str, src_db: Path, upstream: str = "http://127.0.0.1:9") -> subprocess.CompletedProcess:
    env = {**os.environ, "SSH_ORIGINAL_COMMAND": original, "PROD_RO_APP_DIR": str(ROOT),
           "PROD_RO_DB": str(src_db), "PROD_RO_PYTHON": str(PYTHON), "PROD_RO_UPSTREAM": upstream}
    return subprocess.run(["bash", str(COMMAND)], capture_output=True, env=env, check=False)


def test_command_slice_returns_gzipped_sqlite(src_db: Path, tmp_path: Path):
    proc = _command("slice 6857", src_db)
    assert proc.returncode == 0, proc.stderr
    out = tmp_path / "got.sqlite"
    out.write_bytes(gzip.decompress(proc.stdout))
    assert _rows(out, "xbrl_filings", "id") == [1]


def test_command_get_forwards_one_api_get(src_db: Path, upstream: str):
    proc = _command("get /api/stock/68570/financials?statement=PL&periods=8", src_db, upstream)
    assert proc.returncode == 0, proc.stderr
    head, _, body = proc.stdout.partition(b"\n")
    assert head == b"200 application/json"
    assert json.loads(body) == {"path": "/api/stock/68570/financials?statement=PL&periods=8"}
    assert _command("get /api/missing", src_db, upstream).stdout.startswith(b"404 ")


@pytest.mark.parametrize("original", [
    "", "sh", "slice", "slice 6857;id", "slice 6857 7203", "slice $(id)", "get /etc/passwd",
    "get /api/../app", "get /api/x;id", "get /api/x|id", "get http://example.com/api/x", "rm -rf /",
    "get /api/" + "a" * 2100,
    "run", f"run {'a' * 40}", "run HEAD tools/x.py", f"run {'a' * 39} tools/x.py", f"run {'A' * 40} tools/x.py",
    f"run {'a' * 40} ../x.py", f"run {'a' * 40} /etc/x.py", f"run {'a' * 40} tools/../../x.py",
    f"run {'a' * 40} tools/x.sh", f"run {'a' * 40} -c.py", f"run {'a' * 40} tools/x.py extra",
    f"run {'a' * 40} tools/x.py;id",
])
def test_command_rejects_anything_else(src_db: Path, original: str):
    proc = _command(original, src_db)
    assert proc.returncode == 2, (original, proc.stdout, proc.stderr)
    assert proc.stdout == b""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def script_repo(tmp_path: Path, upstream: str) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "tools" / "probe.py").write_text(PROBE.replace("LIVE_PORT", upstream.rsplit(":", 1)[1]), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "probe")
    return repo, _git(repo, "rev-parse", "HEAD")


PROBE = """
import json, os, socket, sqlite3
db = os.environ["PROD_RO_DB"]
here = os.path.dirname(db)


def blocked(action):
    try:
        action()
    except Exception as e:
        return type(e).__name__
    return None


from sqlalchemy import create_engine
print(json.dumps({
    "rows": sqlite3.connect(f"file:{db}?mode=ro", uri=True).execute("SELECT count(*) FROM t").fetchone()[0],
    "engine_rows": create_engine(os.environ["DATABASE_URL"]).connect().exec_driver_sql("SELECT count(*) FROM t").scalar(),
    "uid": os.getuid(),
    "cwd": os.getcwd(),
    "listing": sorted(os.listdir(here)),
    "data": open(os.path.join(here, "data", "a.txt")).read(),
    "write": blocked(lambda: sqlite3.connect(db).execute("INSERT INTO t VALUES (9)")),
    "secret": blocked(lambda: open(os.path.join(here, ".env")).read()),
    "sibling": blocked(lambda: os.listdir(os.path.join(here, "app"))),
    "network": blocked(lambda: socket.create_connection(("127.0.0.1", LIVE_PORT), 2)),
    "source_write": blocked(lambda: open("/tmp/src/x", "w")),
    "scratch": blocked(lambda: open("/tmp/scratch", "w").write("ok")),
    "oom_score_adj": int(open("/proc/self/oom_score_adj").read()),
}), flush=True)
"""


def _run(repo: Path, original: str, runner: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "SSH_ORIGINAL_COMMAND": original, "PROD_RO_APP_DIR": str(repo), "PROD_RO_RUNNER": runner}
    return subprocess.run(["bash", str(COMMAND)], capture_output=True, text=True, env=env, check=False)


def test_command_run_hands_the_committed_tree_to_the_runner(script_repo, tmp_path: Path):
    repo, sha = script_repo
    committed = (repo / "tools" / "probe.py").read_text(encoding="utf-8")
    (repo / "tools" / "probe.py").write_text("uncommitted\n", encoding="utf-8")
    runner = tmp_path / "runner"
    seen = tmp_path / "seen"
    runner.write_text(f'#!/bin/sh\necho "$1" > {seen}\ncat "$1/$2"\nstat -c %a "$1/.."\n', encoding="utf-8")
    runner.chmod(0o755)
    proc = _run(repo, f"run {sha} tools/probe.py", str(runner))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == committed + "755\n"
    assert not Path(seen.read_text().strip()).exists()
    assert _git(repo, "status", "--porcelain") == "M tools/probe.py"
    missing = _run(repo, f"run {sha} tools/absent.py", str(runner))
    assert missing.returncode == 2 and missing.stdout == ""


def test_runner_asks_systemd_for_the_sandbox(tmp_path: Path):
    prod = tmp_path / "prod"
    venv = prod / ".venv"
    for d in (prod / "data", prod / "app", venv / "bin", tmp_path / "src"):
        d.mkdir(parents=True)
    for name in (".env", ".mcp-oauth.json"):
        (prod / name).write_text("")
    con = sqlite3.connect(prod / "stock.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x)")
    con.close()
    assert not (prod / "stock.db-shm").exists()
    (venv / "bin" / "python").symlink_to(sys.executable)
    (tmp_path / "src" / "x.py").write_text("")
    log = tmp_path / "args"
    beside = tmp_path / "beside"
    for tool, body in (("systemd-run", f'printf "%s\\n" "$@" > {log}\nls {prod} > {beside}\n'), ("systemctl", "")):
        fake = tmp_path / tool
        fake.write_text("#!/bin/sh\n" + body)
        fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "PROD_RO_DB": str(prod / "stock.db"),
           "PROD_RO_PYTHON": str(venv / "bin" / "python")}
    proc = subprocess.run(["bash", str(RUNNER), str(tmp_path / "src"), "x.py"], capture_output=True, text=True,
                          env=env, check=False)
    assert proc.returncode == 0, proc.stderr
    args = log.read_text().splitlines()
    props = {args[i + 1] for i, a in enumerate(args) if a == "-p"}
    assert {"DynamicUser=yes", "PrivateNetwork=yes", "ProtectHome=tmpfs", "OOMScoreAdjust=1000",
            "CapabilityBoundingSet=", f"BindReadOnlyPaths={prod}",
            f"BindReadOnlyPaths={tmp_path / 'src'}:/tmp/src"} <= props
    assert not any(p.startswith(("BindPaths=", "ReadWritePaths=", "MemoryMax=", "RuntimeMaxSec=")) for p in props)
    assert "stock.db-shm" in beside.read_text().split() and proc.stderr == ""
    assert not (prod / "stock.db-shm").exists()
    hidden = {p.split("=", 1)[1] for p in props if p.startswith("InaccessiblePaths=")}
    assert hidden == {str(prod / ".env"), str(prod / ".mcp-oauth.json"), str(prod / "app")}
    assert args[-3:] == [str(venv / "bin" / "python"), "-u", "/tmp/src/x.py"]
    assert subprocess.run(["bash", str(RUNNER), str(tmp_path / "src"), "absent.py"], capture_output=True,
                          env=env, check=False).returncode == 2
    sudoers = (ROOT / "deploy" / "sudoers").read_text(encoding="utf-8")
    assert "stock ALL=(root) NOPASSWD: /home/stock/stock-analyzer/deploy/prod_ro_run.sh\n" in sudoers
    assert os.access(RUNNER, os.X_OK)


def test_deploy_leaves_venv_and_db_group_readable_despite_its_umask(tmp_path: Path):
    update = (ROOT / "deploy" / "update.sh").read_text(encoding="utf-8")
    func = "let_group_read_for_prod_run() {" + update.split("let_group_read_for_prod_run() {")[1].split("\n}\n")[0] + "\n}\n"
    assert update.index("umask 077") < update.index("pip install -r requirements.txt") \
        < update.index("jobs/migrate.py") < update.index("\nlet_group_read_for_prod_run\n")
    app = tmp_path / "app"
    setup = (f"umask 077; mkdir -p {app}/.venv/bin {app}/.venv/lib/pkg; touch {app}/.venv/bin/python "
             f"{app}/.venv/lib/pkg/m.py {app}/stock.db {app}/stock.db-wal {app}/.env; chmod 700 {app}/.venv/bin/python; ")
    subprocess.run(["bash", "-c", f"set -euo pipefail; {setup}{func}APP_DIR={app} let_group_read_for_prod_run"],
                   check=True)
    modes = {p.relative_to(app).as_posix(): stat.S_IMODE(p.stat().st_mode) for p in [app, *app.rglob("*")]}
    assert modes == {".": 0o750, ".venv": 0o750, ".venv/bin": 0o750, ".venv/bin/python": 0o750, ".venv/lib": 0o750,
                     ".venv/lib/pkg": 0o750, ".venv/lib/pkg/m.py": 0o640, "stock.db": 0o640, "stock.db-wal": 0o640,
                     ".env": 0o600}


def _can_sandbox() -> bool:
    if not (shutil.which("sudo") and shutil.which("systemd-run")):
        return False
    probe = ["sudo", "-n", "systemd-run", "--quiet", "--wait", "--pipe", "-p", "DynamicUser=yes", "true"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not _can_sandbox(), reason="sudo と systemd-run が要る")
def test_sandboxed_script_reads_the_live_db_and_can_do_nothing_else(script_repo, tmp_path: Path):
    repo, sha = script_repo
    prod = tmp_path / "prod"
    (prod / "data").mkdir(parents=True)
    (prod / "app").mkdir()
    (prod / "data" / "a.txt").write_text("shared")
    (prod / ".env").write_text("SECRET=1\n")
    (prod / ".env").chmod(0o664)
    db = prod / "stock.db"
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("CREATE TABLE t (x)")
    writer.execute("INSERT INTO t VALUES (1)")
    writer.commit()
    db.chmod(0o664)
    for p in (tmp_path, prod, prod / "data"):
        p.chmod(0o755)
    runner = (f"sudo -n env PROD_RO_DB={db} PROD_RO_PYTHON={PYTHON} bash {RUNNER}")
    try:
        procs = [subprocess.Popen(["bash", str(COMMAND)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env={**os.environ, "SSH_ORIGINAL_COMMAND": f"run {sha} tools/probe.py",
                                       "PROD_RO_APP_DIR": str(repo), "PROD_RO_RUNNER": runner}) for _ in range(2)]
        outs = [p.communicate(timeout=120) for p in procs]
        rows_after = writer.execute("SELECT count(*) FROM t").fetchone()[0]
    finally:
        writer.close()
    assert [p.returncode for p in procs] == [0, 0], outs
    assert outs[0][0].replace(str(json.loads(outs[0][0])["uid"]), "U") \
        == outs[1][0].replace(str(json.loads(outs[1][0])["uid"]), "U")
    got = json.loads(outs[0][0])
    assert got.pop("uid") not in (0, os.getuid())
    assert got == {
        "oom_score_adj": 1000,
        "rows": 1, "engine_rows": 1, "cwd": "/tmp/src",
        "listing": [".env", "app", "data", "stock.db", "stock.db-shm", "stock.db-wal"], "data": "shared",
        "write": "OperationalError", "secret": "PermissionError", "sibling": "PermissionError",
        "network": "ConnectionRefusedError", "source_write": "OSError", "scratch": None,
    }
    assert rows_after == 1


def test_client_refuses_commits_the_server_cannot_fetch(script_repo, monkeypatch):
    from tools.prodslice import run as runner

    repo, sha = script_repo
    monkeypatch.chdir(repo)
    with pytest.raises(SystemExit, match="push"):
        runner.resolve_pushed_commit("HEAD", "tools/probe.py")
    with pytest.raises(SystemExit, match="absent.py"):
        runner.resolve_pushed_commit("HEAD", "tools/absent.py")
    _git(repo, "update-ref", "refs/remotes/origin/x", sha)
    assert runner.resolve_pushed_commit("HEAD", "tools/probe.py") == sha


def _prod_ro(func: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f"set -euo pipefail; source {PROD_RO_SH.as_posix()!r}; {func}"],
                          capture_output=True, text=True, env={**os.environ, **env}, check=False)


def test_repo_key_file_is_restricted_to_the_command():
    text = KEYS.read_text(encoding="utf-8")
    assert "PRIVATE" not in text
    live = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert live and all(ln.startswith('restrict,command="/home/stock/stock-analyzer/deploy/prod_ro_command.sh" ')
                        for ln in live)
    proc = _prod_ro(f"prod_ro_validate_authorized_keys {KEYS.as_posix()!r}", {})
    assert proc.returncode == 0, proc.stderr
    provision = (ROOT / "deploy" / "provision.sh").read_text(encoding="utf-8")
    assert 'source "$APP_DIR/deploy/prod_ro.sh"' in provision and "if ! prod_ro_apply; then" in provision
    assert os.access(COMMAND, os.X_OK)


def test_apply_appends_once_and_rejects_loose_keys(tmp_path: Path):
    cmd = tmp_path / "prod_ro_command.sh"
    cmd.write_text("#!/bin/sh\n", encoding="utf-8")
    cmd.chmod(cmd.stat().st_mode | stat.S_IXUSR)
    pub = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIC1s9nI8rGa78Ro/vU152FHM2kZ89UbCHNYLfgXQLhaE t"
    src = tmp_path / "keys"
    dest = tmp_path / "authorized_keys"
    dest.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA deploy\n")
    env = {"PROD_RO_COMMAND": str(cmd), "PROD_RO_AUTH_SRC": str(src), "PROD_RO_AUTH_DEST": str(dest),
           "PROD_RO_USER": os.environ.get("USER", "nobody")}
    line = f'restrict,command="{cmd}" {pub}'
    src.write_text(line + "\n")
    first = _prod_ro("prod_ro_apply", env)
    assert first.returncode == 0, first.stderr
    second = _prod_ro("prod_ro_apply", env)
    assert "authorized_keys unchanged" in second.stdout
    assert dest.read_text().count(line) == 1
    for bad in (f'command="{cmd}" {pub}', f'restrict,command="/bin/sh" {pub}',
                f'restrict,port-forwarding,command="{cmd}" {pub}', f'restrict,pty,command="{cmd}" {pub}'):
        src.write_text(bad + "\n")
        proc = _prod_ro("prod_ro_apply", env)
        assert proc.returncode != 0, bad


def test_proxy_forwards_api_gets_and_serves_the_rest_locally(tmp_path: Path, monkeypatch):
    from starlette.testclient import TestClient

    from tools.prodslice import proxy

    log = tmp_path / "args"
    fake = tmp_path / "ssh"
    fake.write_text(f'#!/bin/sh\necho "$@" > {log}\nprintf \'200 application/json\\n{{"ok": true}}\'\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("PROD_RO_SSH", "fake-host")
    client = TestClient(proxy.app)
    r = client.get("/api/stock/68570/financials?statement=PL&periods=8")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert log.read_text().split()[-3:] == ["fake-host", "get", "/api/stock/68570/financials?statement=PL&periods=8"]
    assert client.post("/api/v1/tables/68570/ingest").status_code == 405
    assert client.get("/app").status_code == 200
    assert proxy.split_reply(b"oops") == (502, "text/plain; charset=utf-8", b"oops")


def test_run_sh_prod_end_to_end_through_the_command(src_db: Path, tmp_path: Path, monkeypatch, capsys):
    fake = tmp_path / "ssh"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "while [[ \"$1\" == -* ]]; do shift 2; done\n"
        "shift\n"
        f"SSH_ORIGINAL_COMMAND=\"$*\" PROD_RO_APP_DIR={str(ROOT)!r} PROD_RO_DB={str(src_db)!r} "
        f"PROD_RO_PYTHON={str(PYTHON)!r} exec bash {str(COMMAND)!r}\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("PROD_RO_SSH", "fake-host")
    assert loader.main(["6857", "9984"]) == 0
    db = loader._db_path()
    assert _rows(db, "daily_prices", "code") == ["68570", "99840"]
    assert _rows(db, "xbrl_facts", "id") == [100]
    assert "68570, 99840" in capsys.readouterr().out
