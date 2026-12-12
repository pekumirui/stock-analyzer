from __future__ import annotations

import json
import re
from pathlib import Path

from app.fin_model import check_model, issues
from app.fin_model.document import Document, Meta, Row
from app.fin_model.formula import FUNCTIONS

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


def test_手引きの例は_issue_無しで_check_model_を通る():
    result = check_model(_example())
    assert result.saveable
    assert [issue.to_dict() for issue in result.issues] == []
    values = result.computed
    assert all(abs(value) < 1e-9 for value in values["bs_check"].values())
    assert 100 < values["share_price"] < 1000
