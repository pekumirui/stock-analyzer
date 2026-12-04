from __future__ import annotations

REF = "#/components/schemas/"


def _name(schema: dict) -> str | None:
    ref = schema.get("$ref", "")
    return ref[len(REF):] if ref.startswith(REF) else None


def _link(name: str) -> str:
    return f"[{name}](#{name.lower()})"


def _choices(schema: dict) -> list[dict]:
    return schema.get("anyOf") or schema.get("oneOf") or [schema]


def _options(schema: dict) -> list[dict]:
    return [s for s in _choices(schema) if s.get("type") != "null"]


def nullable(schema: dict) -> bool:
    return any(s.get("type") == "null" for s in _choices(schema))


def type_text(schema: dict) -> str:
    options = _options(schema)
    if not options:
        return "null"
    kinds = {s.get("type") for s in options}
    if {"integer", "number"} <= kinds:
        options = [s for s in options if s.get("type") != "integer"]
    return " / ".join(_one(s) for s in options)


def _inner(schema: dict) -> str:
    return type_text(schema) + (" / null" if nullable(schema) and _options(schema) else "")


def _one(s: dict) -> str:
    name = _name(s)
    if name:
        return _link(name)
    if "const" in s:
        return f"`{_value(s['const'])}`"
    if "enum" in s:
        return " / ".join(f"`{_value(v)}`" for v in s["enum"])
    if s.get("type") == "array":
        if s.get("maxItems") == 0:
            return "空の配列"
        if "prefixItems" in s:
            return "[" + ", ".join(_inner(x) for x in s["prefixItems"]) + "]"
        return f"{_inner(s.get('items', {}))} の配列"
    if s.get("type") == "object":
        extra = s.get("additionalProperties")
        if isinstance(extra, dict) and extra:
            return f"{_inner(extra)} の辞書"
        return "オブジェクト"
    return s.get("type", "任意")


def _value(v) -> str:
    return {True: "true", False: "false", None: "null"}.get(v, v) if isinstance(v, (bool, type(None))) else str(v)


def _refs(schema, out: list[str]) -> None:
    if isinstance(schema, dict):
        name = _name(schema)
        if name and name not in out:
            out.append(name)
        for v in schema.values():
            _refs(v, out)
    elif isinstance(schema, list):
        for v in schema:
            _refs(v, out)


def _table(model: dict) -> list[str]:
    required = set(model.get("required", []))
    lines = ["| キー | 型 | null | 省略 |", "|---|---|---|---|"]
    for key, prop in model.get("properties", {}).items():
        lines.append(
            f"| `{key}` | {type_text(prop)} | {'○' if nullable(prop) else ''} | {'' if key in required else '○'} |"
        )
    return lines + [""]


def _main(schema: dict) -> str | None:
    for s in _options(schema):
        name = _name(s) or _name(s.get("items", {})) or _name(s.get("additionalProperties") or {})
        if name:
            return name
    return None


def json_schema(op: dict) -> dict | None:
    content = op.get("responses", {}).get("200", {}).get("content", {})
    schema = content.get("application/json", {}).get("schema")
    return schema or None


def page(openapi: dict, rebuild: str) -> str:
    models = openapi.get("components", {}).get("schemas", {})
    lines = [
        "# API の応答",
        "",
        (
            "各 API が 200 で返す JSON の形。FastAPI の OpenAPI（ルートの `response_model`）から "
            f"`{rebuild}` が作る。応答の型が無い JSON のルートは `tests/nonfunctional/test_api_responses.py` が落とす。"
        ),
        "",
        "- null: 値が null になりうる。省略: キーそのものが無いことがある",
        "- API ごとに応答の一番外の型の表を載せる。型の欄の名前は下の「型」の表へのリンク",
        "- 決算速報の一覧・大量保有の保有者・財務 3 表・株価・TOPIX は、作った本文をそのまま返す。型は形を書くだけで、FastAPI は確かめない",
        "",
        "## API",
        "",
    ]
    nested: list[str] = []
    for path in sorted(openapi["paths"]):
        for method, op in sorted(openapi["paths"][path].items()):
            schema = json_schema(op)
            if schema is None:
                continue
            lines += [f"### {method.upper()} {path}", "", f"応答: {type_text(schema)}", ""]
            main = _main(schema)
            if main:
                lines += _table(models[main])
            _refs(schema, nested)
    done: list[str] = []
    while len(done) < len(nested):
        name = nested[len(done)]
        _refs(models[name], nested)
        done.append(name)
    lines += ["## 型", ""]
    for name in sorted(nested):
        lines += [f"### {name}", ""]
        lines += _table(models[name])
    return "\n".join(lines)
