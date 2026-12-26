import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RANKERS = {
    ("app/market/analytics.py", "report_order"),
    ("app/market/analytics.py", "quarters_up_to"),
    ("app/api/earnings.py", "NEWEST_IN_A_DAY"),
}
YEAR_ENDS = {"fiscal_year_end", "period_end"}


def _ranks_reports(node: ast.AST) -> bool:
    names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
    return "ORDER" in names and bool(attrs & YEAR_ENDS)


def _rankers(source: str) -> set[str]:
    found = set()
    for top in ast.parse(source).body:
        name = getattr(top, "name", None) or next(
            (t.id for t in getattr(top, "targets", []) if isinstance(t, ast.Name)), "?")
        for node in ast.walk(top):
            if isinstance(node, ast.Tuple) and _ranks_reports(node):
                found.add(name)
    return found


def test_only_report_order_ranks_reports_by_period():
    found = {
        (path.relative_to(ROOT).as_posix(), name)
        for folder in ("app", "jobs", "mcp", "tools")
        for path in (ROOT / folder).rglob("*.py")
        for name in _rankers(path.read_text(encoding="utf-8"))
    }
    assert found == RANKERS, (
        f"決算を期の新しさで並べる式が増減した: {sorted(found ^ RANKERS)}。"
        "直近の実績を選ぶなら app/market/analytics.py の report_order を使う。"
        "場所ごとに書くと、1 か所の直しがほかに届かない（KAB-910 を直しても KAB-915 が要り、さらに 3 か所に残った）"
    )
