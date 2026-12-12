from __future__ import annotations

import json
import re
from pathlib import Path

from app.api.model import MAX_DOC_BYTES
from app.fin_model import check_model, issues
from app.fin_model.document import MAX_FORMULA_CHARS, MAX_PERIODS, MAX_ROWS, Document, Meta, Row
from app.fin_model.formula import FUNCTIONS, MAX_DEPTH, MAX_NESTING, MAX_ROUND_DIGITS

GUIDE = Path(__file__).resolve().parents[2] / "app" / "fin_model" / "guide.md"


def _text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def _example() -> dict:
    [block] = re.findall(r"```json\n(.*?)\n```", _text(), re.S)
    return json.loads(block)


def test_手引きにエンジンの関数が全部出てくる():
    text = _text()
    assert sorted(name for name in FUNCTIONS if f"`{name}(" not in text) == []


def test_手引きに_issue_の_code_が全部出てくる():
    codes = {value for name, value in vars(issues).items() if name.isupper() and value == name}
    assert "CYCLE" in codes
    assert sorted(code for code in codes if f"`{code}`" not in _text()) == []


def test_手引きに文書のキーが全部出てくる():
    keys = {field.alias for model in (Document, Meta, Row) for field in model.model_fields.values()}
    assert sorted(key for key in keys if f"`{key}`" not in _text()) == []


def test_手引きの上限はエンジンの定数と同じ():
    text = _text()
    phrases = [f"{MAX_PERIODS} 期まで", f"{MAX_ROWS} 行まで", f"数式（{MAX_FORMULA_CHARS} 字まで）", f"{MAX_DOC_BYTES:,} バイト",
               f"入れ子は {MAX_NESTING} 段まで", f"演算の連なりは {MAX_DEPTH} 項まで",
               f"digits は -{MAX_ROUND_DIGITS} から {MAX_ROUND_DIGITS} の整数"]
    assert [phrase for phrase in phrases if phrase not in text] == []


def test_手引きの例は_issue_無しで_check_model_を通る():
    result = check_model(_example())
    assert result.saveable
    assert [issue.to_dict() for issue in result.issues] == []
    values = result.computed
    assert all(abs(value) < 1e-9 for value in values["bs_check"].values())
    assert 100 < values["share_price"] < 1000
