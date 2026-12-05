from __future__ import annotations

from tools.screen.render import REBUILD, RESPONSES, render
from tools.screen.responses import json_schema

NOT_JSON = {
    "/": "/monthly へのリダイレクト",
    "/app": "SPA の HTML",
    "/app/": "SPA の HTML",
    "/robots.txt": "テキスト",
    "/sitemap.xml": "XML",
    "/favicon.ico": "SVG のファイル",
    "/monthly": "公開ページの HTML",
    "/monthly/{code}": "公開ページの HTML",
    "/static/monthly_row_order.json": "ファイルをそのまま返す（FileResponse）",
    "/_auth/cf-access": "本文の無い 204 / 401",
}


def _routes() -> list[tuple[str, str, dict | None]]:
    from app.main import app
    from tools.dataflow.plugin import _iter_api_routes

    paths = app.openapi()["paths"]
    out = []
    for path, route in _iter_api_routes(app.routes):
        for method in sorted(route.methods - {"HEAD"}):
            op = paths.get(path, {}).get(method.lower())
            out.append((path, method, op))
    return out


def _untyped(op: dict | None) -> bool:
    if op is None:
        return True
    content = op.get("responses", {}).get("200", {}).get("content", {})
    return "application/json" in content and json_schema(op) is None


def test_every_json_route_declares_its_response() -> None:
    untyped = {path for path, _, op in _routes() if _untyped(op)}
    missing = sorted(untyped - set(NOT_JSON))
    stale = sorted(set(NOT_JSON) - untyped)
    assert not missing, (
        f"応答の型が無い JSON のルート: {missing}。response_model に pydantic のモデル（app/api/shape.py の Shape）を付ける。"
        "JSON を返さないルートなら NOT_JSON に理由を書く"
    )
    assert not stale, f"NOT_JSON にあるが、もう無いか型の付いたルート: {stale}"


def test_every_typed_route_is_on_the_response_page() -> None:
    page = render()[RESPONSES]
    for path, method, op in _routes():
        if op is not None and json_schema(op) is not None:
            assert f"### {method} {path}\n" in page, f"{method} {path} が {RESPONSES} に無い。`{REBUILD}` で作り直す"


def test_typed_routes_do_not_add_keys_the_handler_left_out() -> None:
    from app.main import app
    from tools.dataflow.plugin import _iter_api_routes

    bad = sorted(
        path for path, route in _iter_api_routes(app.routes)
        if route.response_model is not None and not route.response_model_exclude_unset
    )
    assert not bad, (
        f"response_model_exclude_unset=True が無い: {bad}。無いと、ハンドラーが返さなかった省略可のキーを null で書き足し、応答の形が変わる"
    )
