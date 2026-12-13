from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.market.briefing_visible import (
    EXCEPTIONS, FOUND_WINDOW, TANSHIN_WINDOW, choose, far_floor, load_exceptions, visible_at,
)

TANSHIN = datetime(2026, 11, 10, 15, 30)
LATER = datetime(2027, 1, 20, 22, 25)


@pytest.mark.parametrize(
    ("case", "pubdate", "saved_at", "covers", "want", "rule"),
    [
        ("決算当日に毎時の取込で見つける", "2026-11-10 08:58:46", datetime(2026, 11, 10, 16, 5, 7, 123), [TANSHIN],
         "2026-11-10 16:05:07", "seen"),
        ("数日後に足された質疑応答を日曜に見つける", "2026-11-13 10:00:00", datetime(2026, 11, 15, 22, 25), [TANSHIN],
         "2026-11-15 22:25:00", "seen"),
        ("短信より前にリンクが出て、それを見つける", "2026-11-10 11:00:00", datetime(2026, 11, 10, 12, 0), [TANSHIN],
         "2026-11-10 12:00:00", "seen"),
        ("過去分の取込: 公開前に置かれた本体", "2026-11-10 11:49:21", LATER, [TANSHIN],
         "2026-11-10 15:30:00", "tanshin"),
        ("過去分の取込: 3 日前に置かれた資料", "2026-11-07 17:46:35", LATER, [TANSHIN],
         "2026-11-10 15:30:00", "tanshin"),
        ("過去分の取込: 3 日後に足された質疑応答", "2026-11-13 10:00:00", LATER, [TANSHIN],
         "2026-11-13 10:00:00", "file"),
        ("過去分の取込: 数週間後に置き直されたファイル", "2026-12-07 13:49:41", LATER, [TANSHIN],
         "2026-12-07 13:49:41", "file"),
        ("過去分の取込: 短信の 15 日後の訂正版", "2026-11-25 16:00:00", LATER, [TANSHIN],
         "2026-11-25 16:00:00", "file"),
        ("過去分の取込: 日付だけの資料は 23:59:59", "2026-11-10", LATER, [TANSHIN],
         "2026-11-10 23:59:59", "file"),
        ("過去分の取込: 0 時の資料も 23:59:59", "2026-11-10 00:00:00", LATER, [TANSHIN],
         "2026-11-10 23:59:59", "file"),
        ("過去分の取込: 短信が無い", "2026-11-10 11:49:21", LATER, [],
         "2026-11-10 11:49:21", "file"),
        ("過去分の取込: 近いほうの短信を使う", "2026-11-10 11:00:00", LATER,
         [datetime(2026, 8, 7, 15, 0), TANSHIN, datetime(2026, 11, 12, 15, 0)], "2026-11-10 15:30:00", "tanshin"),
        ("過去分の取込: 前後に同じ距離なら遅いほう", "2026-11-10 12:00:00", LATER,
         [datetime(2026, 11, 9, 12, 0), datetime(2026, 11, 11, 12, 0)], "2026-11-11 12:00:00", "tanshin"),
    ],
)
def test_visible_at(case: str, pubdate: str, saved_at: datetime, covers: list[datetime], want: str, rule: str) -> None:
    got, got_rule = choose(pubdate, saved_at, covers)
    assert (got.strftime("%Y-%m-%d %H:%M:%S"), got_rule) == (want, rule), case
    assert visible_at(pubdate, saved_at, covers) == want


def test_tanshin_window_edges() -> None:
    pubdate = "2026-11-10 11:00:00"
    evidence = datetime(2026, 11, 10, 11, 0)
    assert choose(pubdate, LATER, [evidence + TANSHIN_WINDOW])[1] == "tanshin"
    assert choose(pubdate, LATER, [evidence + TANSHIN_WINDOW + timedelta(seconds=1)])[1] == "file"
    assert choose(pubdate, LATER, [evidence - TANSHIN_WINDOW])[1] == "file"


def test_found_window_edges() -> None:
    assert choose("2026-11-10 11:00:00", TANSHIN + FOUND_WINDOW, [TANSHIN])[1] == "seen"
    assert choose("2026-11-10 11:00:00", TANSHIN + FOUND_WINDOW + timedelta(seconds=1), [TANSHIN])[1] == "tanshin"


def test_never_before_the_tanshin_unless_seen() -> None:
    for minutes in range(-14 * 24 * 60, 14 * 24 * 60, 37):
        pubdate = (TANSHIN + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
        at, rule = choose(pubdate, LATER, [TANSHIN])
        assert at >= TANSHIN, pubdate
        assert rule in ("tanshin", "file")


@pytest.fixture
def db_rows():
    from app.db import SessionLocal
    from app.models import BriefingDocument, EarningsEvent, TanshinCover

    db = SessionLocal()
    for model in (BriefingDocument, EarningsEvent, TanshinCover):
        db.query(model).delete()
    db.commit()
    yield db
    for model in (BriefingDocument, EarningsEvent, TanshinCover):
        db.query(model).delete()
    db.commit()
    db.close()


def _event(db, code: str, day: date, clock: str, first: bool) -> None:
    from app.models import EarningsEvent

    db.add(EarningsEvent(code=code, disclosed_date=day, disclosed_time=clock, is_first=first))


def test_tanshin_times_take_covers_and_first_tanshin_events(db_rows) -> None:
    from app.market.briefing_visible import tanshin_times
    from app.models import TanshinCover

    db_rows.add(TanshinCover(
        disclosure_no="a", code="63870", disclosed_at=datetime(2026, 12, 8, 15, 30), title="決算短信",
        source="xbrl_summary", has_material=False, checked_at=datetime(2026, 12, 8, 15, 31),
    ))
    _event(db_rows, "63870", date(2026, 12, 8), "15:30:00", True)
    _event(db_rows, "63870", date(2026, 9, 14), "15:30:00", True)
    _event(db_rows, "63870", date(2026, 10, 1), "15:00:00", False)
    _event(db_rows, "45020", date(2026, 10, 29), "15:30:00", True)
    db_rows.commit()
    assert tanshin_times(db_rows, "63870") == [datetime(2026, 9, 14, 15, 30), datetime(2026, 12, 8, 15, 30)]


def test_tool_fills_only_homepage_rows(db_rows) -> None:
    from app.db import engine
    from app.market.briefing_store import record_briefing
    from app.models import BriefingDocument
    from tools.briefing import visible_at as tool

    _event(db_rows, "45020", date(2026, 10, 29), "15:30:00", True)
    db_rows.commit()
    common = {"company_name": "x", "rel_path": "x.pdf", "url": None, "sha256": "x", "size": 1}
    db_rows.add(BriefingDocument(source="homepage", document_id="hp1", code="45020", pubdate="2026-10-29 11:26:22",
                                 title="決算説明資料", saved_at=datetime(2026, 11, 11, 20, 14), status="saved",
                                 **common))
    db_rows.commit()
    record_briefing(source="tdnet", document_id="td1", code="45020", pubdate="2026-10-29 15:30:00",
                    title="決算説明資料", saved_at=datetime(2026, 10, 29, 16, 0), **common)
    path = Path(engine.url.database)
    lines: list[str] = []
    [change] = tool.run(path, dry_run=True, log=lines.append, exceptions=frozenset({("gone", "2026-01-01 00:00:00")}))
    assert (change.old, change.new, change.rule) == ("2026-10-29 11:26:22", "2026-10-29 15:30:00", "tanshin")
    assert "exception_unmatched gone 2026-01-01 00:00:00" in lines
    assert lines[-4:] == [
        "visible_at dry_run: homepage=1 other_sources_untouched=1",
        "far_floor=0 excepted=0 exception_unmatched=1",
        "rule seen=0 tanshin=1 file=0",
        "shift earlier=0 same=0 later<=1h=0 later<=1d=1 later<=8d=0 later>8d=0",
    ]
    assert {r.document_id: r.visible_at for r in db_rows.query(BriefingDocument).all()} == {"hp1": None, "td1": None}
    tool.run(path, dry_run=False, log=lines.append, exceptions=frozenset())
    db_rows.expire_all()
    assert {r.document_id: r.visible_at for r in db_rows.query(BriefingDocument).all()} == {
        "hp1": "2026-10-29 15:30:00", "td1": None,
    }


def test_exception_drops_only_the_floor() -> None:
    assert choose("2026-01-19 14:10:38", LATER, [datetime(2026, 1, 29, 15, 30)], floor=False) == (
        datetime(2026, 1, 19, 14, 10, 38), "file",
    )
    assert choose("2026-01-19 14:10:38", datetime(2026, 1, 20, 9, 0), [datetime(2026, 1, 29, 15, 30)], floor=False)[1] == "seen"


def test_far_floor_is_more_than_a_day() -> None:
    at, rule = choose("2026-11-09 15:30:00", LATER, [TANSHIN])
    assert not far_floor("2026-11-09 15:30:00", at, rule)
    at, rule = choose("2026-11-09 15:29:59", LATER, [TANSHIN])
    assert far_floor("2026-11-09 15:29:59", at, rule)
    at, rule = choose("2026-11-09 15:29:59", datetime(2026, 11, 10, 16, 0), [TANSHIN])
    assert not far_floor("2026-11-09 15:29:59", at, rule)


def test_shipped_exceptions_load() -> None:
    got = load_exceptions(EXCEPTIONS)
    assert ("hp59c3d5d6e231a42f921439bc", "2026-01-19 14:10:38") in got
    assert len(got) == 3


@pytest.mark.parametrize(
    "item",
    [
        {"document_id": "hp1", "pubdate": "2026-01-19", "note": "x"},
        {"document_id": "hp1", "pubdate": "2026-01-19 14:10:38"},
        {"pubdate": "2026-01-19 14:10:38", "note": "x"},
    ],
)
def test_bad_exceptions_are_rejected(tmp_path: Path, item: dict) -> None:
    import json

    path = tmp_path / "x.json"
    path.write_text(json.dumps({"exceptions": [item]}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_exceptions(path)


@pytest.mark.parametrize(
    ("case", "listed", "file_at", "want"),
    [
        ("配信の時刻のあとに差し替えた訂正版", "2023-08-17 16:30:00", datetime(2023, 8, 28, 15, 39, 46), "2023-08-28 15:39:46"),
        ("配信の前に作ったファイル", "2023-08-17 16:30:00", datetime(2023, 8, 17, 9, 0), "2023-08-17 16:30:00"),
        ("日付だけの配信と同じ日のファイル", "2026-05-15 00:00:00", datetime(2026, 5, 15, 18, 0), "2026-05-15 00:00:00"),
        ("日付だけの配信の翌日のファイル", "2026-05-15 00:00:00", datetime(2026, 5, 16, 9, 0), "2026-05-16 09:00:00"),
        ("取った時刻より後の日時は読まない", "2023-08-17 16:30:00", datetime(2030, 1, 1), "2023-08-17 16:30:00"),
        ("日時の無いファイル", "2023-08-17 16:30:00", None, "2023-08-17 16:30:00"),
        ("配信の時刻が無い HTML のページ", "", datetime(2026, 11, 10, 11, 49, 21), "2026-11-10 11:49:21"),
        ("どちらも無い", "", None, ""),
    ],
)
def test_file_pubdate_takes_the_later_evidence(case: str, listed: str, file_at: datetime | None, want: str) -> None:
    from app.market.briefing_visible import file_pubdate

    assert file_pubdate(listed, file_at, LATER) == want, case


def test_file_pubdate_tool_moves_only_replaced_feed_files(db_rows, tmp_path: Path, monkeypatch) -> None:
    from app.db import engine
    from app.models import BriefingDocument
    from tools.briefing import file_pubdate as tool

    monkeypatch.setattr(tool, "pdf_date", lambda data: datetime.fromisoformat(data.decode()))
    common = {"company_name": "x", "url": None, "sha256": "x", "size": 1, "status": "saved"}
    rows = [
        ("homepage", "replaced", "2023-08-17 16:30:00", "2023-08-17 16:30:00", b"2023-08-28 15:39:46"),
        ("homepage", "same", "2023-08-17 16:30:00", "2023-08-17 16:30:00", b"2023-08-17 09:00:00"),
        ("tdnet", "td", "2023-08-17 16:30:00", None, b"2023-08-28 15:39:46"),
    ]
    for source, doc, pubdate, visible, body in rows:
        (tmp_path / f"{doc}.pdf").write_bytes(body)
        db_rows.add(BriefingDocument(source=source, document_id=doc, code="32960", pubdate=pubdate, visible_at=visible,
                                     title="決算説明資料", rel_path=f"{doc}.pdf",
                                     saved_at=datetime(2026, 12, 13, 13, 11, 50), **common))
    db_rows.commit()
    path = Path(engine.url.database)
    lines: list[str] = []
    [change] = tool.run(path, tmp_path, dry_run=True, log=lines.append)
    assert (change.document_id, change.new_pubdate, change.new_visible_at) == (
        "replaced", "2023-08-28 15:39:46", "2023-08-28 15:39:46",
    )
    assert lines[-2] == ("file_pubdate dry_run: homepage=2 unread=0 pubdate_changed=1 visible_moved=1 "
                         "exception_pubdate_changed=0")
    tool.run(path, tmp_path, dry_run=False, log=lines.append)
    db_rows.expire_all()
    got = {r.document_id: (r.pubdate, r.visible_at) for r in db_rows.query(BriefingDocument).all()}
    assert got == {
        "replaced": ("2023-08-28 15:39:46", "2023-08-28 15:39:46"),
        "same": ("2023-08-17 16:30:00", "2023-08-17 16:30:00"),
        "td": ("2023-08-17 16:30:00", None),
    }
    assert tool.run(path, tmp_path, dry_run=True, log=lines.append) == []
