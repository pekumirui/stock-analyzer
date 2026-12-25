from __future__ import annotations

import os
import sys
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))
os.environ.setdefault("JQUANTS_API_KEY", "test-key")

from alert_patterns import should_page
from app.db import SessionLocal
from app.market import feeds
from app.market.jquants import JQuantsClient
from app.market.stock_classes import BEFORE, OPEN
from app.models import (Base, DailyPrice, IndexBar, MarginAlert, MarginBalance, ScreenMetric, SectorShortSelling,
                        ShortPosition, Stock, StockClassInterval, Topix)
from jobs.market import run_batch
from tests.market.test_margin import _alert, _balance

PRIOR, DAY = "2026-12-21", "2026-12-22"
CODES = [f"{i:04d}0" for i in range(1000, 1040)]
SAVED = (MarginAlert, MarginBalance, IndexBar, SectorShortSelling, ShortPosition)
TODAY_ON_SCREEN = {(date.fromisoformat(DAY), 0.5)}


def _short_position(code: str, ratio: float) -> dict:
    return {"Code": code, "DiscDate": DAY, "CalcDate": PRIOR, "SSName": "売り手", "DICName": "", "FundName": "",
            "ShrtPosToSO": ratio, "ShrtPosShares": 1.0, "ShrtPosUnits": 1.0, "PrevRptDate": None,
            "PrevRptRatio": None, "Notes": ""}


FEEDS = {
    "/markets/margin-alert": [_alert(c, PRIOR, DAY, "RestrictedByJSF") for c in CODES[:3]],
    "/markets/margin-interest": [{**_balance(c, PRIOR, DAY), "ShrtVol": 2.0} for c in CODES],
    "/indices/bars/daily": [{"Code": "0000", "Date": DAY, "O": 1, "H": 1, "L": 1, "C": 1}],
    "/markets/short-ratio": [{"Date": DAY, "S33": "0050", "SellExShortVa": 1, "ShrtWithResVa": 1, "ShrtNoResVa": 1}],
    "/markets/short-sale-report": [_short_position(CODES[0], 0.01), _short_position(CODES[1], 0.02)],
}
NO_REPORTS_YET = {**FEEDS, "/markets/short-sale-report": []}
PART = {**NO_REPORTS_YET, "/markets/margin-alert": FEEDS["/markets/margin-alert"][:1], "/markets/short-ratio": []}
NOTHING = {path: [] for path in FEEDS}


def _api(answers: dict, *, prices: int = len(CODES), broken: str | None = None,
         net: dict[str, dict[str, float]] | None = None, gross: float | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v2")
        if path == broken:
            return httpx.Response(503)
        today = DAY in request.url.params.values()
        data: list[dict] = []
        if path == "/equities/master":
            data = [{"Date": DAY, "Code": c, "CoName": c, "S33Nm": "機械", "MktNm": "プライム", "ProdCat": "011",
                     "MrgnNm": "貸借"} for c in CODES]
        elif path == "/equities/bars/daily" and today:
            data = [{"Code": c, "Date": DAY, "O": 110, "H": 110, "L": 110, "C": 110, "Vo": 10, "Va": 1e6,
                     "AdjFactor": 1, "AdjO": 110, "AdjH": 110, "AdjL": 110, "AdjC": 110, "MktCap": gross}
                    for c in CODES[:prices]]
        elif path == "/equities/valuation" and net:
            day = request.url.params["date"]
            data = [{"Code": c, "Date": day, "MktCap": net[day].get(c)} for c in CODES] if day in net else []
        elif path == "/indices/bars/daily/topix":
            data = [{"Date": DAY, "O": 1, "H": 1, "L": 1, "C": 1}]
        elif path in answers and today:
            data = answers[path]
        return httpx.Response(200, json={"data": data})

    class Client(JQuantsClient):
        def __init__(self):
            super().__init__(api_key="test-key")
            self._client = httpx.Client(base_url="https://test/v2", transport=httpx.MockTransport(handle))

    return Client


def _run(client, *args: str) -> None:
    with ExitStack() as stack:
        for module in ("app.market.ingest", "app.market.earnings_schedule"):
            stack.enter_context(patch(f"{module}.JQuantsClient", client))
        stack.enter_context(patch("app.market.jquants.time.sleep"))
        stack.enter_context(patch.object(run_batch.lending_fees, "ingest"))
        stack.enter_context(patch.object(run_batch.lending_stops, "ingest"))
        stack.enter_context(patch("app.config.EARNINGS_DATE_LOOKBACK_DAYS", 2))
        stack.enter_context(patch.object(sys, "argv", ["run_batch.py", "--date", DAY, *args]))
        run_batch.main()


def _evening(client) -> None:
    _run(client, "--prices-only")


def _reset() -> None:
    prior = date.fromisoformat(PRIOR)
    listed = {"market": "プライム", "sector33": "機械", "product_category": "011", "margin_type": "貸借"}
    with SessionLocal() as db:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.add(Topix(date=prior, close=1.0))
        for c in CODES:
            db.add(Stock(code=c, name=c, **listed))
            db.add(StockClassInterval(code=c, valid_from=BEFORE, valid_to=OPEN, **listed))
            db.add(DailyPrice(code=c, date=prior, close=100.0, adj_close=100.0, adj_factor=1.0, volume=10, turnover=1e6))
        db.commit()


@pytest.fixture(autouse=True)
def _before_the_day():
    _reset()


def _tables() -> dict[str, list[str]]:
    with SessionLocal() as db:
        return {t.name: sorted(map(repr, db.execute(select(*(c for c in t.columns if c.name != "computed_at"))).all()))
                for t in Base.metadata.sorted_tables}


def _counts() -> list[int]:
    with SessionLocal() as db:
        return [db.query(m).count() for m in SAVED]


def _screen() -> set[tuple]:
    with SessionLocal() as db:
        return set(db.execute(select(ScreenMetric.price_date, ScreenMetric.margin_ratio)).all())


def test_todays_prices_and_margin_data_reach_the_screen_metrics(capsys) -> None:
    _evening(_api(NO_REPORTS_YET))
    assert _counts() == [3, 40, 1, 1, 0]
    assert _screen() == TODAY_ON_SCREEN
    out = capsys.readouterr().out
    assert "株価40 / 時価総額0（自己株込み0） / TOPIX1 / 信用規制3 / 信用残高40 / 指数1 / 業種別空売り1 / 空売り残高0" in out
    assert "銘柄を探すための指標 40 銘柄" in out


def test_nothing_is_taken_until_the_prices_are_complete() -> None:
    _evening(_api(FEEDS, prices=19))
    assert _counts() == [0] * 5
    assert _screen() == set()


def test_metrics_are_computed_from_todays_prices_when_no_margin_data_is_out_yet() -> None:
    _evening(_api(NOTHING))
    assert _counts() == [0] * 5
    assert _screen() == {(date.fromisoformat(DAY), None)}


@pytest.mark.parametrize("broken", FEEDS)
def test_failed_margin_data_does_not_stop_the_metrics_or_page(capsys, broken) -> None:
    _evening(_api(FEEDS, broken=broken))
    assert {day for day, _ in _screen()} == {date.fromisoformat(DAY)}
    out = capsys.readouterr().out
    assert "信用データを取れないので夜の回に任せる (RuntimeError)" in out
    assert [line for line in out.splitlines() if should_page("batch", line)] == []


def test_locked_database_while_saving_margin_data_does_not_stop_the_metrics(capsys) -> None:
    locked = OperationalError("INSERT", {}, Exception("database is locked"))
    with patch.object(feeds, "run_sqlite_write", side_effect=locked):
        _evening(_api(FEEDS))
    assert {day for day, _ in _screen()} == {date.fromisoformat(DAY)}
    assert "(OperationalError)" in capsys.readouterr().out


@pytest.mark.parametrize("evening", [
    _api(FEEDS), _api(NO_REPORTS_YET), _api(PART), _api(NOTHING), _api(FEEDS, prices=0),
    *(_api(FEEDS, broken=path) for path in FEEDS),
], ids=["all", "no-reports-yet", "part", "nothing", "no-prices", *FEEDS])
def test_night_run_ends_the_same_with_or_without_the_evening_run(evening) -> None:
    night = _api(FEEDS)
    _run(night)
    alone = _tables()
    assert _counts() == [3, 40, 1, 1, 2]
    assert _screen() == TODAY_ON_SCREEN
    _reset()
    _evening(evening)
    _run(night)
    assert _tables() == alone
