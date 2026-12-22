from __future__ import annotations

import sys
from datetime import date
from itertools import permutations
from unittest.mock import patch

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.market import ingest
from app.market.margin import alerts_on
from app.models import MarginAlert, MarginBalance
from jobs.market import run_batch

FLAGS = ("Restricted", "DailyPublication", "Monitoring", "RestrictedByJSF", "PrecautionByJSF", "UnclearOrSecOnAlert")
D17, D18, D21, D22 = "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"


def _alert(code: str, app: str, pub: str, *on: str, reg: str = "001", **over) -> dict:
    nums = ("ShrtOut", "ShrtOutChg", "ShrtOutRatio", "LongOut", "LongOutChg", "LongOutRatio", "SLRatio",
            "ShrtNegOut", "ShrtNegOutChg", "ShrtStdOut", "ShrtStdOutChg",
            "LongNegOut", "LongNegOutChg", "LongStdOut", "LongStdOutChg")
    return {"Code": code, "AppDate": app, "PubDate": pub, "TSEMrgnRegCls": reg,
            "PubReason": {f: "1" if f in on else "0" for f in FLAGS}, **{n: float(i) for i, n in enumerate(nums)}, **over}


def _balance(code: str, day: str, pub: str | None, iss: str = "2") -> dict:
    kinds = ("Shrt", "Long", "ShrtNeg", "LongNeg", "ShrtStd", "LongStd")
    return {"Code": code, "Date": day, "PubDate": pub, "IssType": iss,
            **{f"{k}Vol": float(i) for i, k in enumerate(kinds)},
            **{f"{k}Val": None if pub is None else i * 100.0 for i, k in enumerate(kinds)}}


class JQ:
    def __init__(self, alerts=(), balances=(), days=()):
        self.alerts, self.balances, self.days, self.asked = alerts, balances, days, []

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def trading_days(self, from_, to):
        return list(self.days)

    def margin_alert(self, pub_date):
        self.asked.append(("alert", pub_date))
        return [r for r in self.alerts if r["PubDate"] == pub_date]

    def margin_interest(self, date=None, published_date=None):
        self.asked.append(("balance", date or published_date))
        return [r for r in self.balances if (r["Date"] == date if date else r["PubDate"] == published_date)]


@pytest.fixture
def db():
    with SessionLocal() as s:
        for model in (MarginAlert, MarginBalance):
            s.query(model).delete()
        s.commit()
        yield s


def _on(db, day: str) -> dict[str, float]:
    return {code: r.short_out for code, r in alerts_on(db, date.fromisoformat(day)).items()}


def test_published_day_is_saved_with_marks_as_null(db) -> None:
    jq = JQ([_alert("13570", D21, D22, "RestrictedByJSF", ShrtOutChg="-", LongOutRatio="*", SLRatio="*")],
            [_balance("13570", D21, D22, "1")])
    assert ingest.ingest_margin_published(db, jq, D22) == (1, 1)
    a = db.query(MarginAlert).one()
    assert (a.app_date, a.pub_date, a.reg_class) == (date(2026, 12, 21), date(2026, 12, 22), "001")
    assert (a.short_out_chg, a.long_out_ratio, a.sl_ratio) == (None, None, None)
    assert (a.short_out, a.long_out, a.long_std_out_chg) == (0.0, 3.0, 14.0)
    b = db.query(MarginBalance).one()
    assert (b.date, b.pub_date, b.iss_type) == (date(2026, 12, 21), date(2026, 12, 22), "1")
    assert (b.long_vol, b.long_std_vol, b.long_std_val) == (1.0, 5.0, 500.0)


@pytest.mark.parametrize("bits", range(2 ** len(FLAGS)))
def test_every_combination_of_reasons_keeps_its_own_column(db, bits) -> None:
    on = [f for i, f in enumerate(FLAGS) if bits >> i & 1]
    ingest.ingest_margin_published(db, JQ([_alert("72030", D21, D22, *on)]), D22)
    a = alerts_on(db, date(2026, 12, 22))["72030"]
    got = (a.restricted, a.daily_publication, a.monitoring, a.restricted_by_jsf, a.precaution_by_jsf,
           a.unclear_or_sec_on_alert)
    assert got == tuple(int(f in on) for f in FLAGS)


def test_unknown_reason_is_not_saved_as_no_restriction(db) -> None:
    row = _alert("72030", D21, D22)
    row["PubReason"]["RestrictedByJSF"] = None
    with pytest.raises(IntegrityError):
        ingest.ingest_margin_published(db, JQ([row]), D22)
    assert db.query(MarginAlert).count() == 0


@pytest.mark.parametrize("order", permutations((D18, D21, D22)))
def test_correction_replaces_the_row_from_its_publication_day(db, order) -> None:
    jq = JQ([_alert("11110", D17, D18, ShrtOut=1.0), _alert("22220", D17, D18, ShrtOut=2.0),
             _alert("11110", D17, D21, ShrtOut=9.0), _alert("11110", D18, D21, ShrtOut=3.0),
             _alert("33330", D18, D22, ShrtOut=5.0), _alert("11110", D18, D22, ShrtOut=4.0)])
    for day in order:
        ingest.ingest_margin_published(db, jq, day)
    assert db.query(MarginAlert).count() == 6
    assert _on(db, D17) == {}
    assert _on(db, D18) == {"11110": 1.0, "22220": 2.0}
    assert _on(db, D21) == {"11110": 3.0}
    assert _on(db, D22) == {"11110": 4.0, "33330": 5.0}


def test_same_day_twice_changes_nothing(db) -> None:
    jq = JQ([_alert("11110", D21, D22)], [_balance("11110", D21, D22)])
    for _ in range(2):
        ingest.ingest_margin_published(db, jq, D22)
    assert (db.query(MarginAlert).count(), db.query(MarginBalance).count()) == (1, 1)


def test_backfill_asks_week_ends_before_the_daily_start_and_resumes(db, monkeypatch) -> None:
    days = ["2026-08-10", "2026-08-12", "2026-08-13", "2026-09-17", "2026-09-18", "2026-09-25", "2026-09-28"]
    want = ["2026-08-13", "2026-09-18", "2026-09-25", "2026-09-28"]
    jq = JQ([_alert("11110", d, d) for d in days], [_balance("11110", d, None) for d in want], days)
    monkeypatch.setattr(ingest, "JQuantsClient", jq)
    monkeypatch.setattr(sys, "argv", ["run_batch.py", "--backfill-margin", "10"])
    with patch.object(run_batch, "sync", side_effect=AssertionError), \
            patch.object(run_batch.analytics, "compute_indicators", side_effect=AssertionError):
        run_batch.main()
        assert [d for k, d in jq.asked if k == "alert"] == days
        assert [d for k, d in jq.asked if k == "balance"] == want
        jq.asked.clear()
        run_batch.main()
    assert jq.asked == []
    assert (db.query(MarginAlert).count(), db.query(MarginBalance).count()) == (len(days), len(want))
