from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MEMORY = ROOT / ".claude" / "memory"
INDEX = MEMORY / "MEMORY.md"
ENTRY = re.compile(r"^- \[[^\]]+\]\(([^)]+\.md)\) — (?:(?!\]\().)+$")
WIKILINK = re.compile(r"\[\[([^\]]+)\]\]")
CITED = re.compile(r"\.claude/memory/([\w.-]+\.md)")


def _memory_files() -> set[str]:
    return {p.name for p in MEMORY.glob("*.md")} - {INDEX.name}


def _repo_md() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "-co", "--exclude-standard", "*.md"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    return sorted(p for p in out.split("\0") if p and (ROOT / p).is_file())


def test_every_index_line_is_one_entry() -> None:
    bad = [line for line in INDEX.read_text(encoding="utf-8").splitlines() if line and not ENTRY.match(line)]
    assert not bad, f"MEMORY.md は 1 行 1 件で `- [題](file.md) — 要約` の形にする。直す行: {bad}"


def test_index_lists_exactly_the_memory_files() -> None:
    lines = INDEX.read_text(encoding="utf-8").splitlines()
    indexed = [m.group(1) for line in lines if (m := ENTRY.match(line))]
    files = _memory_files()
    missing = sorted(files - set(indexed))
    dangling = sorted(set(indexed) - files)
    twice = sorted({name for name in indexed if indexed.count(name) > 1})
    assert not (missing or dangling or twice), (
        f"MEMORY.md に足す: {missing} / MEMORY.md から消すかファイルを足す: {dangling} / 2 回書かれている: {twice}"
    )


def test_wikilinks_point_at_memory_files() -> None:
    files = _memory_files()
    bad = [
        f"{path.name}: [[{name}]]"
        for path in sorted(MEMORY.glob("*.md"))
        for name in WIKILINK.findall(path.read_text(encoding="utf-8"))
        if f"{name}.md" not in files
    ]
    assert not bad, f"[[名前]] の先の .claude/memory/<名前>.md が無い。リンクを消すかファイルをコミットする: {bad}"


def test_repo_cites_only_existing_memory_files() -> None:
    files = _memory_files() | {INDEX.name}
    bad = [
        f"{rel}: .claude/memory/{name}"
        for rel in _repo_md()
        for name in CITED.findall((ROOT / rel).read_text(encoding="utf-8"))
        if name not in files
    ]
    assert not bad, f"無いメモリを指している。指す先を直すか、行を消す: {bad}"
