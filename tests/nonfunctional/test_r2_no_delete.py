from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DELETING = {"unlink", "remove", "rmtree", "rmdir", "rename", "move"}
TEMP_FILE_CLEANUP = {
    ("jobs/_r2common.py", "_aia_chains_to_default_trust"),
    ("jobs/xbrl/tdnet_xbrl_r2.py", "save_zip_bytes"),
}


def _deleting_calls(path: Path) -> list[tuple[str, int, str]]:
    found = []

    def visit(node: ast.AST, func: str) -> None:
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else func
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr in DELETING:
                found.append((func, child.lineno, child.func.attr))
            visit(child, name)

    visit(ast.parse(path.read_text(encoding="utf-8")), "")
    return found


def test_r2_fetch_jobs_never_delete_saved_files() -> None:
    files = [ROOT / "jobs" / "_r2common.py", *sorted((ROOT / "jobs").glob("**/*_r2.py"))]
    bad = [
        f"{rel}:{line} {attr} in {func or '<module>'}"
        for path in files
        for rel in [path.relative_to(ROOT).as_posix()]
        for func, line, attr in _deleting_calls(path)
        if (rel, func) not in TEMP_FILE_CLEANUP
    ]
    assert not bad, (
        "r2 の取得ジョブは保存済みのファイルを消さない。上書き公開される資料は日付付きの名前で別に残す。"
        f"一時ファイルの後始末なら TEMP_FILE_CLEANUP に (ファイル, 関数) を足す: {bad}"
    )
