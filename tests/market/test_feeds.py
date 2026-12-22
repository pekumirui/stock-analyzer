from __future__ import annotations

from datetime import date

import pytest

from app.db import SessionLocal
from app.market import feeds
from app.market.jquants_names import SECTOR33_NAMES
from app.models import IndexBar, SectorShortSelling, ShortPosition
from tests.market.no_feeds import NoFeeds

D21, D22 = "2026-12-21", "2026-12-22"


def _bar(code: str, day: str, **over) -> dict:
    return {"Date": day, "Code": code, "O": 1.0, "H": 3.0, "L": 0.5, "C": 2.0, **over}


def _ratio(s33: str, day: str) -> dict:
    return {"Date": day, "S33": s33, "SellExShortVa": 60.0, "ShrtWithResVa": 30.0, "ShrtNoResVa": 10.0}


def _short(code: str, day: str, **over) -> dict:
    return {"DiscDate": day, "CalcDate": "2026-12-17", "Code": code, "SSName": "Nomura International plc",
            "SSAddr": "London", "DICName": "-", "DICAddr": "-", "FundName": " ", "ShrtPosToSO": 0.0054,
            "ShrtPosShares": 38830.0, "ShrtPosUnits": 388.0, "PrevRptDate": "2026-12-16", "PrevRptRatio": 0.0064,
            "Notes": "-", **over}


class JQ(NoFeeds):
    def __init__(self, bars=(), ratios=(), shorts=()):
        self.bars, self.ratios, self.shorts = bars, ratios, shorts

    def index_bars(self, date):
        return [r for r in self.bars if r["Date"] == date]

    def short_ratio(self, date):
        return [r for r in self.ratios if r["Date"] == date]

    def short_sale_report(self, disc_date):
        return [r for r in self.shorts if r["DiscDate"] == disc_date]


@pytest.fixture
def db():
    with SessionLocal() as s:
        for model in (IndexBar, SectorShortSelling, ShortPosition):
            s.query(model).delete()
        s.commit()
        yield s


def _shorts(db) -> list[tuple]:
    return [(r.disc_date.isoformat(), r.seq, r.code, r.shares) for r in
            db.query(ShortPosition).order_by(ShortPosition.disc_date, ShortPosition.seq)]


def test_a_day_of_every_feed(db) -> None:
    jq = JQ([_bar("0000", D22), _bar("6000", D22, O=None, H=None, L=None), _bar("ZZZZ", D22)],
            [_ratio("5250", D22), _ratio("9999", D22)], [_short("130A0", D22)])
    assert feeds.ingest_day(db, jq, D22) == "信用規制0 / 信用残高0 / 指数3 / 業種別空売り2 / 空売り残高1"
    bars = {r.code: (r.name, r.open, r.close) for r in db.query(IndexBar)}
    assert bars == {"0000": ("TOPIX", 1.0, 2.0), "6000": ("配当込みTOPIX", None, 2.0), "ZZZZ": (None, 1.0, 2.0)}
    r = db.get(SectorShortSelling, (date(2026, 12, 22), "5250"))
    assert (r.sector33, r.sell_ex_short_value, r.short_restricted_value, r.short_unrestricted_value) == (
        "情報･通信業", 60.0, 30.0, 10.0)
    s = db.query(ShortPosition).one()
    assert (s.seller, s.client, s.fund, s.notes) == ("Nomura International plc", None, None, None)
    assert (s.calc_date, s.ratio, s.prev_calc_date, s.prev_ratio) == (
        date(2026, 12, 17), 0.0054, date(2026, 12, 16), 0.0064)


def test_identical_short_reports_are_all_kept_and_refetch_replaces_only_that_day(db) -> None:
    same = _short("11110", D22)
    feeds.ingest_day(db, JQ(shorts=[_short("99990", D21), same, same, _short("22220", D22)]), D21)
    feeds.ingest_day(db, JQ(shorts=[same, same, _short("22220", D22)]), D22)
    assert _shorts(db) == [(D21, 1, "99990", 38830.0), (D22, 1, "11110", 38830.0), (D22, 2, "11110", 38830.0),
                           (D22, 3, "22220", 38830.0)]
    feeds.ingest_day(db, JQ(shorts=[_short("33330", D22, ShrtPosShares=5.0)]), D22)
    assert _shorts(db) == [(D21, 1, "99990", 38830.0), (D22, 1, "33330", 5.0)]


def test_empty_response_keeps_what_was_saved(db) -> None:
    feeds.ingest_day(db, JQ(shorts=[_short("11110", D22)]), D22)
    feeds.ingest_day(db, JQ(), D22)
    assert len(_shorts(db)) == 1


def test_backfill_asks_each_feed_only_for_missing_days(db) -> None:
    days = [D21, D22]
    full = JQ([_bar("0000", d) for d in days], [_ratio("0050", d) for d in days], [_short("11110", d) for d in days])
    feeds.ingest_day(db, full, D22)
    asked = []

    class Spy(JQ):
        def index_bars(self, date):
            asked.append(("index", date))
            return super().index_bars(date)

        def short_sale_report(self, disc_date):
            asked.append(("short", disc_date))
            return super().short_sale_report(disc_date)

    feeds.backfill(db, Spy(full.bars, full.ratios, full.shorts), days)
    assert asked == [("index", D21), ("short", D21)]
    assert (db.query(IndexBar).count(), db.query(SectorShortSelling).count(), len(_shorts(db))) == (2, 2, 2)


def test_sector_names_cover_the_33_sectors_and_other() -> None:
    assert len(SECTOR33_NAMES) == 34 and SECTOR33_NAMES["9999"] == "その他"
