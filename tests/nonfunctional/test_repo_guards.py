from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENDORED = ROOT / "tests/nonfunctional/vendored.json"
NEVER_TRACKED = (".env", "stock.db", "rclone.conf")


def _tracked(*paths: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", *paths], cwd=ROOT, capture_output=True, check=True)
    return sorted(p for p in out.stdout.decode().split("\0") if p)


def vendored_digests() -> dict[str, str]:
    digests = {}
    for top in json.loads(VENDORED.read_text(encoding="utf-8")):
        h = hashlib.sha256()
        for rel in _tracked(top):
            h.update(rel.encode() + b"\0" + (ROOT / rel).read_bytes() + b"\0")
        digests[top] = h.hexdigest()
    return digests


def test_vendored_code_is_unchanged() -> None:
    want = json.loads(VENDORED.read_text(encoding="utf-8"))
    got = vendored_digests()
    assert got == want, f"外から持ってきたコードは書き換えない。入れ替えたときだけ {VENDORED.name} を {json.dumps(got, indent=1)} にする"


def test_mcp_is_not_a_package() -> None:
    assert not (ROOT / "mcp/__init__.py").exists(), "mcp/__init__.py を置くと公式 SDK の mcp と衝突する"


def test_secrets_and_data_are_not_tracked() -> None:
    bad = [
        p for p in _tracked()
        if Path(p).name in NEVER_TRACKED or p.startswith(".venv/") or (p.endswith(".pdf") and not p.startswith("tests/"))
    ]
    assert not bad, f"秘密・DB・仮想環境・PDF はコミットしない: {bad}"


def test_commits_on_main_are_refused_by_the_hook(tmp_path: Path) -> None:
    hook = ROOT / ".githooks/pre-commit"
    for setup in ("setup.sh", "setup.ps1"):
        assert "git config core.hooksPath .githooks" in (ROOT / setup).read_text(encoding="utf-8"), setup

    def commit(branch: str) -> int:
        repo = tmp_path / branch.replace("/", "_")
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}
        subprocess.run(["git", "init", "-q", "-b", branch, str(repo)], check=True)
        subprocess.run(["git", "config", "core.hooksPath", str(hook.parent)], cwd=repo, check=True)
        return subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo, env=env, capture_output=True).returncode

    assert commit("main") != 0
    assert commit("chore/KAB-1") == 0


def test_code_reads_irbank_only_through_the_api() -> None:
    banned = r"https?://(www\.)?irbank\.net|irbank\.net/api/"
    got = subprocess.run(
        ["git", "grep", "-nIiE", banned, "--", ".", ":!tests", ":!*.md"], cwd=ROOT, capture_output=True, text=True,
    )
    assert got.returncode == 1 and not got.stdout, (
        "IRBANK の規約は API（app/irbank_api.py）を除く自動取得を禁じている（KAB-900。docs/jobs/corpus.md）。"
        f"irbank.net のページと api.irbank.net/api/market-files は読まない: {got.stdout or got.stderr}"
    )
