from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCOPE = (".cursor/skills", ".claude/skills", ".agents/skills", ".claude/memory", "analyzer", "README.md", "AGENTS.md", "*/AGENTS.md", "docs", "deploy/README.md", "data/xbrl_golden/README.md")
TOP = ("app/", "jobs/", "tools/", "static/", "docs/", "tests/", "config/", "deploy/", "analyzer/", "mcp/", ".cursor/", ".claude/", ".agents/", ".github/")
PLACEHOLDER = set("<>*{}$")
TICK = re.compile(r"`([^`\s]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
GENERATED = re.compile(r"^docs/(?:.*/gen/|dataflow/|overview/|schema/(?!states\.md)|(?:SCHEMA|JOBS|SCREENS|DATA_FLOW|SETTINGS)\.md)")


def _git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, text=True).stdout
    return [p for p in out.split("\0") if p]


def _docs() -> list[str]:
    return sorted(p for p in _git("ls-files", "-z", "-co", "--exclude-standard", "--", *SCOPE) if p.endswith(".md") and not GENERATED.match(p) and (ROOT / p).is_file())


def _cited(rel: str) -> list[tuple[int, str, Path]]:
    hits = []
    for n, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
        for token in (t.split("（")[0] for t in TICK.findall(line)):
            if token.startswith(TOP) and not PLACEHOLDER & set(token):
                hits.append((n, token, ROOT / token.split(":")[0].split("#")[0].rstrip(".,")))
        for target in LINK.findall(line):
            if "://" not in target and not target.startswith(("#", "mailto:")):
                hits.append((n, target, (ROOT / rel).parent / target.split("#")[0]))
    return hits


def _runtime_output(path: Path) -> bool:
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT):
        return False
    rel = resolved.relative_to(ROOT).as_posix()
    return subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=ROOT, check=False).returncode == 0


def test_paths_named_in_skills_and_guides_exist() -> None:
    bad = [
        f"{rel}:{n} {token}"
        for rel in _docs()
        for n, token, path in _cited(rel)
        if not path.exists() and not _runtime_output(path)
    ]
    assert not bad, f"文書が指すパスが無い。今のパスに直すか、行を消す（.gitignore にある実行時の出力は除く）: {bad}"


SIZE = re.compile(r"\d[\d,.]*\s?(?:[KMGT]i?B)\b")


def test_docs_do_not_state_sizes() -> None:
    bad = [
        f"{rel}:{n} {m}"
        for rel in _docs()
        if not rel.startswith(".claude/memory/")
        for n, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1)
        for m in SIZE.findall(line)
    ]
    assert not bad, f"容量はすぐ古くなるので文書に書かない。要るときは本番で測る: {bad}"
