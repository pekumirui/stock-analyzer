from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CSS = sorted((ROOT / "static/css").glob("*.css"))
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
WHITE = {"#fff", "#ffffff"}


def _rules() -> list[tuple[str, list[str], str]]:
    out = []
    for path in CSS:
        text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
        for m in RULE.finditer(text):
            selectors = [s.strip() for s in m.group(1).split(",")]
            out.append((path.name, selectors, m.group(2)))
    return out


def _decl(body: str, prop: str) -> str | None:
    m = re.search(rf"(?:^|;)\s*{re.escape(prop)}\s*:\s*([^;]+)", body)
    return m.group(1).strip().lower() if m else None


def test_page_and_panel_share_one_white() -> None:
    root = [body for _, sel, body in _rules() if ":root" in sel]
    assert root, "static/css に :root が無い"
    got = {v: _decl(" ;".join(root), v) for v in ("--bg", "--panel")}
    assert set(got.values()) <= WHITE, f"ページと区画の背景は同じ白にする（灰色の上に白いカードを浮かせない）: {got}"


def test_value_colors_keep_their_meaning() -> None:
    rules = _rules()
    color = {s: _decl(body, "color") for _, sel, body in rules for s in sel if s in (".pos", ".neg")}
    assert color == {".pos": "var(--up)", ".neg": "var(--down)"}, f".pos は --up、.neg は --down にする: {color}"
    bad = [f"{n}: {', '.join(sel)}" for n, sel, body in rules
           if any(".loss" in s for s in sel) and "var(--up)" in body]
    assert not bad, "赤字の .loss に --up を使わない。下段の前年比プラスと同じ赤に見える（KAB-606）。--loss を使う:\n" + "\n".join(bad)


def test_no_frame_or_width_cap_around_screens() -> None:
    rules = _rules()
    capped = [f"{n}: {', '.join(sel)}" for n, sel, body in rules if "main" in sel and _decl(body, "max-width")]
    assert not capped, "main に最大幅を掛けない。ビューポート幅いっぱいに出す:\n" + "\n".join(capped)
    rounded = [f"{n}: {', '.join(sel)}" for n, sel, body in rules
               if any(re.search(r"\.panel\b", s) for s in sel) and _decl(body, "border-radius")]
    assert not rounded, ".panel に角丸を付けない。区切りは角丸なしの 1px 罫線にする:\n" + "\n".join(rounded)


def test_no_decorative_fonts_or_gradients() -> None:
    bad = [p.name for p in CSS if re.search(r"gradient\(|@font-face", p.read_text(encoding="utf-8"))]
    assert not bad, f"装飾のフォントとグラデーションを足さない（情報密度を優先する）: {bad}"
