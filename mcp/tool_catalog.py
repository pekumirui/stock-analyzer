from __future__ import annotations

import json
from typing import Any

Tool = dict[str, Any]
SHOWN_VALUES = 4
HELP = {
    "name": "tool_help",
    "description": "指定したツールの詳しい使い方・引数・制約を読む。実行はしない。",
    "inputSchema": {"type": "object", "properties": {"tool": {"type": "string"}}, "required": ["tool"]},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


def _constraints(value: Any) -> Any:
    if isinstance(value, list):
        return [_constraints(item) for item in value]
    if isinstance(value, dict):
        return {k: _constraints(v) for k, v in value.items() if k != "description" or not isinstance(v, str)}
    return value


def _writer(tool: Tool) -> Tool:
    desc = tool["description"].partition("。")[0] + "。"
    if "_delete" in tool["name"] or tool["name"] == "monthly_put_values":
        desc = tool["description"]
    return {**tool, "description": desc, "inputSchema": _constraints(tool["inputSchema"])}


def detail(tool: Tool, problem: str = "") -> list[Tool]:
    data = {"error": problem, "tool": tool} if problem else tool
    return [{"type": "text", "text": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}]


def _argument(name: str, schema: Tool, required: bool) -> str:
    is_list = schema.get("type") == "array"
    values = (schema["items"] if is_list else schema).get("enum", [])
    shown = "|".join(values) if len(values) <= SHOWN_VALUES else ""
    shown = shown or str(schema.get("default", ""))
    return name + ("" if required else "?") + ("[]" if is_list else "") + (f"={shown}" if shown else "")


def _signature(tool: Tool) -> str:
    schema = tool["inputSchema"]
    required = schema.get("required", [])
    args = (_argument(name, value, name in required) for name, value in schema.get("properties", {}).items())
    return f"{tool['name']}({', '.join(args)})"


def compact(reads: list[Tool], writers: list[Tool]) -> list[Tool]:
    args = "引数は次のとおり。? は省略可、[] は配列、= の右は値の選択肢（| 区切り）か既定値。\n" + "\n".join(map(_signature, reads))
    return [HELP, {
        "name": "read",
        "description": "tool に機能名、args にその引数を渡す。引数名は args の説明にあるものだけ。意味や書式が不明なら先に tool_help を呼ぶ。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool": {"type": "string", "enum": [tool["name"] for tool in reads]},
                "args": {"type": "object", "description": args},
            },
            "required": ["tool"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    }, *map(_writer, writers)]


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
