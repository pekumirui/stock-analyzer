from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import date, datetime
from itertools import product
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.holders import stock_holders
from app.models import DailyPrice, Stock, XbrlFiling, XbrlMajorShareholder, XbrlShareholderFiling

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))

import holder_tools

NOW = datetime(2026, 12, 25, 12)
ABSENT, UNREAD, READ, WITHDRAWN = "absent", "unread", "read", "withdrawn"
SLOTS = (
    ("annual", date(2025, 3, 31), False, datetime(2025, 6, 25, 15)),
    ("semiannual", date(2025, 9, 30), False, datetime(2025, 11, 14, 15)),
    ("annual", date(2025, 3, 31), True, datetime(2025, 12, 1, 15)),
    ("semiannual", date(2025, 9, 30), True, datetime(2026, 1, 15, 15)),
    ("annual", date(2026, 3, 31), False, datetime(2026, 6, 25, 15)),
)
FOUNDATION = "公益財団法人業務スーパージャパンドリーム財団"
TRUST = "日本マスタートラスト信託銀行株式会社（信託口）"


def _add(db, filing_id: int, code: str, doc_id: str, doc_type: str, period: date | None, submitted: datetime,
         rows: list[tuple[int, str, int | None, float | None]] | None, *, amendment: bool = False,
         period_type: str | None = None, withdrawn: bool = False, status: str = "parsed") -> None:
    db.add(XbrlFiling(
        id=filing_id, code=code, source="edinet", doc_id=doc_id, doc_type=doc_type,
        period_type=period_type or {"annual": "FY"}.get(doc_type, "Q2"), fiscal_year_end=period,
        submitted_at=submitted, is_amendment=amendment, raw_path=f"edinet:{doc_id}",
        parse_status=status, parsed_at=NOW, created_at=NOW,
    ))
    if rows is None:
        return
    db.add(XbrlShareholderFiling(
        filing_id=filing_id, code=code, doc_id=doc_id, as_of=period, basis="shares", is_amendment=amendment,
        original_doc_id=doc_id, is_latest=False, withdrawn=withdrawn, generated_at=NOW,
    ))
    for rank, name, shares, ratio in rows:
        db.add(XbrlMajorShareholder(filing_id=filing_id, rank=rank, basis="shares", name=name,
                                    shares_held=shares, shareholding_ratio=ratio))


@dataclass(frozen=True)
class Doc:
    doc_id: str
    point: tuple[date, datetime]
    state: str


@pytest.fixture(scope="module")
def cases() -> dict[str, list[Doc]]:
    out = {}
    db = SessionLocal()
    n = 0
    try:
        for k, states in enumerate(product((ABSENT, UNREAD, READ, WITHDRAWN), repeat=len(SLOTS))):
            code = f"{1000 + k}0"
            out[code] = docs = []
            for (doc_type, period, amendment, submitted), state in zip(SLOTS, states, strict=True):
                if state == ABSENT:
                    continue
                n += 1
                doc_id = f"T{n:07d}"
                _add(db, n, code, doc_id, doc_type, period, submitted,
                     None if state == UNREAD else [(1, doc_id, 100, 0.1)],
                     amendment=amendment, withdrawn=state == WITHDRAWN)
                docs.append(Doc(doc_id, (period, submitted), state))
        db.commit()
    finally:
        db.close()
    return out


def _newest(docs: list[Doc]) -> Doc | None:
    return max(docs, key=lambda d: d.point, default=None)


def _expected(docs: list[Doc]) -> dict | None:
    docs = [d for d in docs if d.state != WITHDRAWN]
    if not docs:
        return None
    latest = _newest([d for d in docs if d.state == READ])
    newer = {d.doc_id for d in docs if latest is None or d.point > latest.point}
    if latest is None:
        return {"latest": None, "newer": newer, "previous": None, "holders": [], "dropped": []}
    older = [d for d in docs if d.point[0] < latest.point[0]]
    before = [d for d in older if d.point[0] == _newest(older).point[0]]
    previous = _newest([d for d in before if d.state == READ]) or _newest(before)
    return {
        "latest": latest.doc_id, "newer": newer, "previous": previous.doc_id if previous else None,
        "holders": [latest.doc_id],
        "dropped": [previous.doc_id] if previous and previous.state == READ else [],
    }


def test_every_filing_sequence_shows_the_newest_point_and_names_what_is_missing(cases) -> None:
    assert len(cases) == 4 ** len(SLOTS)
    wrong = []
    db = SessionLocal()
    try:
        for code, docs in cases.items():
            got = stock_holders(db, code)["major_shareholders"]
            seen = got and {
                "latest": got["latest"] and got["latest"]["doc_id"],
                "newer": {f["doc_id"] for f in got["newer_unrecorded"]},
                "previous": got["previous"] and got["previous"]["doc_id"],
                "holders": [h["name"] for h in got["holders"]],
                "dropped": [h["name"] for h in got["dropped"]],
            }
            if seen != _expected(docs):
                wrong.append((docs, seen))
    finally:
        db.close()
    assert wrong == []


@pytest.fixture(scope="module")
def companies() -> None:
    db = SessionLocal()
    try:
        db.add_all(Stock(code=c, name=n) for c, n in (
            ("99010", "増減工業"), ("99020", "分割工業"), ("99030", "未収録工業"), ("99040", "失敗工業"),
            ("99050", "所有者別だけ工業"), ("99060", "表記ゆれ工業")))
        _add(db, 900_001, "99010", "S100XHUJ", "annual", date(2025, 10, 31), datetime(2026, 1, 28, 12), [
            (1, FOUNDATION, 70_400_000, 0.3172), (2, TRUST, 18_843_000, 0.0849), (3, "甲商事", 5_000_000, 0.0225),
            (4, "常任代理人銀行", 3_000_000, 0.0135), (5, "乙投資", 2_000_000, 0.0090)])
        _add(db, 900_002, "99010", "S100YB47", "semiannual", date(2026, 4, 30), datetime(2026, 6, 15, 15), [
            (1, FOUNDATION, 70_400_000, 0.3170), (2, TRUST, 25_246_000, 0.1137), (3, "丙ファンド", 4_000_000, 0.0180),
            (4, "常任代理人銀行", 3_100_000, 0.0140), (5, "常任代理人銀行", 2_100_000, None),
            *((n, f"株主{n}", 1_000, 0.0001) for n in range(6, 12))])
        _add(db, 900_003, "99010", "S100Q3Q3", "quarterly", date(2026, 7, 31), datetime(2026, 9, 14, 15), None,
             period_type="Q3")
        _add(db, 900_004, "99020", "S100SPL1", "annual", date(2026, 3, 31), datetime(2026, 6, 25, 15),
             [(1, "創業者", 1_000, 0.2)])
        _add(db, 900_005, "99020", "S100SPL2", "semiannual", date(2026, 9, 30), datetime(2026, 11, 13, 15),
             [(1, "創業者", 2_000, 0.2)])
        for day, factor in ((date(2025, 9, 29), 0.1), (date(2026, 3, 30), 0.5), (date(2026, 8, 3), 10.0)):
            db.add(DailyPrice(code="99020", date=day, close=100.0, adj_close=100.0, adj_factor=factor))
        _add(db, 900_006, "99030", "S100OLD1", "quarterly", date(2021, 9, 30), datetime(2021, 11, 12, 15),
             [(1, "旧株主", 1_000, 0.2)])
        _add(db, 900_007, "99030", "S100MISS", "annual", date(2026, 3, 31), datetime(2026, 6, 25, 15), None)
        _add(db, 900_008, "99030", "S100NEW1", "semiannual", date(2026, 9, 30), datetime(2026, 11, 13, 15),
             [(1, "新株主", 1_000, 0.2)])
        _add(db, 900_009, "99040", "S100OKOK", "annual", date(2026, 3, 31), datetime(2026, 6, 25, 15),
             [(1, "創業者", 1_000, 0.2)])
        _add(db, 900_010, "99040", "S100FAIL", "semiannual", None, datetime(2026, 11, 13, 15), None, status="failed")
        _add(db, 900_011, "99050", "S100CATE", "annual", date(2026, 3, 31), datetime(2026, 6, 25, 15), [])
        _add(db, 900_012, "99060", "S100WID1", "annual", date(2026, 3, 31), datetime(2026, 6, 25, 15), [
            (1, "沼田  博和", 1_000, 0.1), (2, "日本マスタートラスト信託銀行株式会社(信託口)", 1_500, 0.15),
            (3, "株式会社ベツ会社", 500, 0.05)])
        _add(db, 900_013, "99060", "S100WID2", "semiannual", date(2026, 9, 30), datetime(2026, 11, 13, 15), [
            (1, TRUST, 2_000, 0.2), (2, "沼田　博和", 1_000, 0.1), (3, "株式会社別会社", 500, 0.05)])
        db.commit()
    finally:
        db.close()


def _major_text(c, code: str) -> str:
    def get_json(path, params, _timeout):
        return c.get(path, params=params).raise_for_status().json()

    return holder_tools.tool_stock_holders(get_json, code).split("\n\n")[1]


def test_shows_top_ten_with_the_change_from_the_filing_before(c, companies) -> None:
    lines = _major_text(c, "99010").split("\n")
    assert lines[:2] == ["## 大株主上位 10 名（2026-04-30 時点）",
                         "出どころ: 2026-04-30 時点の半期報告書 S100YB47（2026-06-15 提出）"]
    assert lines[2].startswith("前回: 2025-10-31 時点の有価証券報告書 S100XHUJ（2026-01-28 提出）")
    assert lines[3:9] == [
        "順位\t名前\t株数\t割合%\t割合の差\t前回の順位\t前回の株数",
        f"1\t{FOUNDATION}\t70,400,000\t31.70\t-0.02\t1\t70,400,000",
        f"2\t{TRUST}\t25,246,000\t11.37\t+2.88\t2\t18,843,000",
        "3\t丙ファンド\t4,000,000\t1.80\t\t前回の上位に無い\t",
        "4\t常任代理人銀行\t3,100,000\t1.40\t\t同じ名前が複数あり比べない\t",
        "5\t常任代理人銀行\t2,100,000\t\t\t同じ名前が複数あり比べない\t",
    ]
    assert lines[13].startswith("10\t株主10\t")
    assert lines[14:] == ["前回の上位にいて今回いない: 甲商事（前回 3 位 2.25%）、乙投資（前回 5 位 0.90%）"]


def test_names_splits_near_or_between_the_two_points(c, companies) -> None:
    text = _major_text(c, "99020")
    assert "2026-03-30 権利落ち 1 株→2 株、2026-08-03 権利落ち 10 株→1 株" in text
    assert "2025-09-29" not in text
    assert "1\t創業者\t2,000\t20.00\t+0.00\t1\t1,000" in text


def test_does_not_compare_across_a_filing_whose_holders_are_missing(c, companies) -> None:
    text = _major_text(c, "99030")
    assert "増減は出せない。1 つ前の書類の大株主が未収録: 2026-03-31 時点の有価証券報告書 S100MISS（2026-06-25 提出）" in text
    assert "旧株主" not in text and "前回の上位に無い" not in text
    assert text.endswith("順位\t名前\t株数\t割合%\n1\t新株主\t1,000\t20.00")


def test_says_the_table_is_not_the_newest(c, companies) -> None:
    text = _major_text(c, "99040")
    assert "大株主上位 1 名（2026-03-31 時点）" in text
    assert "最新ではない。より新しい書類の大株主が未収録: 半期報告書 S100FAIL（2026-11-13 提出）" in text
    assert "増減は出せない。1 つ前の書類が無い" in text


def test_a_filing_with_only_the_owner_categories_has_no_major_shareholders(c, companies) -> None:
    assert _major_text(c, "99050") == (
        "## 大株主\n大株主は未収録: 2026-03-31 時点の有価証券報告書 S100CATE（2026-06-25 提出）")


def test_names_that_differ_only_in_width_and_spaces_are_the_same_holder(c, companies) -> None:
    text = _major_text(c, "99060")
    assert f"1\t{TRUST}\t2,000\t20.00\t+5.00\t2\t1,500" in text
    assert "2\t沼田　博和\t1,000\t10.00\t+0.00\t1\t1,000" in text
    assert "3\t株式会社別会社\t500\t5.00\t\t前回の上位に無い\t" in text
    assert text.endswith("前回の上位にいて今回いない: 株式会社ベツ会社（前回 3 位 5.00%）")
