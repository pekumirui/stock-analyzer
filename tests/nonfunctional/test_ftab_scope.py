from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "static" / "js"


def _ftab_selectors() -> list[tuple[str, str]]:
    found = []
    for path in sorted(JS.glob("*.js")):
        src = path.read_text(encoding="utf-8")
        for sel in re.findall(r'querySelectorAll\("([^"]*\.ftab[^"]*)"\)', src):
            found.append((path.name, sel))
    return found


def test_ftab_groups_are_selected_inside_their_container() -> None:
    selectors = _ftab_selectors()
    assert selectors
    loose = [(name, sel) for name, sel in selectors if not sel.lstrip().startswith("#")]
    assert not loose, loose
