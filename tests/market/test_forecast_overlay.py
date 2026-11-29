from __future__ import annotations

import os
from dataclasses import replace

import pytest

from tests.market.forecast_overlay_cases import (DIV, PERF, WITHDRAW, Allow, Disclosure, code_value, count,
                                                 mismatches)

MAX_LEN = 4 if os.environ.get("FORMAL_FULL") == "1" else 3


@pytest.mark.parametrize("item", [PERF, DIV])
def test_every_order_of_disclosures_gives_the_expected_forecast(item: str) -> None:
    assert mismatches(item, MAX_LEN, Allow()) == []


@pytest.mark.parametrize("flag", ["older_report", "blank_correction", "correction_after_revision",
                                  "stale_revision"])
def test_the_orders_that_broke_before_are_generated(flag: str) -> None:
    assert count(DIV, 3, replace(Allow(), **{flag: False})) < count(DIV, 3, Allow())


def test_a_withdrawal_without_a_mark_keeps_the_previous_forecast() -> None:
    seq = [Disclosure("report", "original", 1, 2, "v1", False, 1),
           Disclosure("revision", "-", 1, 0, WITHDRAW, False, 2)]
    assert code_value(seq, PERF) == 100.0
    assert code_value([seq[0], replace(seq[1], marked=True)], PERF) is None
