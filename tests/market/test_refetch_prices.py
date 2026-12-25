from __future__ import annotations

from datetime import date
from typing import ClassVar
from unittest.mock import patch


from app.db import SessionLocal, init_db, upsert
from app.market.ingest import run_daily, run_refetch_prices
from app.models import DailyPrice
from tests.market.no_feeds import NoFeeds

API = {
    "2026-09-25": {"C": 55780, "AdjFactor": 1.0, "AdjC": 18593.3},
    "2026-09-28": {"C": 53340, "AdjFactor": 1.0, "AdjC": 17780.0},
    "2026-09-29": {"C": 17880, "AdjFactor": 1 / 3, "AdjC": 17880.0},
}


def _bar(day: str, code: str = "285A0") -> dict:
    v = API[day]
    return {"Code": code, "Date": day, "O": v["C"], "H": v["C"], "L": v["C"], "C": v["C"],
            "UL": "0", "LL": "0", "ExRT": None, "Vo": 1, "Va": 1, "AdjFactor": v["AdjFactor"], "MktCap": 50,
            "AdjO": v["AdjC"], "AdjH": v["AdjC"], "AdjL": v["AdjC"], "AdjC": v["AdjC"], "AdjVo": 1}


class JQ(NoFeeds):
    calls: ClassVar[list[str]] = []
    broken: ClassVar[set[str]] = set()
    no_caps: ClassVar[set[str]] = set()

    def __enter__(self) -> "JQ":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def equities_master(self, date: str | None = None) -> list[dict]:
        return []

    def bars_daily(self, date: str | None = None, code: str | None = None, **kwargs) -> list[dict]:
        JQ.calls.append(f"bars:{date or code}")
        if date in JQ.broken:
            raise RuntimeError("503")
        if code:
            return [_bar(d, code) for d in API]
        return [_bar(date)] if date in API else []

    def valuation(self, date: str) -> list[dict]:
        return [] if date in JQ.no_caps else [{"Code": "285A0", "Date": date, "MktCap": 40}]

    def topix(self, **kwargs) -> list[dict]:
        return []

    def fins_summary(self, **kwargs) -> list[dict]:
        return []


def _stale(db) -> None:
    upsert(db, DailyPrice, [
        {"code": "285A0", "date": date.fromisoformat(d), "close": API[d]["C"],
         "adj_close": API[d]["C"], "adj_factor": 1.0}
        for d in ("2026-09-25", "2026-09-28")])


def _adj(db, d: str) -> float:
    return db.get(DailyPrice, ("285A0", date.fromisoformat(d))).adj_close


def test_split_day_readjusts_in_db() -> None:
    init_db()
    db = SessionLocal()
    try:
        _stale(db)
        JQ.calls = []
        with patch("app.market.ingest.JQuantsClient", JQ):
            run_daily(db, "2026-09-29")
        assert "bars:285A0" not in JQ.calls
        db.expire_all()
        assert _adj(db, "2026-09-28") == 17780.0
        assert _adj(db, "2026-09-25") == 18593.3
    finally:
        db.close()


def test_refetch_fills_flags_and_resumes() -> None:
    init_db()
    db = SessionLocal()
    try:
        db.query(DailyPrice).delete()
        db.commit()
        _stale(db)
        JQ.calls, JQ.broken = [], {"2026-09-28"}
        with patch("app.market.ingest.JQuantsClient", JQ):
            assert run_refetch_prices(db) == 1
        db.expire_all()
        assert _adj(db, "2026-09-25") == 18593.3
        assert db.get(DailyPrice, ("285A0", date(2026, 9, 25))).upper_limit == 0
        assert _adj(db, "2026-09-28") == 53340
        JQ.calls, JQ.broken = [], set()
        with patch("app.market.ingest.JQuantsClient", JQ):
            assert run_refetch_prices(db) == 0
        assert JQ.calls == ["bars:2026-09-28"]
        db.expire_all()
        assert _adj(db, "2026-09-28") == 17780.0
    finally:
        db.close()


def test_refetch_takes_the_day_again_until_its_market_caps_are_out() -> None:
    init_db()
    db = SessionLocal()
    try:
        db.query(DailyPrice).delete()
        db.commit()
        _stale(db)
        JQ.calls, JQ.broken, JQ.no_caps = [], set(), {"2026-09-28"}
        with patch("app.market.ingest.JQuantsClient", JQ):
            assert run_refetch_prices(db) == 1
            JQ.no_caps = set()
            assert run_refetch_prices(db) == 0
        assert JQ.calls == ["bars:2026-09-25", "bars:2026-09-28", "bars:2026-09-28"]
        db.expire_all()
        assert [p.market_cap for p in db.query(DailyPrice).order_by(DailyPrice.date)] == [40, 40]
    finally:
        db.close()
