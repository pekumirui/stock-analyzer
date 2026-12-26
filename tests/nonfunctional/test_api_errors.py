from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAISERS = {"ApiError", "MonthlyIngestError"}

ERROR_CODES = {
    "AS_OF_REQUIRED": 400,
    "CHANGE_REQUIRED": 400,
    "INVALID_PARAM": 400,
    "INVALID_VALUE": 400,
    "NEED_FY_END": 400,
    "PRIOR_PERIOD_ELEMENT": 400,
    "UNIT_REQUIRED": 400,
    "CROSS_SITE": 403,
    "FORBIDDEN": 403,
    "LOGIN_REQUIRED": 403,
    "ELEMENT_NOT_FOUND": 404,
    "NOT_FOUND": 404,
    "NOT_IN_MASTER": 404,
    "NO_VALUES": 404,
    "TABLE_NOT_FOUND": 404,
    "ELEMENT_HAS_VALUES": 409,
    "ELEMENT_SIMILAR_EXISTS": 409,
    "FOLD_CONFLICT": 409,
    "ROW_MERGE_CONFLICT": 409,
    "STATE_MISMATCH": 409,
    "STRUCTURE_CHANGED": 409,
    "TITLE_MISMATCH": 409,
    "UNIT_CONFLICT": 409,
    "VERSION_MISMATCH": 409,
    "YOY_NUMBER_CONFLICT": 409,
    "TOO_LARGE": 413,
    "MODEL_INVALID": 422,
    "REPORT_INVALID": 422,
    "LIMIT_REASON_INVALID": 422,
}


def _raised() -> dict[str, set[int]]:
    found: dict[str, set[int]] = defaultdict(set)
    for path in sorted((ROOT / "app").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or len(node.args) < 2:
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            status, code = node.args[0], node.args[1]
            if name in RAISERS and isinstance(status, ast.Constant) and isinstance(code, ast.Constant):
                found[code.value].add(status.value)
    return found


def test_each_error_code_has_one_status() -> None:
    mixed = {code: sorted(s) for code, s in _raised().items() if len(s) > 1}
    assert not mixed, f"API のエラーコードは 1 つのステータスにだけ使う。別のコード名を付ける: {mixed}"


def test_error_codes_match_the_published_list() -> None:
    raised = {code: min(s) for code, s in _raised().items()}
    assert raised == ERROR_CODES, (
        "API が返すエラーコードが変わった。MCP のツール説明（mcp/log_mcp.py）など呼ぶ側を直してから、"
        f"この ERROR_CODES を合わせる。増えた: {sorted(raised.keys() - ERROR_CODES.keys())} "
        f"消えた: {sorted(ERROR_CODES.keys() - raised.keys())}"
    )
