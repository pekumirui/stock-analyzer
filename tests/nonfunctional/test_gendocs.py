from __future__ import annotations

import subprocess
from pathlib import Path

from tools.ci import gendocs


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "docs" / "gen").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    _git(repo, "config", "user.email", "gendocs-test@example.com")
    _git(repo, "config", "user.name", "gendocs-test")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "docs" / "JOBS.md").write_text("a\n古い\nb\n", encoding="utf-8")
    (repo / "docs" / "gen" / "gone.md").write_text("消える\n", encoding="utf-8")
    (repo / "docs" / "hand.md").write_text("手書き\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed")
    return repo


def _fake_rebuild(repo: Path):
    def rebuild(_dumps: list[Path]) -> None:
        (repo / "docs" / "JOBS.md").write_text("a\n新しい\nb\n", encoding="utf-8")
        (repo / "docs" / "gen" / "new.md").write_text("増える\n", encoding="utf-8")
        (repo / "docs" / "gen" / "gone.md").unlink(missing_ok=True)

    return rebuild


def test_patch_from_a_stale_run_makes_the_next_run_pass(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    monkeypatch.setattr(gendocs, "ROOT", repo)
    monkeypatch.setattr(gendocs, "rebuild", _fake_rebuild(repo))
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_SHA", "abc")
    patch = tmp_path / "docs.patch"

    assert gendocs.main([str(patch), "dump.json"]) == 1
    out = capsys.readouterr().out
    assert "M\tdocs/JOBS.md" in out and "A\tdocs/gen/new.md" in out and "D\tdocs/gen/gone.md" in out
    assert "docs/hand.md" not in out
    assert "gh run download 123 -n docs-patch" in out and "git apply --3way" in out
    assert _git(repo, "diff", "--cached", "--name-only") == ""

    _git(repo, "checkout", "-q", "--", ".")
    _git(repo, "clean", "-qfd")
    _git(repo, "apply", "--3way", str(patch))
    _git(repo, "commit", "-q", "-m", "docs")
    patch.unlink()

    assert gendocs.main([str(patch), "dump.json"]) == 0
    assert not patch.exists()
