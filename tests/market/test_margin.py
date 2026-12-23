from __future__ import annotations

import sys
from datetime import date, timedelta
from itertools import permutations
from unittest.mock import patch

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.market import feeds
from app.market.margin import (alerts_on, balances_on, has_alerts_published_on, latest_lending_date, margin_types_on,
                               newest_balance, sector_short_ratios_on, short_reports_on)
from app.models import (LendingFee, MarginAlert, MarginBalance, SectorShortSelling, ShortPosition, StockClassInterval,
                        Topix)
from jobs.market import run_batch
from tests.market.no_feeds import NoFeeds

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


class JQ(NoFeeds):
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
        for model in (MarginAlert, MarginBalance, SectorShortSelling, ShortPosition, StockClassInterval, Topix):
            s.query(model).delete()
        s.commit()
        yield s


def _on(db, day: str) -> dict[str, float]:
    return {code: r.short_out for code, r in alerts_on(db, date.fromisoformat(day)).items()}


def test_a_day_has_its_alerts_once_the_rows_published_that_day_are_saved(db) -> None:
    jq = JQ([_alert("13570", D18, D21), _alert("13570", D21, D22)])
    seen = []
    for day in (D21, D22):
        feeds.ingest_day(db, jq, day)
        seen.append([has_alerts_published_on(db, date.fromisoformat(d)) for d in (D18, D21, D22)])
    assert seen == [[False, True, False], [False, True, True]]


def test_published_day_is_saved_with_marks_as_null(db) -> None:
    jq = JQ([_alert("13570", D21, D22, "RestrictedByJSF", ShrtOutChg="-", LongOutRatio="*", SLRatio="*")],
            [_balance("13570", D21, D22, "1")])
    assert feeds.ingest_day(db, jq, D22).startswith("信用規制1 / 信用残高1 / ")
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
    feeds.ingest_day(db, JQ([_alert("72030", D21, D22, *on)]), D22)
    a = alerts_on(db, date(2026, 12, 22))["72030"]
    got = (a.restricted, a.daily_publication, a.monitoring, a.restricted_by_jsf, a.precaution_by_jsf,
           a.unclear_or_sec_on_alert)
    assert got == tuple(int(f in on) for f in FLAGS)


def test_unknown_reason_is_not_saved_as_no_restriction(db) -> None:
    row = _alert("72030", D21, D22)
    row["PubReason"]["RestrictedByJSF"] = None
    with pytest.raises(IntegrityError):
        feeds.ingest_day(db, JQ([row]), D22)
    assert db.query(MarginAlert).count() == 0


@pytest.mark.parametrize("order", permutations((D18, D21, D22)))
def test_correction_replaces_the_row_from_its_publication_day(db, order) -> None:
    jq = JQ([_alert("11110", D17, D18, ShrtOut=1.0), _alert("22220", D17, D18, ShrtOut=2.0),
             _alert("11110", D17, D21, ShrtOut=9.0), _alert("11110", D18, D21, ShrtOut=3.0),
             _alert("33330", D18, D22, ShrtOut=5.0), _alert("11110", D18, D22, ShrtOut=4.0)])
    for day in order:
        feeds.ingest_day(db, jq, day)
    assert db.query(MarginAlert).count() == 6
    assert _on(db, D17) == {}
    assert _on(db, D18) == {"11110": 1.0, "22220": 2.0}
    assert _on(db, D21) == {"11110": 3.0}
    assert _on(db, D22) == {"11110": 4.0, "33330": 5.0}


def test_same_day_twice_changes_nothing(db) -> None:
    jq = JQ([_alert("11110", D21, D22)], [_balance("11110", D21, D22)])
    for _ in range(2):
        feeds.ingest_day(db, jq, D22)
    assert (db.query(MarginAlert).count(), db.query(MarginBalance).count()) == (1, 1)


def test_backfill_asks_week_ends_before_the_daily_start_and_resumes(db, monkeypatch) -> None:
    days = ["2026-08-10", "2026-08-12", "2026-08-13", "2026-09-17", "2026-09-18", "2026-09-25", "2026-09-28"]
    want = ["2026-08-13", "2026-09-18", "2026-09-25", "2026-09-28"]
    jq = JQ([_alert("11110", d, d) for d in days], [_balance("11110", d, None) for d in want], days)
    monkeypatch.setattr(feeds, "JQuantsClient", jq)
    monkeypatch.setattr(sys, "argv", ["run_batch.py", "--backfill-feeds", "10"])
    with patch.object(run_batch, "sync", side_effect=AssertionError), \
            patch.object(run_batch.analytics, "compute_indicators", side_effect=AssertionError):
        run_batch.main()
        assert [d for k, d in jq.asked if k == "alert"] == days
        assert [d for k, d in jq.asked if k == "balance"] == want
        jq.asked.clear()
        run_batch.main()
    assert jq.asked == []
    assert (db.query(MarginAlert).count(), db.query(MarginBalance).count()) == (len(days), len(want))


def _balance_seen(db, day: str) -> str | None:
    b = balances_on(db, date.fromisoformat(day), "72030").get("72030")
    return b and b.date.isoformat()


def test_dated_balance_is_seen_from_the_night_it_was_published(db) -> None:
    db.add_all(MarginBalance(code="72030", date=date.fromisoformat(d), pub_date=date.fromisoformat(p), iss_type="2")
               for d, p in ((D18, D21), (D21, D22)))
    db.commit()
    assert [_balance_seen(db, d) for d in (D18, D21, D22, "2026-12-23")] == [None, D18, D21, D21]


@pytest.mark.parametrize("app_date,sessions,seen_from", [
    ("2026-09-11", ["2026-09-10", "2026-09-11", "2026-09-14", "2026-09-15", "2026-09-16"], "2026-09-15"),
    ("2026-09-18", ["2026-09-17", "2026-09-18", "2026-09-24", "2026-09-25", "2026-09-28"], "2026-09-25"),
    ("2026-04-30", ["2026-04-30", "2026-05-01", "2026-05-07", "2026-05-08"], "2026-05-07"),
])
def test_undated_balance_is_seen_from_the_second_session_after_it(db, app_date, sessions, seen_from) -> None:
    db.add_all(Topix(date=date.fromisoformat(d), close=1.0) for d in sessions)
    db.add(MarginBalance(code="72030", date=date.fromisoformat(app_date), pub_date=None, iss_type="2"))
    db.commit()
    first = date.fromisoformat(sessions[0])
    days = [(first + timedelta(days=i)).isoformat() for i in range((date.fromisoformat(sessions[-1]) - first).days + 1)]
    assert [d for d in days if _balance_seen(db, d)] == [d for d in days if d >= seen_from]


def test_undated_balance_is_hidden_while_sessions_are_unknown(db) -> None:
    db.add(MarginBalance(code="72030", date=date(2026, 9, 11), pub_date=None, iss_type="2"))
    db.commit()
    assert _balance_seen(db, "2026-12-22") is None


def test_stock_missing_from_the_latest_balance_list_has_no_balance(db) -> None:
    db.add_all([MarginBalance(code="72030", date=date(2026, 12, 18), pub_date=date(2026, 12, 21), iss_type="2"),
                MarginBalance(code="99840", date=date(2026, 12, 21), pub_date=date(2026, 12, 22), iss_type="2")])
    db.commit()
    assert _balance_seen(db, D21) == D18
    assert _balance_seen(db, D22) is None


@pytest.mark.parametrize("balance_day,alert_day,want", [
    (D17, D18, "alert"), (D18, D18, "balance"), (D21, D18, "balance"), (None, D18, "alert"), (D18, None, "balance"),
    (None, None, None),
])
def test_newer_application_date_wins(balance_day, alert_day, want) -> None:
    balance = balance_day and MarginBalance(date=date.fromisoformat(balance_day), short_vol=100.0, long_vol=250.0)
    alert = alert_day and MarginAlert(app_date=date.fromisoformat(alert_day), pub_date=date(2026, 12, 21), short_out=0.0,
                                      long_out=7.0)
    b = newest_balance(balance, alert)
    got = b and (b.app_date.isoformat(), b.long_vol, b.ratio)
    assert got == {"alert": (alert_day, 7.0, None), "balance": (balance_day, 250.0, 2.5), None: None}[want]


def test_margin_type_changes_on_the_first_day_of_the_new_interval(db) -> None:
    db.add_all(StockClassInterval(code="72030", valid_from=a, valid_to=b, margin_type=t) for a, b, t in (
        (date.min, date(2026, 4, 1), None), (date(2026, 4, 1), date(2026, 12, 21), "信用"),
        (date(2026, 12, 21), date(2026, 12, 23), "貸借")))
    db.commit()
    seen = [margin_types_on(db, date.fromisoformat(d)) for d in ("2026-03-31", "2026-04-01", "2026-12-20", D21, D22, "2026-12-23")]
    assert seen == [{"72030": None}, {"72030": "信用"}, {"72030": "信用"}, {"72030": "貸借"}, {"72030": "貸借"}, {}]
    assert margin_types_on(db, date(2026, 12, 22), "99840") == {}


CANCEL = "2026年12月17日に計算を行った報告について左記のとおり取り消します。"
UNCHANGED = "2026年12月17日に計算を行った報告について、変動がなかったため、左記のとおり報告を取り消します。"


def _report(disc: str, calc: str, ratio: float, *, seq: int = 1, seller: str = "A", fund: str | None = None,
            notes: str | None = None) -> ShortPosition:
    return ShortPosition(disc_date=date.fromisoformat(disc), seq=seq, code="72030", calc_date=date.fromisoformat(calc),
                         seller=seller, fund=fund, ratio=ratio, shares=ratio * 1e6, notes=notes)


@pytest.mark.parametrize("reports,seen", [
    ([(D21, D17, 0.0054)], {D18: [], D21: [0.0054]}),
    ([(D18, D17, 0.0080), (D22, D21, 0.0049)], {D21: [0.0080], D22: []}),
    ([(D18, D17, 0.0050)], {D18: [0.0050]}),
    ([(D18, D17, 0.0080), (D21, D18, 0.0090), (D22, D17, 0.0070)], {D21: [0.0090], D22: [0.0090]}),
    ([(D18, D17, 0.0080), (D22, D17, 0.0070)], {D21: [0.0080], D22: [0.0070]}),
    ([(D18, D17, 0.0104), (D22, D17, 0.0, CANCEL)], {D21: [0.0104], D22: []}),
    ([(D17, "2026-12-15", 0.0060), (D18, D17, 0.0104), (D22, D17, 0.0, CANCEL)], {D21: [0.0104], D22: [0.0060]}),
    ([(D17, "2026-12-15", 0.0060), (D18, D17, 0.0104), (D22, D17, 0.0, "変更")], {D21: [0.0104], D22: []}),
    ([(D18, D17, 0.0022), (D22, D17, 0.0064, UNCHANGED)], {D21: [], D22: [0.0064]}),
])
def test_short_report_in_force(db, reports, seen) -> None:
    db.add_all(_report(disc, calc, ratio, notes=notes[0] if notes else None) for disc, calc, ratio, *notes in reports)
    db.commit()
    assert {d: [r.ratio for r in short_reports_on(db, "72030", date.fromisoformat(d))] for d in seen} == seen


@pytest.mark.parametrize("order", permutations(((0.0, CANCEL), (0.0, CANCEL), (0.0203, "変更"))))
def test_correction_published_with_its_cancellation_survives_in_any_order(db, order) -> None:
    db.add(_report(D18, D17, 0.0172))
    db.add_all(_report(D22, D17, ratio, seq=i, notes=notes) for i, (ratio, notes) in enumerate(order, 1))
    db.commit()
    assert [r.ratio for r in short_reports_on(db, "72030", date(2026, 12, 22))] == [0.0203]


def test_each_seller_and_fund_keeps_its_own_latest_report_from_the_largest(db) -> None:
    db.add_all([_report(D18, D17, 0.006, seller="A", fund="X"), _report(D21, D18, 0.009, seq=1, seller="A", fund="Y"),
                _report(D21, D18, 0.02, seq=2, seller="B"), _report("2025-12-24", "2025-12-22", 0.007, seller="C"),
                _report("2025-12-22", "2025-12-21", 0.03, seller="D")])
    db.commit()
    assert [(r.seller, r.fund) for r in short_reports_on(db, "72030", date(2026, 12, 22))] == [
        ("B", None), ("A", "Y"), ("C", None), ("A", "X")]


def test_sector_ratio_is_that_day_or_the_last_one_before(db) -> None:
    db.add_all(SectorShortSelling(date=date.fromisoformat(d), s33="5250", sector33="情報･通信業", sell_ex_short_value=60.0,
                                  short_restricted_value=x, short_unrestricted_value=10.0) for d, x in ((D18, 30.0), (D22, 70.0)))
    db.commit()
    assert sector_short_ratios_on(db, date(2026, 12, 17)) == (None, {})
    assert sector_short_ratios_on(db, date(2026, 12, 21)) == (date(2026, 12, 18), {"情報･通信業": 0.4})
    assert sector_short_ratios_on(db, date(2026, 12, 22)) == (date(2026, 12, 22), {"情報･通信業": 80 / 140})


@pytest.mark.parametrize("day,seen", [
    (17, None), (18, 17), (19, 17), (20, 17), (21, 18), (22, 21), (23, 21),
], ids=["当日はまだ", "翌営業日の夜", "土曜は金曜の分を見ない", "日曜も", "月曜に金曜の分", "火曜に月曜の分", "取れていない日の次は前の分"])
def test_lending_fees_are_seen_from_the_next_session(day, seen) -> None:
    with SessionLocal() as db:
        db.query(LendingFee).delete()
        db.add_all(LendingFee(code="13010", app_date=date(2026, 12, d), settle_date=date(2026, 12, d), over_lent=0, max_fee=1.0)
                   for d in (17, 18, 21))
        db.commit()
        assert latest_lending_date(db, date(2026, 12, day)) == (seen and date(2026, 12, seen))
