from __future__ import annotations

import ast
from pathlib import Path

from tools.overview.modules import dependencies

ROOT = Path(__file__).resolve().parents[2]
FORECAST_DB = Path("analyzer/agent_forecast/forecast_db.py")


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
        if path != ROOT / FORECAST_DB
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "sqlite3.connect(" in line and "mode=ro" not in line
    ]
    assert not bad, f"analyzer/ は stock.db を読むだけ。sqlite3.connect('file:...?mode=ro', uri=True) で開く: {bad}"


def test_forecast_db_connects_only_to_the_path_it_is_given() -> None:
    tree = ast.parse((ROOT / FORECAST_DB).read_text(encoding="utf-8"))
    open_db = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "open_db")

    def connects(node: ast.AST) -> list[str]:
        return [ast.unparse(c) for c in ast.walk(node) if isinstance(c, ast.Call) and ast.unparse(c.func) == "sqlite3.connect"]

    assert connects(tree) == connects(open_db) and len(connects(tree)) == 1, f"{FORECAST_DB} が SQLite を開くのは open_db の 1 か所だけ"
    assert connects(open_db)[0].startswith("sqlite3.connect(path,"), (
        f"{FORECAST_DB} は書き込みで開いてよい唯一のファイル。開くのは引数の forecasts.db だけで、stock.db は開かない"
    )
