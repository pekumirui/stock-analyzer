from __future__ import annotations

from pathlib import Path

from tools.overview.modules import dependencies

ROOT = Path(__file__).resolve().parents[2]


def test_nothing_imports_analyzer() -> None:
    bad = {
        src: sorted(t for t in targets if t == "analyzer")
        for src, targets in dependencies(ROOT).items()
        if src != "analyzer"
    }
    bad = {src: targets for src, targets in bad.items() if targets}
    assert not bad, f"analyzer/ はオフライン分析。app・jobs・mcp・tools から import しない。使う処理は app/ に移す: {bad}"


def test_analyzer_opens_sqlite_read_only() -> None:
    bad = [
        f"{path.relative_to(ROOT)}:{n}"
        for path in sorted((ROOT / "analyzer").rglob("*.py"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "sqlite3.connect(" in line and "mode=ro" not in line
    ]
    assert not bad, f"analyzer/ は stock.db を読むだけ。sqlite3.connect('file:...?mode=ro', uri=True) で開く: {bad}"
