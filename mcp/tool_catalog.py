"""MCP の一覧には要点だけを載せ、詳細は接続ごとの公開定義から返す。"""
from __future__ import annotations

import json
from typing import Any

Tool = dict[str, Any]
HELP = {
    "name": "tool_help",
    "description": "指定したツールの詳しい使い方・引数・制約を読む。実行はしない。",
    "inputSchema": {"type": "object", "properties": {"tool": {"type": "string"}}, "required": ["tool"]},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


def _brief_schema(schema: Tool) -> Tool:
    result = dict(schema)
    # properties のキー自体が description の場合も残す。
    if "properties" in schema:
        result["properties"] = {key: _brief_schema(value) for key, value in schema["properties"].items()}
    if isinstance(schema.get("items"), dict):
        result["items"] = _brief_schema(schema["items"])
    if len(schema.get("description", "")) > 32:
        del result["description"]
    return result


def brief(tools: list[Tool]) -> list[Tool]:
    result = []
    for tool in tools:
        desc = tool["description"]
        if tool["annotations"]["readOnlyHint"]:
            first, period, _ = desc.partition("。")
            desc = first + period
        # 書き込みの注意事項は一覧にも全文を載せる。
        result.append({**tool, "description": desc, "inputSchema": _brief_schema(tool["inputSchema"])})
    return [*result, HELP]


def help_content(tools: list[Tool], args: Tool) -> tuple[list[Tool], bool]:
    target = next((t for t in tools if t["name"] == args.get("tool")), None)
    if target is None:
        return [{"type": "text", "text": "unknown tool"}], True
    text = json.dumps(target, ensure_ascii=False, separators=(",", ":"))
    return [{"type": "text", "text": text}], False


def compact(tools: list[Tool]) -> list[Tool]:
    names = [tool["name"] for tool in tools]
    return [HELP, {
        "name": "read",
        "description": "tool に機能名、args にその引数を渡す。引数が不明なら tool_help。",
        "inputSchema": {
            "type": "object",
            "properties": {"tool": {"type": "string", "enum": names}, "args": {"type": "object"}},
            "required": ["tool"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    }]


def _table(records: Any) -> Any:
    if not isinstance(records, list) or len(records) < 3 or not isinstance(records[0], dict):
        return records
    keys = records[0].keys()
    if not all(isinstance(row, dict) and row.keys() == keys for row in records):
        return records
    return {"columns": list(keys), "rows": [[row[k] for k in keys] for row in records]}


def tables(name: str, blocks: list[Tool]) -> list[Tool]:
    if name not in {"corpus_search", "literature_search", "db_schema"} or len(blocks) != 1:
        return blocks
    text = blocks[0].get("text", "")
    try:
        data = json.loads(text)
    except ValueError:
        return blocks
    if not isinstance(data, dict):
        return blocks
    if name == "db_schema":
        for table in data.get("tables", []):
            table["columns"] = _table(table["columns"])
    elif "hits" in data:
        data["hits"] = _table(data["hits"])
    packed = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return [{**blocks[0], "text": packed}] if len(packed) < len(text) else blocks
