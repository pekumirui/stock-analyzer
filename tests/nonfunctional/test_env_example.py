from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("app", "jobs", "mcp")
VENDORED = ("app/xbrlp", "app/edinet_wrapper")
IMPLICIT = {"ANTHROPIC_API_KEY"}


def _without_default(tree: ast.AST) -> set[str]:
    fallback = {id(v) for n in ast.walk(tree) if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) for v in n.values[:-1]}
    names = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call) or id(n) in fallback or not n.args:
            continue
        f = n.func
        reads = (isinstance(f, ast.Attribute) and f.attr == "getenv") or (
            isinstance(f, ast.Attribute) and f.attr == "get" and ast.unparse(f.value) == "os.environ"
        )
        key = n.args[0]
        if not reads or not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            continue
        default = n.args[1] if len(n.args) > 1 else None
        if default is None or (isinstance(default, ast.Constant) and default.value in ("", None)):
            names.add(key.value)
    return names


def test_settings_without_a_default_are_in_env_example() -> None:
    needed = set(IMPLICIT)
    for top in SCANNED:
        for path in (ROOT / top).rglob("*.py"):
            if not path.relative_to(ROOT).as_posix().startswith(VENDORED):
                needed |= _without_default(ast.parse(path.read_text(encoding="utf-8")))
    listed = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M))
    missing = sorted(needed - listed)
    assert not missing, f"既定値の無い環境変数は .env.example に載せる（コメントでよい）: {missing}"
