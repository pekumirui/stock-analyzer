from __future__ import annotations

import json
import re
from pathlib import Path

from app.api.model import MAX_DOC_BYTES
from app.fin_model import Facts, check_model, issues
from app.fin_model.document import MAX_FORMULA_CHARS, MAX_PERIODS, MAX_ROWS, Document, Meta, Row
from app.fin_model.formula import FUNCTIONS, MAX_DEPTH, MAX_NESTING, MAX_ROUND_DIGITS
from tests.fin_model.sample_model import tiny_doc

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
    result = check_model(_example(), Facts())
    assert result.saveable
    assert [issue.to_dict() for issue in result.issues] == []
    values = result.computed
    assert all(abs(value) < 1e-9 for value in values["bs_check"].values())
    assert 100 < values["share_price"] < 1000


def _guide_rows(*rows: dict) -> dict:
    result = check_model(tiny_doc(list(rows)), Facts())
    assert result.saveable, [issue.message for issue in result.issues]
    return result.computed


def test_手引きの割引の書き方は書いた年数どおりに割り引く():
    text = _text()
    stub_npv = "npv(wacc, fcf) * (1 + wacc) ^ (1 - stub)"
    stub_tv = "(1 + wacc) ^ (nforecast() - 1 + stub)"
    each = "fcf / (1 + wacc) ^ years"
    assert [part for part in (stub_npv, stub_tv, each, "total(pv_fcf)", "(1 + wacc) ^ last(years)") if part not in text] == []
    years = {"F1": 0.4, "F2": 1.4, "F3": 2.4}
    fcf = {"F1": 100, "F2": 110, "F3": 120}
    got = _guide_rows({"id": "fcf", "values": fcf}, {"id": "wacc", "isScalar": True, "scalarValue": 0.1},
                      {"id": "stub", "isScalar": True, "scalarValue": 0.4}, {"id": "years", "values": years},
                      {"id": "by_stub", "isScalar": True, "formula": stub_npv},
                      {"id": "pv_fcf", "formula": each}, {"id": "by_years", "isScalar": True, "formula": "total(pv_fcf)"},
                      {"id": "tv_stub", "isScalar": True, "formula": f"last(fcf) / {stub_tv}"},
                      {"id": "tv_years", "isScalar": True, "formula": "last(fcf) / (1 + wacc) ^ last(years)"})
    direct = sum(fcf[p] / 1.1 ** years[p] for p in fcf)
    assert abs(got["by_stub"] - direct) < 1e-9 and abs(got["by_years"] - direct) < 1e-9
    assert abs(got["tv_stub"] - 120 / 1.1 ** 2.4) < 1e-9 and abs(got["tv_years"] - 120 / 1.1 ** 2.4) < 1e-9


def test_手引きのとおり_values_の_null_は数式を止めず_値を書けば止まる():
    got = _guide_rows({"id": "a", "values": {"A1": 10, "A2": 11, "F1": 12, "F2": 13, "F3": 14}},
                      {"id": "by_null", "formula": "a / prev(a) - 1", "applyFormulaToActuals": True, "values": {"A2": None}},
                      {"id": "by_value", "formula": "a / prev(a) - 1", "applyFormulaToActuals": True, "values": {"A2": 0.5}},
                      {"id": "no_actuals", "formula": "a / prev(a) - 1", "values": {"A1": 0.2}})
    assert got["by_null"]["A2"] is not None
    assert got["by_value"]["A2"] == 0.5
    assert (got["no_actuals"]["A1"], got["no_actuals"]["A2"]) == (0.2, None)


def test_meta_は関数で読み裸の名前では読めない():
    result = check_model(tiny_doc([{"id": "x", "isScalar": True, "formula": "currentPrice * 2"}]), Facts())
    assert [(issue.code, issue.row_id) for issue in result.issues] == [("UNKNOWN_ROW", "x")]
    result = _guide_rows({"id": "x", "isScalar": True, "formula": 'meta("currentPrice") * 2'})
    assert result["x"] == tiny_doc([])["meta"]["currentPrice"] * 2
