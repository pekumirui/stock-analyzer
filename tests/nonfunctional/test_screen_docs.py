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



def test_index_lists_every_screen_doc() -> None:
    index = (ROOT / "docs/index.md").read_text(encoding="utf-8")
    missing = [p.name for p in _screen_docs() if f"](screen/{p.name})" not in index]
    assert not missing, f"docs/index.md の「画面と API 仕様」の表に足す: {missing}"


TICK = re.compile(r"`([^`]+)`")
SELECTOR = re.compile(r"(?<![\w&/])[#.]([A-Za-z][\w-]*)|\b(data-[a-z][\w-]*)")
NOT_SELECTOR = re.compile(r"/|\.(?:md|py|js|json|css|html)$|^\.venv\b")


def _static_text() -> str:
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "static").rglob("*"))
        if p.suffix in {".html", ".js", ".css"} and "vendor" not in p.parts
    )


def _named_selectors() -> list[tuple[str, int, str]]:
    docs = [*_screen_docs(), *SCREEN.glob("SPEC.md"), *(ROOT / ".cursor/skills/verify-stock-analyzer").rglob("*.md")]
    return [
        (path.relative_to(ROOT).as_posix(), n, m.group(1) or m.group(2))
        for path in docs
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        for token in TICK.findall(line)
        if not NOT_SELECTOR.search(token)
        for m in SELECTOR.finditer(token)
    ]


def test_selectors_named_in_screen_docs_exist_in_static() -> None:
    static = _static_text()
    named = _named_selectors()
    assert named
    bad = [f"{rel}:{n} {name}" for rel, n, name in named
           if not re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", static)]
    assert not bad, f"文書が書くセレクタ（id・class・data-*）が static/ に無い。今の名前に直すか、行を消す: {bad}"
