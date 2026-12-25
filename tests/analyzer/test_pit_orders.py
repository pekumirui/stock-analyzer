from __future__ import annotations

import pytest

from tests.analyzer.pit_order_cases import BROKE_BEFORE, CUT, LATEST, ORDER, Findings, run, sequences


@pytest.fixture(scope="module")
def findings() -> Findings:
    return run()


@pytest.mark.parametrize("prop", [CUT, ORDER, LATEST], ids=["cut", "order", "latest"])
def test_every_order_of_filings_gives_the_cumulative_and_outputs_readable_by_as_of(findings: Findings, prop: str) -> None:
    assert findings.examples.get(prop, []) == []


@pytest.mark.parametrize("shape", BROKE_BEFORE, ids=lambda f: f.__name__)
def test_the_orders_that_broke_before_are_generated(shape) -> None:
    assert any(shape(seq) for seq in sequences())
