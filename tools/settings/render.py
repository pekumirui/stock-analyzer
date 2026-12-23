from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = "docs/SETTINGS.md"
REBUILD = "python -m tools.settings.render"
ENV_SCOPE = ("app", "jobs", "mcp")
VENDORED = ("app/xbrlp", "app/edinet_wrapper")
CONSTANT_FILES = ("app/config.py", "app/db.py", "app/paper_trade/margin.py", "jobs/ops/backup_db.py", "jobs/ops/backup_data.py", "jobs/ops/backup_store.py")
MAX_VALUE = 90


def _cell(text: str) -> str:
    text = " ".join(text.split()).replace("|", "\\|")
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 1] + "…"


def _env_reads(tree: ast.AST, source: str) -> list[tuple[str, str]]:
    fallback = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or):
            for v in n.values[:-1]:
                fallback[id(v)] = n.values[-1]
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call) or not n.args or not isinstance(n.func, ast.Attribute):
            continue
        f = n.func
        if not (f.attr == "getenv" or (f.attr == "get" and ast.unparse(f.value) == "os.environ")):
            continue
        key = n.args[0]
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            continue
        default = n.args[1] if len(n.args) > 1 else fallback.get(id(n))
        out.append((key.value, "" if default is None else ast.get_source_segment(source, default) or ""))
    return out


def _sources(root: Path) -> list[Path]:
    paths = []
    for top in ENV_SCOPE:
        for path in sorted((root / top).rglob("*.py")):
            if not path.relative_to(root).as_posix().startswith(VENDORED):
                paths.append(path)
    return paths


def env_table(root: Path = ROOT) -> dict[str, tuple[set[str], set[str]]]:
    table: dict[str, tuple[set[str], set[str]]] = {}
    for path in _sources(root):
        rel = path.relative_to(root).as_posix()
        source = path.read_text(encoding="utf-8")
        for name, default in _env_reads(ast.parse(source), source):
            defaults, files = table.setdefault(name, (set(), set()))
            defaults.add(default)
            files.add(rel)
    return table


def constants(path: Path) -> list[tuple[str, str]]:
    out = []
    source = path.read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else getattr(node, "target", None)
        value = getattr(node, "value", None)
        if isinstance(target, ast.Name) and target.id.isupper() and value is not None:
            out.append((target.id, ast.get_source_segment(source, value) or ""))
    return out


def _page(root: Path) -> str:
    lines = [
        "# 設定と定数",
        "",
        f"環境変数と主な定数を、コードから AST で読んで並べる。作り直しは `{REBUILD}`。既定値はソースの式のまま出す。",
        "",
        "## 環境変数",
        "",
        "既定値が空の変数は `.env.example` に載せる（`tests/nonfunctional/test_env_example.py`）。",
        "",
        "| 名前 | 既定値 | 読む場所 |",
        "|---|---|---|",
    ]
    for name, (defaults, files) in sorted(env_table(root).items()):
        shown = " / ".join(f"`{_cell(d)}`" if d else "なし" for d in sorted(defaults))
        lines.append(f"| `{name}` | {shown} | {', '.join(f'`{f}`' for f in sorted(files))} |")
    for rel in CONSTANT_FILES:
        lines += ["", f"## `{rel}`", "", "| 名前 | 値 |", "|---|---|"]
        lines += [f"| `{name}` | `{_cell(value)}` |" for name, value in constants(root / rel)]
    return "\n".join(lines) + "\n"


def render(root: Path = ROOT) -> dict[str, str]:
    return {PAGE: _page(root)}


def stale(root: Path = ROOT) -> list[str]:
    want = render(root)
    return [p for p, text in want.items() if not (root / p).is_file() or (root / p).read_text(encoding="utf-8") != text]


def write(root: Path = ROOT) -> list[str]:
    changed = stale(root)
    want = render(root)
    for p in changed:
        path = root / p
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(want[p], encoding="utf-8")
    return changed


if __name__ == "__main__":
    for p in write():
        print(p)
