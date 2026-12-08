from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.market.briefing_visible import FOUND_WINDOW, TANSHIN_WINDOW, choose, visible_at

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
