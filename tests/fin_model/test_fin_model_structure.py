from __future__ import annotations

import copy
import random
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.fin_model import ModelCheck, Facts, check_model
from tests.fin_model.sample_model import sample_doc, tiny_doc

ROOT = Path(__file__).resolve().parents[2]


def _edited(edit: Callable[[dict[str, Any]], Any]) -> ModelCheck:
    doc = sample_doc()
    edit(doc)
    return check_model(doc, Facts())


def _row(doc: dict[str, Any], row_id: str) -> dict[str, Any]:
    return next(row for row in doc["rows"] if row["id"] == row_id)


def _found(result: ModelCheck) -> set[tuple[str, str | None, str | None, str | None]]:
    assert result.model is None and result.computed is None and not result.saveable
    assert all(issue.level == "error" for issue in result.issues)
    return {(i.code, i.row_id, i.period_id, i.scenario_id) for i in result.issues}


def test_package_does_not_load_web_or_database_modules():
    code = ("import sys; import app.fin_model; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('fastapi', 'sqlalchemy', 'starlette') or m == 'app.db'))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, capture_output=True, text=True)
    assert out.stdout.strip() == "[]"


def test_sample_document_is_saveable_and_comes_back_unchanged():
    result = check_model(sample_doc(), Facts())
    assert result.issues == ()
    assert result.saveable
    assert result.model.doc == sample_doc()
    assert set(result.computed) == {row["id"] for row in sample_doc()["rows"]}


@pytest.mark.parametrize("raw", [None, [], "x", 3])
def test_non_object_document_is_a_schema_error(raw: object):
    assert _found(check_model(raw, Facts())) == {("SCHEMA", None, None, None)}


@pytest.mark.parametrize("edit", [
    lambda d: d.update(extra=1),
    lambda d: d.update(schemaVersion="2.0"),
    lambda d: d["meta"].update(note="x"),
    lambda d: d["meta"].update(currency="EUR"),
    lambda d: d["meta"].update(fiscalYearEndMonth=13),
    lambda d: d["meta"].update(asOfDate="2026-13-40"),
    lambda d: d["meta"].update(currentPrice="200"),
    lambda d: d["meta"].update(currentPrice=float("nan")),
    lambda d: d["meta"].pop("sources"),
    lambda d: d["periods"][0].update(type="quarter"),
    lambda d: d["periods"][0].update(id='FY"25'),
    lambda d: d["sections"][0].update(tab="quarterly"),
    lambda d: d.pop("scenarios"),
    lambda d: d.pop("kpiCards"),
    lambda d: d.pop("charts"),
    lambda d: d["charts"][0].update(type="pie"),
    lambda d: d["kpiCards"][0].update(compareTo="lastYear"),
    lambda d: d["sensitivity"]["rowParam"].update(values=[]),
    lambda d: d.update(periods=[{"id": f"P{i}", "label": "p", "type": "forecast"} for i in range(41)]),
    lambda d: d.update(rows=[{"id": f"r{i}", "label": "r", "sectionId": "pl", "kind": "input", "unit": "jpy_m"}
                             for i in range(1001)]),
])
def test_shape_outside_the_contract_is_a_schema_error(edit: Callable[[dict[str, Any]], Any]):
    assert {code for code, _, _, _ in _found(_edited(edit))} == {"SCHEMA"}


def test_source_may_leave_out_its_date_and_comes_back_without_one():
    def edit(doc: dict[str, Any]) -> None:
        doc["meta"]["sources"].append({"title": "日付の分からない出どころ", "url": "https://example.com/"})

    result = _edited(edit)
    assert result.saveable
    assert result.model.doc["meta"]["sources"][1] == {"title": "日付の分からない出どころ", "url": "https://example.com/"}
    assert not _edited(lambda d: d["meta"]["sources"][0].update(date=20260510)).saveable


@pytest.mark.parametrize(("code", "ok"), [("6920", True), ("215A", True), ("69200", True), ("215A0", True),
                                          ("692", False), ("692000", False), ("abcd", False), ("A920", False)])
def test_meta_code_is_four_or_five_characters(code: str, ok: bool):
    assert _edited(lambda d: d["meta"].update(code=code)).saveable is ok


@pytest.mark.parametrize("edit", [
    lambda r: r.update(unit="text"),
    lambda r: r.update(id="Revenue"),
    lambda r: r.update(id="1st"),
    lambda r: r.update(kind="note"),
    lambda r: r.update(colour="red"),
    lambda r: r.update(values={"FY26": "1000"}),
    lambda r: r.update(values={"FY26": True}),
    lambda r: r.update(formula="1+" * 1000 + "1"),
    lambda r: r.update(tolerance=-1),
    lambda r: r.update(allowNull="yes"),
    lambda r: r.update(slider={"min": 0, "max": 1, "step": 0}),
    lambda r: r.update(slider={"min": 0, "max": 1}),
    lambda r: r.pop("label"),
])
def test_row_shape_outside_the_contract_is_a_schema_error_on_that_row(edit: Callable[[dict[str, Any]], Any]):
    found = _found(_edited(lambda d: edit(_row(d, "bs_balance_check"))))
    assert {code for code, _, _, _ in found} == {"SCHEMA"}


def test_schema_error_names_the_row_and_the_path():
    result = _edited(lambda d: _row(d, "tax").update(unit="text"))
    assert [(i.code, i.row_id) for i in result.issues] == [("SCHEMA", "tax")]
    assert result.issues[0].message == '行 tax の unit: jpy_m / jpy / pct / days / count / ratio のどれかで書く（書いた値 "text"）'


def _shape_messages(edit: Callable[[dict[str, Any]], Any]) -> list[str]:
    result = _edited(edit)
    assert {i.code for i in result.issues} == {"SCHEMA"}
    return [i.message for i in result.issues]


@pytest.mark.parametrize(("edit", "message"), [
    (lambda d: _row(d, "revenue").update(notes="x"), "行 revenue の notes: 決まっていないキーは書けない。近いキー: note"),
    (lambda d: _row(d, "revenue").update(sector_id="pl"), "行 revenue の sector_id: 決まっていないキーは書けない。近いキー: sectionId"),
    (lambda d: d["meta"].update(sharesOutstanding=1),
     ("meta の sharesOutstanding: 決まっていないキーは書けない。書けるキー: code, companyName, market, fiscalYearEndMonth, "
      "asOfDate, currentPrice, sharesIssued, treasuryShares, currency, amountUnit, sources")),
    (lambda d: d["scenarios"][0].update(override={}), "シナリオ base の override: 決まっていないキーは書けない。近いキー: overrides"),
    (lambda d: d.update(kpicards=[]), "文書の kpicards: 決まっていないキーは書けない。近いキー: kpiCards"),
    (lambda d: _row(d, "tax").update(unit="jpy_mn"),
     '行 tax の unit: jpy_m / jpy / pct / days / count / ratio のどれかで書く（書いた値 "jpy_mn"）。近いもの: jpy_m, jpy'),
    (lambda d: _row(d, "tax").pop("label"), "行 tax の label: 要るキーが無い"),
    (lambda d: _row(d, "revenue")["values"].update(FY25="900"), '行 revenue の values.FY25: 数値で書く（書いた値 "900"）'),
    (lambda d: _row(d, "wacc").update(isScalar="yes"), '行 wacc の isScalar: true か false で書く（書いた値 "yes"）'),
    (lambda d: _row(d, "rev_growth")["slider"].update(step=0), "行 rev_growth の slider.step: 0 より大きくする（書いた値 0）"),
    (lambda d: d["periods"][0].update(type="act"), '期 FY25 の type: actual / forecast のどれかで書く（書いた値 "act"）。近いもの: actual'),
    (lambda d: d["meta"].update(asOfDate="2026-02-31"), 'meta の asOfDate: 暦に無い日付（書いた値 "2026-02-31"）'),
    (lambda d: d["meta"].update(fiscalYearEndMonth=1.5), "meta の fiscalYearEndMonth: 整数で書く（書いた値 1.5）"),
    (lambda d: d["sensitivity"]["rowParam"].update(values=[]), "sensitivity.rowParam の values: 1 個以上にする（いま 0 個）"),
    (lambda d: d["kpiCards"].__setitem__(0, 3), "文書の kpiCards[0]: オブジェクト {...} で書く（書いた値 3）"),
])
def test_schema_errors_are_japanese_name_the_place_by_id_and_offer_near_names(edit, message):
    assert _shape_messages(edit) == [message]


@pytest.mark.parametrize(("row_id", "change", "part"), [
    ("wacc", {"values": {"FY27E": 0.1}}, "scalar 行は values を持てない"),
    ("revenue", {"scalarValue": 1}, "期間行は scalarValue を持てない"),
    ("rev_growth", {"formula": "0.1"}, "input 行は formula を持てない"),
    ("revenue", {"formula": None}, "formula 行には formula が要る"),
    ("net_income", {"formula": None}, "total 行には formula が要る"),
    ("revenue", {"tolerance": 1}, "tolerance は check 行にだけ書ける"),
    ("rev_growth", {"allowNull": True}, "allowNull は数式を持つ行にだけ書ける"),
    ("wacc", {"allowNull": False}, "allowNull は数式を持つ行にだけ書ける"),
    ("tax", {"sectionId": "nowhere"}, "sectionId nowhere の section は無い"),
    ("revenue_yoy", {"parentId": "ghost"}, "parentId ghost は無い行"),
    ("revenue_yoy", {"parentId": "revenue_yoy"}, "parentId に自分自身は書けない"),
    ("revenue_yoy", {"parentId": "rev_growth"}, "parentId rev_growth は別の section"),
    ("rev_growth", {"slider": {"min": 1, "max": 1, "step": 0.1}}, "slider の min は max より小さくする"),
])
def test_row_rules_between_fields(row_id: str, change: dict[str, Any], part: str):
    result = _edited(lambda d: _row(d, row_id).update(change))
    assert _found(result) == {("SCHEMA", row_id, None, None)}
    assert part in result.issues[0].message


def test_parent_may_come_after_its_children_in_the_same_section():
    def edit(doc: dict[str, Any]) -> None:
        for row_id in ("cash", "nwc", "ppe"):
            _row(doc, row_id)["parentId"] = "total_assets"
        _row(doc, "op_income")["parentId"] = "net_income"

    result = _edited(edit)
    assert result.saveable, [i.message for i in result.issues]
    assert result.model.doc["rows"].index(_row(result.model.doc, "cash")) < result.model.doc["rows"].index(
        _row(result.model.doc, "total_assets"))


def test_parent_chain_that_returns_to_the_row_is_a_schema_error_on_every_row_in_the_loop():
    def edit(doc: dict[str, Any]) -> None:
        _row(doc, "op_income")["parentId"] = "tax"
        _row(doc, "tax")["parentId"] = "net_income"
        _row(doc, "net_income")["parentId"] = "op_income"
        _row(doc, "revenue")["parentId"] = "op_income"

    result = _edited(edit)
    assert _found(result) == {("SCHEMA", "op_income", None, None), ("SCHEMA", "tax", None, None),
                              ("SCHEMA", "net_income", None, None)}
    messages = {i.row_id: i.message for i in result.issues}
    assert "op_income → tax → net_income → op_income" in messages["op_income"]
    assert "tax → net_income → op_income → tax" in messages["tax"]


def test_row_id_must_be_unique_and_not_a_function_name():
    result = check_model(tiny_doc([{"id": "sum", "values": {"F1": 1}}, {"id": "x"}, {"id": "x"}]), Facts())
    assert _found(result) == {("SCHEMA", "sum", None, None), ("SCHEMA", "x", None, None)}


def test_values_keyed_by_an_unknown_period_are_named():
    result = _edited(lambda d: _row(d, "revenue")["values"].update(FY24=800))
    assert _found(result) == {("UNKNOWN_PERIOD", "revenue", "FY24", None)}


@pytest.mark.parametrize(("periods", "part"), [
    ([("A1", "actual"), ("F1", "forecast"), ("A2", "actual")], "actual の期 A2 が forecast の期より後ろ"),
    ([("A1", "actual"), ("A2", "actual")], "forecast の期が 1 つも無い"),
    ([("A1", "actual"), ("F1", "forecast"), ("F1", "forecast")], "期 id F1 が重複"),
])
def test_periods_run_actual_then_forecast_with_unique_ids(periods: list[tuple[str, str]], part: str):
    result = check_model(tiny_doc([{"id": "x"}], periods), Facts())
    assert {code for code, _, _, _ in _found(result)} == {"SCHEMA"}
    assert part in result.issues[0].message


def test_references_from_cards_charts_and_sensitivity_must_exist():
    def edit(doc: dict[str, Any]) -> None:
        doc["kpiCards"][0]["rowId"] = "ghost_card"
        doc["kpiCards"][1]["periodId"] = "FY99"
        doc["charts"][0]["periodIds"].append("FY98")
        doc["charts"][0]["series"][0]["rowId"] = "ghost_series"
        doc["sensitivity"]["targetRowId"] = "ghost_target"
        doc["sensitivity"]["rowParam"]["rowId"] = "ghost_param"

    assert _found(_edited(edit)) == {
        ("UNKNOWN_ROW", "ghost_card", None, None), ("UNKNOWN_PERIOD", None, "FY99", None),
        ("UNKNOWN_PERIOD", None, "FY98", None), ("UNKNOWN_ROW", "ghost_series", None, None),
        ("UNKNOWN_ROW", "ghost_target", None, None), ("UNKNOWN_ROW", "ghost_param", None, None)}


@pytest.mark.parametrize(("card", "part"), [
    ({"label": "営業利益", "rowId": "op_income"}, "kpiCards[1]（営業利益）: 期間行 op_income を指すカードには periodId が要る"),
    ({"label": "理論株価", "rowId": "share_price", "periodId": "FY27E"},
     "kpiCards[1]（理論株価）: scalar 行 share_price を指すカードに periodId は書けない"),
    ({"label": "理論株価", "rowId": "share_price", "periodId": "FY99"},
     "kpiCards[1]（理論株価）: scalar 行 share_price を指すカードに periodId は書けない"),
])
def test_kpi_card_names_its_period_exactly_when_the_row_has_periods(card: dict[str, Any], part: str):
    result = _edited(lambda d: d["kpiCards"].__setitem__(1, card))
    assert _found(result) == {("SCHEMA", card["rowId"], None, None)}
    assert result.issues[0].message == part


@pytest.mark.parametrize("row_id", ["revenue", "rev_growth"])
def test_sensitivity_parameter_must_be_a_scalar_row(row_id: str):
    result = _edited(lambda d: d["sensitivity"]["colParam"].update(rowId=row_id))
    assert _found(result) == {("SCHEMA", row_id, None, None)}
    assert "scalar 行でない" in result.issues[0].message


def test_sensitivity_target_must_be_a_scalar_row():
    result = _edited(lambda d: d["sensitivity"].update(targetRowId="revenue"))
    assert _found(result) == {("SCHEMA", "revenue", None, None)}
    assert "scalar 行でない" in result.issues[0].message


def test_scenario_overrides_must_match_the_row_shape_and_carry_the_scenario_id():
    def edit(doc: dict[str, Any]) -> None:
        doc["scenarios"][1]["overrides"] = {"ghost": 1, "wacc": {"FY27E": 0.1}, "rev_growth": 0.2,
                                            "op_margin": {"FY99": 0.1, "FY27E": "high", "FY28E": None}}
        doc["scenarios"][2]["id"] = "base"

    assert _found(_edited(edit)) == {
        ("UNKNOWN_ROW", "ghost", None, "bull"), ("SCHEMA", "wacc", None, "bull"), ("SCHEMA", "rev_growth", None, "bull"),
        ("UNKNOWN_PERIOD", "op_margin", "FY99", "bull"), ("SCHEMA", "op_margin", "FY27E", "bull"),
        ("SCHEMA", "op_margin", "FY28E", "bull"), ("SCHEMA", None, None, "base")}


def test_structure_and_formula_problems_are_collected_together():
    def edit(doc: dict[str, Any]) -> None:
        _row(doc, "da")["sectionId"] = "nowhere"
        _row(doc, "tax")["formula"] = "if(op_income > 0, op_income * tax_rate"
        _row(doc, "capex")["formula"] = "revenue * capex_rate"
        doc["kpiCards"][0]["rowId"] = "ghost"

    assert _found(_edited(edit)) == {
        ("SCHEMA", "da", None, None), ("SYNTAX", "tax", None, None), ("UNKNOWN_ROW", "capex", None, None),
        ("UNKNOWN_ROW", "ghost", None, None)}


JUNK: list[Any] = [None, True, 0, -1, 1.5, "", "x", "FY26", "revenue", [], {}, [1], {"a": 1}, float("nan"), "prev(revenue)",
                   "1/0", "sum(", "wacc", {"FY27E": 1}, {"FY99": "x"}, 10 ** 400]
KEYS = ["id", "rowId", "formula", "values", "isScalar", "kind", "extra", "scalarValue", "overrides"]


def _paths(node: Any, prefix: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    children = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    return [prefix] + [path for key, child in children for path in _paths(child, (*prefix, key))]


def _damage(rng: random.Random, doc: dict[str, Any]) -> None:
    for _ in range(rng.randint(1, 4)):
        path = rng.choice(_paths(doc)[1:])
        parent: Any = doc
        for key in path[:-1]:
            parent = parent[key]
        action = rng.random()
        if action < 0.25:
            del parent[path[-1]]
        elif action < 0.4 and isinstance(parent, list):
            parent.append(copy.deepcopy(parent[path[-1]]))
        elif action < 0.5 and isinstance(parent, dict):
            parent[rng.choice(KEYS)] = rng.choice(JUNK)
        else:
            parent[path[-1]] = rng.choice(JUNK)


def test_damaged_documents_are_reported_and_never_raise():
    rng = random.Random(802)  # nosec B311
    seen: set[str] = set()
    for _ in range(400):
        doc = sample_doc()
        _damage(rng, doc)
        result = check_model(doc, Facts())
        assert result.saveable or any(issue.level == "error" for issue in result.issues)
        seen |= {issue.code for issue in result.issues}
    assert seen >= {"SCHEMA", "UNKNOWN_ROW", "UNKNOWN_PERIOD", "SYNTAX"}


def test_issue_serialises_with_contract_keys_and_without_empty_ones():
    result = _edited(lambda d: _row(d, "revenue")["values"].update(FY24=800))
    assert result.issues[0].to_dict() == {
        "level": "error", "code": "UNKNOWN_PERIOD", "message": "行 revenue: values のキー FY24 の期は無い",
        "rowId": "revenue", "periodId": "FY24"}
