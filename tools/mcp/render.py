from __future__ import annotations

from pathlib import Path

from tools.mcp.catalog import Tool, load_analyst, load_guide, load_tools

ROOT = Path(__file__).resolve().parents[2]
PAGE = "docs/jobs/gen/mcp.md"
REBUILD = "python -m tools.mcp.render"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _code(names) -> str:
    return ", ".join(f"`{n}`" for n in names)


def _arg_table(tool: Tool) -> list[str]:
    if not tool.args:
        return ["引数: なし", ""]
    lines = ["| 引数 | 必須 | 型 | 説明 |", "|---|---|---|---|"]
    for arg in tool.args:
        lines.append(
            f"| `{arg.name}` | {'はい' if arg.required else ''} | {_cell(arg.type)} | {_cell(arg.description)} |"
        )
    return lines + [""]


def _guide(root: Path) -> list[str]:
    rules, groups = load_guide(root)
    if not groups:
        return []
    lines = [
        "## 分類",
        "",
        (
            "initialize と server/discover の `instructions` に出す目次。`mcp/log_mcp.py` の `GUIDE_RULES` と `TOOL_GROUPS` から `instructions()` が作る。"
            "入口の文は、出さないツールの名前を含む文ごと落とす。決算予想の pit MCP は自分のツールだけに絞り、`as_of` を含む行を落として先頭に締切の一文を置く。"
        ),
        "",
    ]
    lines += [f"- {rule}" for rule in rules]
    lines += ["", "| 分類 | 入口 | ツール |", "|---|---|---|"]
    lines += [f"| {_cell(g.heading)} | {_cell(g.guide)} | {_code(g.names)} |" for g in groups]
    return lines + [""]


def _page(tools: list[Tool], root: Path) -> str:
    lines = [
        "# MCP のツール",
        "",
        "画面を持たない。`mcp/*.py` のモジュール直下の `TOOLS`（名前、説明、引数の schema、関数）を AST で読む。`mcp` は import しない。",
        "",
        f"- 作り直しは `{REBUILD}`",
        "- 読み書きする表は出さない。dataflow の観測は API とジョブだけで、MCP は HTTP と生の SQL が混ざる。`db_query` は渡された SELECT 次第で表が変わる",
        "- 引数は schema の `properties` の直下だけ。入れ子のフィールドは引数の説明に残る",
        "- 説明の `{式}` はソースの f-string で、実行時に埋まる部分",
        "- 「分析用」は `mcp/*.py` の `ANALYST_TOOLS`。口座トークンで入る分析用 MCP に出すツール。`mcp/bulk_tools.py` の分は分析用 MCP だけに出し、決算予想の pit MCP は `mcp/log_mcp.py` の分の部分集合",
        "",
        *_guide(root),
        "## 一覧",
        "",
        "| ツール | 登録 | 関数 | 必須の引数 | 分析用 |",
        "|---|---|---|---|---|",
    ]
    analyst = load_analyst(root)
    for tool in tools:
        required = _code(arg.name for arg in tool.args if arg.required)
        shown = "はい" if tool.name in analyst else ""
        lines.append(f"| `{tool.name}` | `{tool.path}` | `{tool.handler}` | {required} | {shown} |")
    lines.append("")
    for tool in tools:
        lines += [
            f"## {tool.name}",
            "",
            f"`{tool.path}` `{tool.handler}`",
            "",
            tool.description,
            "",
        ]
        lines += _arg_table(tool)
    return "\n".join(lines)


def render(root: Path = ROOT) -> dict[str, str]:
    return {PAGE: _page(load_tools(root), root)}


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
