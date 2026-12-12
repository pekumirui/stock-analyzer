from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from app.fin_model import check_model, evaluate_model

HERE = Path(__file__).parent
EXCEL_SHARE_PRICE = 23318


def _load(name: str) -> dict:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def checked():
    return check_model(_load("lasertec_6920.json"))


@pytest.fixture(scope="module")
def expected():
    return _load("lasertec_6920_expected.json")


def _same_as_excel(got: float | None, want: float) -> bool:
    if got is None:
        return False
    if float(want).is_integer():
        return got == want
    return math.isclose(got, want, rel_tol=1e-9, abs_tol=0)


def test_document_is_saveable_without_errors(checked):
    assert checked.saveable
    assert [issue for issue in checked.issues if issue.level == "error"] == []


def test_every_excel_cell_matches_the_engine(checked, expected):
    values = checked.computed
    cells = [(f"{row_id}@{period_id}", values[row_id][period_id], want)
             for row_id, by_period in expected["periods"].items() for period_id, want in by_period.items()]
    cells += [(row_id, values[row_id], want) for row_id, want in expected["scalars"].items()]
    assert len(cells) == 801
    assert [(name, want, got) for name, got, want in cells if not _same_as_excel(got, want)] == []


def test_theoretical_share_price_is_the_excel_dcf_value(checked, expected):
    assert checked.computed["share_price"] == EXCEL_SHARE_PRICE
    assert expected["scalars"]["share_price"] == EXCEL_SHARE_PRICE


def test_sensitivity_grid_matches_the_excel_table(checked, expected):
    grid = checked.model.doc["sensitivity"]
    excel = expected["sensitivity"]
    assert grid["rowParam"]["values"] == excel["rowValues"]
    assert grid["colParam"]["values"] == excel["colValues"]
    table = []
    for wacc in grid["rowParam"]["values"]:
        line = []
        for growth in grid["colParam"]["values"]:
            evaluated = evaluate_model(checked.model, overrides={grid["rowParam"]["rowId"]: wacc,
                                                                 grid["colParam"]["rowId"]: growth})
            assert evaluated.issues == ()
            line.append(evaluated.values[grid["targetRowId"]])
        table.append(line)
    assert table == excel["table"]
    assert len(table) * len(table[0]) == 35


def test_balance_sheet_balances_in_every_period(checked):
    check = checked.computed["bs_balance_check"]
    assert len(check) == 10
    assert all(value == 0 for value in check.values())


def test_scenarios_evaluate_cleanly_and_order_the_share_price(checked):
    prices = {}
    for scenario in ("base", "bull", "bear"):
        evaluated = evaluate_model(checked.model, scenario_id=scenario)
        assert evaluated.issues == ()
        assert all(value == 0 for value in evaluated.values["bs_balance_check"].values())
        prices[scenario] = evaluated.values["share_price"]
    assert prices["base"] == EXCEL_SHARE_PRICE
    assert prices["bear"] < prices["base"] < prices["bull"]
