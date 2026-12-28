from __future__ import annotations

from datetime import date

import pytest

from app.research import increment
from app.research.portfolio import Picks


@pytest.fixture(autouse=True)
def a_portfolio_that_fits_the_test_market(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(increment, "STYLE", Picks(10, 0.5))
    monkeypatch.setattr(increment, "FIRST", date(2017, 1, 9))
