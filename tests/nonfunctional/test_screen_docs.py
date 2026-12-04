from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCREEN = ROOT / "docs/screen"
SHARED_DOCS = {"SPEC.md", "api.md"}
GENERATED_ONLY = {"screener"}
FIRST, LAST = "誰のための画面か", "対象外"


def _tabs() -> set[str]:
    return set(re.findall(r'data-tab="([a-z]+)"', (ROOT / "static/index.html").read_text(encoding="utf-8")))


def _screen_docs() -> list[Path]:
    return sorted(p for p in SCREEN.glob("*.md") if p.name not in SHARED_DOCS)


def test_every_tab_has_a_screen_doc() -> None:
    missing = sorted(t for t in _tabs() - GENERATED_ONLY if not (SCREEN / f"{t}.md").is_file())
    assert not missing, f"data-tab と同じ名前で docs/screen/<id>.md を置く（docs/screen/SPEC.md）: {missing}"


def test_screen_docs_open_with_audience_and_close_with_out_of_scope() -> None:
    bad = []
    for path in _screen_docs():
        heads = re.findall(r"^## (.+)$", path.read_text(encoding="utf-8"), flags=re.M)
        if not heads or heads[0] != FIRST or heads[-1] != LAST:
            bad.append(f"{path.name}: {heads}")
    assert not bad, f"画面仕様書は「## {FIRST}」で始め「## {LAST}」で終える（docs/screen/SPEC.md）:\n" + "\n".join(bad)

