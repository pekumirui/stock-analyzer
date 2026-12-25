from __future__ import annotations

import sys
from datetime import date, timedelta
from functools import partial

import httpx
import pytest

from app.db import SessionLocal
from app.market.lending_fees import ALERT, COLUMNS, MIN_ROWS, Fee, JsfError, LendingFeesError, fetch, ingest, parse
from app.market.margin import lending_fees_for
from app.models import LendingFee, Topix
from deploy.alert_patterns import should_page
from jobs.market import run_batch

FRI, MON, TUE, WED = date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)
HEAD = [
    "品貸料率一覧,,,,,,,,,,,,,,,",
    ("（注）取引所区分「東証」の貸株超過株数は東証およびPTSの貸借残高を合算した貸株超過株数です。最高料率および前日品貸料率は"
    "１日１株・口当り、また当日品貸料率は１日１株・口当りの品貸料率に当日品貸日数を乗じて表示してあります。,,,,,,,,,,,,,,,"),
    "抽出条件,全体,,,,,,,,,,,,,,",
    ",".join(COLUMNS),
]
REAL = [
    "20261221,20261223,1325,ＮＦブラジル株,東証,決算,20270708,247.90,1560,6.00,0.00,1,0.00,,,F",
    "20261221,20261223,133A,ＧＸ超短期米国債,東証,決算,20270124,1096.00,0,60.00,*****,*****,*****,満額,,",
    "20261221,20261223,1419,タマホーム,東証,決算,20270228,1944.00,331000,8.00,0.15,1,0.15,,注意,D",
    "20261221,20261223,1433,ベステラ,東証,決算,20270131,1355.00,0,5.60,*****,*****,*****,満額,停止,",
    "20261221,20261223,1599,ｉＦＪＰＸ日経４００,東証,決算,20270110,36600.00,4,90.00,5.00,1,*****,,,F",
]
FILLER = [f"20261221,20261223,{5000 + i},銘柄,東証,決算,20270331,100.00,0,1.00,*****,*****,*****,満額,,"
          for i in range(MIN_ROWS - len(REAL))]


def _file(*rows: str, head: list[str] | None = None, filler: list[str] = FILLER, day: date = MON) -> bytes:
    text = "\r\n".join([*(head or HEAD), *(rows or REAL), *filler]) + "\r\n"
    return text.replace("20261221", f"{day:%Y%m%d}").encode("cp932")


def _swap(old: str, new: str) -> bytes:
    assert sum(old in line for line in REAL) == 1
    return _file(*(line.replace(old, new) for line in REAL))


def _boom():
    raise RuntimeError("boom")


@pytest.fixture
def db():
    with SessionLocal() as s:
        s.query(LendingFee).delete()
        s.query(Topix).delete()
        s.add_all(Topix(date=d, close=1.0) for d in (FRI - timedelta(days=1), FRI, MON))
        s.commit()
        yield s


def _stored(db) -> dict[date, int]:
    db.expire_all()
    out: dict[date, int] = {}
    for (d,) in db.query(LendingFee.app_date):
        out[d] = out.get(d, 0) + 1
    return out


def _alerts(capsys) -> list[str]:
    lines = [line for line in capsys.readouterr().out.splitlines() if ALERT in line]
    assert all(should_page("batch", f"2026-12-22 19:30:05 {line}") for line in lines)
    return lines


def test_real_rows_are_read_with_zero_and_fully_lent_apart() -> None:
    fees = {f.code: f for f in parse(_file())}
    assert len(fees) == MIN_ROWS
    assert fees["13250"] == Fee("13250", MON, WED, 1560, 6.0, 0.0, 1, None)
    assert fees["133A0"] == Fee("133A0", MON, WED, 0, 60.0, None, None, None)
    assert fees["14190"] == Fee("14190", MON, WED, 331000, 8.0, 0.15, 1, "注意")
    assert fees["14330"] == Fee("14330", MON, WED, 0, 5.6, None, None, "停止")


def test_fee_stays_multiplied_by_days() -> None:
    fee = next(f for f in parse(_swap("8.00,0.15,1,0.15", "8.00,0.45,3,0.15")) if f.code == "14190")
    assert (fee.fee, fee.days) == (0.45, 3)


def test_five_letter_code_of_a_preferred_share_is_kept() -> None:
    assert "25935" in {f.code for f in parse(_swap(",1419,", ",25935,"))}


def test_only_tokyo_rows_are_kept() -> None:
    nagoya = REAL[2].replace("東証", "名証").replace("0.15", "9.99")
    fees = parse(_file(*REAL, nagoya))
    assert len(fees) == MIN_ROWS
    assert [f.fee for f in fees if f.code == "14190"] == [0.15]


@pytest.mark.parametrize("i", range(len(COLUMNS)))
def test_any_other_heading_is_refused(i) -> None:
    renamed = [c + "x" if j == i else c for j, c in enumerate(COLUMNS)]
    with pytest.raises(LendingFeesError, match="見出し"):
        parse(_file(head=[*HEAD[:3], ",".join(renamed)]))


@pytest.mark.parametrize("columns", [COLUMNS[:-1], (*COLUMNS, "新しい列"), (COLUMNS[1], COLUMNS[0], *COLUMNS[2:])])
def test_moved_or_added_columns_are_refused(columns) -> None:
    with pytest.raises(LendingFeesError, match="見出し"):
        parse(_file(head=[*HEAD[:3], ",".join(columns)]))


@pytest.mark.parametrize("i,old,new", [
    (0, "品貸料率一覧", "貸借取引残高"), (1, "当日品貸日数を乗じて", ""), (2, "全体", "ＥＴＦ"),
])
def test_other_preamble_is_refused(i, old, new) -> None:
    head = [line.replace(old, new) if j == i else line for j, line in enumerate(HEAD)]
    with pytest.raises(LendingFeesError, match="先頭 3 行"):
        parse(_file(head=head))


@pytest.mark.parametrize("old,new", [
    ("20261221,20261223,1419", "20261221,20261323,1419"),
    ("20261221,20261223,1419", "20261221,2026/12/23,1419"),
    (",1419,", ",141,"),
    (",1419,", ",14190,"),
    ("331000", "331000.5"),
    ("331000", "-331000"),
    ("331000", ""),
    ("8.00,0.15,1", "*****,0.15,1"),
    ("8.00,0.15,1", "8.00,,1"),
    ("8.00,0.15,1", "8.00,nan,1"),
    ("8.00,0.15,1", "8.00,-0.15,1"),
    ("8.00,0.15,1", "8.00,0.15,0"),
    ("8.00,0.15,1", "8.00,0.15,1.5"),
    ("8.00,0.15,1", "8.00,0.15,"),
    ("8.00,0.15,1", "8.00,0.15,*****"),
    ("8.00,0.15,1", "8.00,*****,1"),
    ("8.00,0.15,1,0.15,,", "8.00,*****,*****,0.15,,"),
    ("8.00,0.15,1,0.15,,", "8.00,0.15,1,0.15,満額,"),
    ("タマホーム,", "タマホーム,余分,"),
    (",1419,", ",1325,"),
])
def test_broken_values_are_refused(old, new) -> None:
    with pytest.raises(LendingFeesError):
        parse(_swap(old, new))


def test_two_application_dates_are_refused() -> None:
    with pytest.raises(LendingFeesError, match="申込日"):
        parse(_swap("20261221,20261223,1419", "20261222,20261223,1419"))


def test_unreadable_application_date_is_refused() -> None:
    with pytest.raises(LendingFeesError, match="貸借申込日"):
        parse(_file().replace(b"20261221", b"20261232"))


@pytest.mark.parametrize("data", [b"", b"<html>maintenance</html>", _file(filler=FILLER[1:]), _file(filler=[]),
                                  "品貸料率一覧".encode("utf-8"), _file()[:-40]])
def test_short_or_foreign_files_are_refused(data) -> None:
    with pytest.raises(LendingFeesError):
        parse(data)


def test_reader_tells_no_file_from_fully_lent(db) -> None:
    assert lending_fees_for(db, MON) is None
    ingest(db, TUE, _file)
    fees = lending_fees_for(db, MON)
    assert len(fees) == MIN_ROWS
    assert (fees["14190"], fees["13250"], fees["133A0"]) == (0.15, 0.0, 0.0)
    assert "72030" not in fees
    assert lending_fees_for(db, FRI) is None


def test_rerun_changes_nothing_and_a_correction_replaces_the_day(db, capsys) -> None:
    ingest(db, TUE, _file)
    first = lending_fees_for(db, MON)
    ingest(db, TUE, _file)
    assert lending_fees_for(db, MON) == first
    assert "入れ替え" not in capsys.readouterr().out
    ingest(db, TUE, lambda: _swap(REAL[2], REAL[2].replace("8.00,0.15,1", "8.00,0.20,1").replace(",1419,", ",1420,")))
    assert "と違う 2 銘柄を入れ替え" in capsys.readouterr().out
    assert lending_fees_for(db, MON) == {**{k: v for k, v in first.items() if k != "14190"}, "14200": 0.2}


@pytest.mark.parametrize("today,app_date,alerts", [
    (TUE, MON, 0),
    (TUE, FRI, 1),
    (WED, MON, 1),
    (date(2026, 12, 26), date(2026, 12, 24), 0),
    (date(2026, 12, 27), date(2026, 12, 24), 0),
    (date(2026, 12, 28), date(2026, 12, 25), 0),
    (date(2027, 1, 3), date(2026, 12, 29), 0),
    (date(2027, 1, 4), date(2026, 12, 30), 0),
    (date(2027, 1, 5), date(2026, 12, 30), 1),
])
def test_file_must_be_of_the_day_before_the_last_session(db, capsys, today, app_date, alerts) -> None:
    db.add_all(Topix(date=d, close=1.0) for d in (TUE, WED) if d < today)
    db.commit()
    ingest(db, today, lambda: _file(day=app_date))
    lines = _alerts(capsys)
    assert len(lines) == alerts
    assert all(f"file_app_date={app_date}" in line for line in lines)
    assert _stored(db) == {app_date: MIN_ROWS}


def test_day_skipped_while_the_batch_was_down_is_reported(db, capsys) -> None:
    ingest(db, MON, lambda: _file(day=FRI))
    ingest(db, WED, lambda: _file(day=TUE))
    lines = _alerts(capsys)
    assert len(lines) == 1
    assert f"missing app_date={MON} " in lines[0]


def test_first_night_reports_only_the_day_that_can_still_be_taken(db, capsys) -> None:
    ingest(db, TUE, _boom)
    lines = _alerts(capsys)
    assert len(lines) == 2
    assert f"missing app_date={MON} " in lines[1]


def test_rerun_of_a_day_before_the_first_stored_one_is_quiet(db, capsys) -> None:
    ingest(db, MON + timedelta(days=30), _file)
    capsys.readouterr()
    ingest(db, FRI, _file)
    assert _alerts(capsys) == []


def test_failure_keeps_the_stored_day_and_pages(db, capsys, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))

    def down() -> bytes:
        raise httpx.ConnectError("down")

    ingest(db, MON, lambda: _file(day=FRI))
    ingest(db, TUE, down)
    ingest(db, TUE, lambda: _file(filler=[]))
    lines = _alerts(capsys)
    assert [f"{ALERT} failed" in line for line in lines] == [True, False, True, False]
    assert f"missing app_date={MON} file_app_date=None" in lines[1]
    assert _stored(db) == {FRI: MIN_ROWS}
    ingest(db, TUE, _file)
    assert _alerts(capsys) == []
    assert _stored(db) == {FRI: MIN_ROWS, MON: MIN_ROWS}


def test_unreadable_file_is_kept_and_can_be_taken_in_later(db, capsys, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    changed = _file().replace("決済日".encode("cp932"), "受渡日".encode("cp932"))
    ingest(db, TUE, lambda: changed)
    kept = tmp_path / "lending_fees" / f"{TUE}.csv"
    assert kept.read_bytes() == changed
    assert str(kept) in _alerts(capsys)[0]
    kept.write_bytes(_file())
    ingest(db, TUE, kept.read_bytes)
    assert _stored(db) == {MON: MIN_ROWS}


def test_fetch_retries_then_gives_up() -> None:
    answers = [httpx.Response(503), httpx.Response(200, content=b"ok")]
    waits: list[float] = []
    assert fetch(httpx.MockTransport(lambda r: answers.pop(0)), waits.append) == b"ok"
    assert waits == [5]
    with pytest.raises(JsfError, match="404"):
        fetch(httpx.MockTransport(lambda r: httpx.Response(404)), waits.append)
    with pytest.raises(JsfError, match="リトライ上限"):
        fetch(httpx.MockTransport(lambda r: httpx.Response(500)), waits.append)


def _batch(monkeypatch, argv: list[str], get, run_daily) -> list[str]:
    order: list[str] = []

    def fetched() -> bytes:
        order.append("lending_fees")
        return get()

    def daily(db, day=None, **kwargs):
        order.append("run_daily")
        return run_daily()

    monkeypatch.setattr(run_batch.lending_fees, "ingest", partial(ingest, get=fetched))
    monkeypatch.setattr(run_batch.lending_stops, "ingest", lambda db, day: None)
    monkeypatch.setattr(run_batch.ingest, "run_daily", daily)
    monkeypatch.setattr(run_batch.analytics, "indicators_current", lambda db: True)
    monkeypatch.setattr(run_batch.market_index, "current", lambda db: True)
    monkeypatch.setattr(run_batch, "sync", lambda db, today: order.append("sync") or 0)
    monkeypatch.setattr(sys, "argv", ["run_batch.py", *argv])
    run_batch.main()
    return order


def test_nightly_batch_goes_on_when_the_fees_cannot_be_taken(db, monkeypatch, capsys) -> None:
    order = _batch(monkeypatch, ["--date", str(TUE)], _boom, lambda: 0)
    assert order == ["lending_fees", "run_daily", "sync"]
    out = capsys.readouterr().out
    assert f"{ALERT} failed RuntimeError: boom" in out
    assert out.rstrip().endswith("完了")


def test_fees_are_saved_even_when_the_rest_of_the_batch_fails(db, monkeypatch) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        _batch(monkeypatch, ["--date", str(TUE)], _file, _boom)
    assert _stored(db) == {MON: MIN_ROWS}


def test_evening_batch_does_not_take_the_fees(db, monkeypatch) -> None:
    assert _batch(monkeypatch, ["--date", str(TUE), "--prices-only"], _file, lambda: 0) == ["run_daily"]
