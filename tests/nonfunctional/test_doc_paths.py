from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCOPE = (".cursor/skills", ".claude/skills", ".agents/skills", ".claude/memory", "analyzer", "README.md", "AGENTS.md", "*/AGENTS.md", "docs", "deploy/README.md")
TOP = ("app/", "jobs/", "tools/", "static/", "docs/", "tests/", "config/", "deploy/", "analyzer/", "mcp/", ".cursor/", ".claude/", ".agents/", ".github/")
PLACEHOLDER = set("<>*{}$")
TICK = re.compile(r"`([^`\s]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
GENERATED = re.compile(r"^docs/(?:.*/gen/|dataflow/|overview/|schema/|(?:SCHEMA|JOBS|SCREENS|DATA_FLOW|SETTINGS)\.md)")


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


CLOCK = re.compile(r"(?<![\d:T+])\d{1,2}:\d{2}(?![:\d])")
HOUR_RANGE = re.compile(r"(?<![\d-])\d{1,2}\s?[〜–-]\s?\d{1,2}\s?時(?!点)")
EXTERNAL_TIMES = (
    ("docs/OVERVIEW.md", "14:30 の発表"),
    ("docs/jobs/common.md", "16:00 CET"),
    ("docs/jobs/common.md", "「15時以降」と書くので 15:00"),
    ("docs/jobs/common.md", "速報はふつう 15 時の数分前に上がる"),
    ("docs/jobs/corpus.md", "東証現物の取引終了時刻"),
    ("docs/jobs/market.md", "（8:00）"),
    ("docs/jobs/market.md", "（2026-12-22 は 10:32）"),
    ("docs/screen/api.md", "日付だけは 0:00"),
)


def test_docs_link_the_timetable_instead_of_copying_run_times() -> None:
    bad = [
        f"{rel}:{n} {line.strip()[:80]}"
        for rel in _docs()
        for n, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1)
        if (CLOCK.search(line) or HOUR_RANGE.search(line))
        and not any(rel == f and part in line for f, part in EXTERNAL_TIMES)
    ]
    assert not bad, (
        "ジョブの時刻は deploy/crontab と deploy/*.timer から作る docs/JOBS.md にだけ置く。"
        "時刻を書かずに [JOBS.md](docs/JOBS.md) へリンクし、順番は「X は Y のあと」と書く。"
        f"外部の時刻（TDnet・東証・ECB など）なら EXTERNAL_TIMES に足す: {bad}"
    )


@pytest.mark.parametrize(("line", "hit"), [
    ("日次バッチは 19:30 に走る", True),
    ("XBRL は 12〜23 時の毎時", True),
    ("窓は 4:25 から", True),
    ("その日の 23:59:59 から読める", False),
    ("`YYYY-MM-DDTHH:MM[:SS][+09:00]`", False),
    ("2026-12-15T10:30 の開示", False),
    ("2026-12 時点の確報", False),
    ("cron の `:10`・`:20` は置かない", False),
])
def test_run_time_patterns(line: str, hit: bool) -> None:
    assert bool(CLOCK.search(line) or HOUR_RANGE.search(line)) is hit
