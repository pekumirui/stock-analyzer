from __future__ import annotations

import sys
from datetime import date, datetime, timedelta

import httpx
import pytest

from app import config
from app.db import SessionLocal, engine, init_db
from app.market.lending_stops import ALERT, COLUMNS, LendingStopsError, Stop, ingest, parse
from app.market.margin import GenbikiStop, genbiki_stops_for, latest_lending_stops_date
from app.models import LendingFee, LendingStop
from app.point_in_time import JST
from deploy.alert_patterns import should_page
from jobs.market import run_batch

WED, THU, FRI = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)
HEAD = [
    "貸借取引銘柄別制限措置等一覧",
    "本資料は情報提供を目的に作成した参考資料です。",
    "（注１）注意喚起は通知日、申込制限および申込停止は当初実施日を記載。",
    "（注２）制限措置等は、当該銘柄が上場するまたは取扱いのある全ての市場において実施されます。",
    ",".join(COLUMNS),
]
REAL = [
    ",140A,ｉＦｒｅｅＥＴＦ米国１０年国債先物インバ,申込停止,新規売り,2026/04/08,",
    ",1419,タマホーム,申込停止,新規売り・現引き,2026/12/24,",
    ",1674,ＷｉｓｄｏｍＴｒｅｅ　白金上場投資信託,申込停止,新規売り,2016/01/07,午後立会分より",
    "※,2489,（株）アドウェイズ,注意喚起,,2026/12/24,",
    ",4371,（株）コアコンセプト・テクノロジー,申込停止,新規売り・現引き,2026/12/04,午後立会分より",
    ",6072,（株）ＥＲＴＨ　Ｇｒｏｕｐ,申込停止,新規売り・現引き,2026/11/02,",
    ",6072,（株）ＥＲＴＨ　Ｇｒｏｕｐ,,最高料率10倍,2026/12/21,",
    "※,9218,（株）メンタルヘルステクノロジーズ,申込停止,新規売り・現引き,2026/12/25,",
]
TOTALS = ["注意喚起,1", "申込停止,6", "（うち新規売りのみ停止）,2"]


def _file(rows: list[str] = REAL, head: list[str] = HEAD, totals: list[str] = TOTALS) -> bytes:
    return ("\r\n".join([*head, *rows, *totals]) + "\r\n").encode("cp932")


def _swap(old: str, new: str) -> bytes:
    lines = [*HEAD, *REAL, *TOTALS]
    assert sum(old in line for line in lines) == 1
    return ("\r\n".join(line.replace(old, new) for line in lines) + "\r\n").encode("cp932")


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    with SessionLocal() as s:
        s.query(LendingStop).delete()
        s.query(LendingFee).delete()
        s.commit()
        yield s


def _stored(db, taken_on: date) -> dict[str, tuple[date, bool, bool]]:
    db.expire_all()
    rows = db.query(LendingStop).filter(LendingStop.taken_on == taken_on)
    return {r.code: (r.effective_on, r.blocks_genbiki, r.afternoon) for r in rows}


def _alerts(out: str) -> list[str]:
    lines = [line for line in out.splitlines() if ALERT in line]
    assert all(should_page("batch", f"2026-12-25 19:30:05 {line}") for line in lines)
    return lines


def test_only_stops_are_read_with_their_reach() -> None:
    assert parse(_file()) == [
        Stop("140A0", date(2026, 4, 8), False, False),
        Stop("14190", THU, True, False),
        Stop("16740", date(2016, 1, 7), False, True),
        Stop("43710", date(2026, 12, 4), True, True),
        Stop("60720", date(2026, 11, 2), True, False),
        Stop("92180", FRI, True, False),
    ]


BROKEN = {
    "注意喚起の件数が集計と違う": _swap("注意喚起,1", "注意喚起,2"),
    "申込停止の件数が集計と違う": _swap("申込停止,6", "申込停止,7"),
    "新規売りのみの件数が集計と違う": _swap("のみ停止）,2", "のみ停止）,1"),
    "集計が無い": _file(totals=[]),
    "途中の行が落ちた": _file(rows=REAL[1:]),
    "末尾が切れた": _file()[:-30],
    "見出しの名前が違う": _swap("後場停止", "後場"),
    "見出しの順が違う": _swap("実施措置,実施内容", "実施内容,実施措置"),
    "列が増えた": _swap("後場停止", "後場停止,備考"),
    "題が違う": _swap("銘柄別制限措置等一覧", "銘柄一覧"),
    "日付の意味の注が変わった": _swap("申込停止は当初実施日", "申込停止は変更日"),
    "知らない実施措置": _swap("（株）アドウェイズ,注意喚起", "（株）アドウェイズ,申込制限"),
    "知らない実施内容": _swap("タマホーム,申込停止,新規売り・現引き", "タマホーム,申込停止,現引き"),
    "措置と内容の組が違う": _swap("ウェイズ,注意喚起,", "ウェイズ,注意喚起,新規売り"),
    "知らない後場停止": _swap("2016/01/07,午後立会分より", "2016/01/07,午前立会分より"),
    "無い日付": _swap("2026/04/08", "2026/04/31"),
    "日付が空": _swap("2026/04/08", ""),
    "コードが短い": _swap(",140A,", ",140,"),
    "同じ銘柄が 2 行": _swap(",140A,", ",1674,"),
    "列が多い行": _swap("タマホーム", "タマ,ホーム"),
    "停止が 1 行も無い": _file(rows=[], totals=["注意喚起,0", "申込停止,0", "（うち新規売りのみ停止）,0"]),
    "cp932 でない": "貸借取引銘柄別制限措置等一覧".encode("utf-8"),
    "別のページ": b"<html>maintenance</html>",
    "空": b"",
}


@pytest.mark.parametrize("data", BROKEN.values(), ids=BROKEN.keys())
def test_file_in_another_shape_is_refused_and_kept(db, capsys, tmp_path, data) -> None:
    with pytest.raises(LendingStopsError):
        parse(data)
    ingest(db, FRI, lambda: data)
    kept = tmp_path / "lending_stops" / f"{FRI}.csv"
    assert kept.read_bytes() == data
    [line] = _alerts(capsys.readouterr().out)
    assert f"{ALERT} failed LendingStopsError" in line and str(kept) in line
    assert _stored(db, FRI) == {}


def test_kept_file_can_be_taken_in_later(db, tmp_path) -> None:
    ingest(db, FRI, lambda: _swap("後場停止", "後場"))
    kept = tmp_path / "lending_stops" / f"{FRI}.csv"
    kept.write_bytes(_file())
    ingest(db, FRI, kept.read_bytes)
    assert len(_stored(db, FRI)) == 6


def test_rerun_changes_nothing_and_a_later_file_replaces_only_that_day(db, capsys) -> None:
    ingest(db, THU, _file)
    ingest(db, FRI, _file)
    first = _stored(db, FRI)
    assert first["60720"] == (date(2026, 11, 2), True, False)
    ingest(db, FRI, _file)
    assert _stored(db, FRI) == first
    ingest(db, FRI, lambda: _file(rows=[r for r in REAL if "1419" not in r],
                                  totals=["注意喚起,1", "申込停止,5", "（うち新規売りのみ停止）,2"]))
    assert _stored(db, FRI) == {code: stop for code, stop in first.items() if code != "14190"}
    assert _stored(db, THU) == first
    ingest(db, FRI, lambda: b"")
    assert len(_stored(db, FRI)) == 5
    assert len(_alerts(capsys.readouterr().out)) == 1


def test_existing_database_gets_the_table_at_start(db) -> None:
    db.close()
    LendingStop.__table__.drop(engine)
    init_db(strict=True)
    ingest(db, FRI, _file)
    assert len(_stored(db, FRI)) == 6


def _put(db, taken_on: date, code: str, effective_on: date, blocks_genbiki: bool = True, afternoon: bool = False) -> None:
    db.add(LendingStop(taken_on=taken_on, code=code, effective_on=effective_on, blocks_genbiki=blocks_genbiki,
                       afternoon=afternoon))
    db.commit()


def test_no_earlier_list_is_not_read_as_no_stops(db) -> None:
    assert genbiki_stops_for(db, FRI) is None
    assert latest_lending_stops_date(db, FRI) is None
    _put(db, FRI, "14190", FRI)
    assert genbiki_stops_for(db, FRI) is None
    assert latest_lending_stops_date(db, FRI) is None


def test_list_without_genbiki_stops_is_not_read_as_no_list(db) -> None:
    _put(db, THU, "14190", THU, blocks_genbiki=False)
    assert genbiki_stops_for(db, FRI) == {}


def test_session_is_decided_by_the_newest_list_of_an_earlier_day(db) -> None:
    _put(db, WED, "43710", WED)
    _put(db, THU, "14190", WED, afternoon=True)
    _put(db, THU, "92180", FRI)
    _put(db, THU, "60720", FRI + timedelta(days=3))
    _put(db, THU, "16740", WED, blocks_genbiki=False)
    assert latest_lending_stops_date(db, FRI) == THU
    assert genbiki_stops_for(db, FRI) == {"14190": GenbikiStop(WED, True), "92180": GenbikiStop(FRI, False)}
    assert genbiki_stops_for(db, THU) == {"43710": GenbikiStop(WED, False)}


def test_stop_widened_during_the_day_works_from_the_next_session(db) -> None:
    _put(db, WED, "14190", WED, blocks_genbiki=False)
    _put(db, THU, "14190", WED)
    assert genbiki_stops_for(db, THU) == {}
    assert genbiki_stops_for(db, FRI) == {"14190": GenbikiStop(WED, False)}


def test_only_stops_that_began_that_day_are_added_from_its_own_list(db) -> None:
    _put(db, WED, "43710", WED)
    _put(db, THU, "14190", THU, afternoon=True)
    _put(db, THU, "60720", WED)
    _put(db, THU, "92180", FRI)
    _put(db, THU, "16740", THU, blocks_genbiki=False)
    assert genbiki_stops_for(db, THU) == {"43710": GenbikiStop(WED, False), "14190": GenbikiStop(THU, True)}


def _night(monkeypatch, answers: dict[str, httpx.Response], *argv: str, run_daily=lambda: 0) -> list[str]:
    order: list[str] = []

    def answer(_, request: httpx.Request) -> httpx.Response:
        order.append(str(request.url))
        return answers.get(str(request.url), httpx.Response(404))

    def daily(db, day=None, **kwargs):
        order.append("run_daily")
        return run_daily()

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", answer)
    monkeypatch.setattr(run_batch.ingest, "run_daily", daily)
    monkeypatch.setattr(run_batch.analytics, "indicators_current", lambda db: True)
    monkeypatch.setattr(run_batch.market_index, "current", lambda db: True)
    monkeypatch.setattr(run_batch, "sync", lambda db, today: order.append("sync") or 0)
    monkeypatch.setattr(sys, "argv", ["run_batch.py", "--date", "2026-12-22", *argv])
    run_batch.main()
    return order


NIGHT = [config.JSF_LENDING_FEES_URL, config.JSF_LENDING_STOPS_URL, "run_daily", "sync"]


def _today() -> date:
    return datetime.now(JST).date()


def test_night_takes_the_stops_on_the_real_day_even_when_the_fees_fail(db, monkeypatch, capsys) -> None:
    before = _today()
    assert _night(monkeypatch, {config.JSF_LENDING_STOPS_URL: httpx.Response(200, content=_file())}) == NIGHT
    out = capsys.readouterr().out
    assert "WARNING lending_fees failed" in out and not _alerts(out)
    [taken_on] = [d for (d,) in db.query(LendingStop.taken_on).distinct()]
    assert before <= taken_on <= _today()
    assert len(_stored(db, taken_on)) == 6


@pytest.mark.parametrize("answer", [
    httpx.Response(404),
    *(httpx.Response(200, content=BROKEN[why]) for why in ("申込停止の件数が集計と違う", "見出しの名前が違う", "知らない実施内容")),
], ids=["取れない", "件数", "見出し", "知らない値"])
def test_night_goes_on_when_the_stops_cannot_be_taken(db, monkeypatch, capsys, answer) -> None:
    assert _night(monkeypatch, {config.JSF_LENDING_STOPS_URL: answer}) == NIGHT
    out = capsys.readouterr().out
    assert len(_alerts(out)) == 1
    assert out.rstrip().endswith("完了")


def test_stops_stay_when_the_rest_of_the_night_fails(db, monkeypatch) -> None:
    def boom():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        _night(monkeypatch, {config.JSF_LENDING_STOPS_URL: httpx.Response(200, content=_file())}, run_daily=boom)
    assert db.query(LendingStop).count() == 6


def test_evening_batch_does_not_take_the_stops(db, monkeypatch) -> None:
    assert _night(monkeypatch, {}, "--prices-only") == ["run_daily"]
