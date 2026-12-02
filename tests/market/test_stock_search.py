from __future__ import annotations

from datetime import datetime

import pytest

from app.db import SessionLocal
from app.models import EdinetFiler, Stock


@pytest.fixture(autouse=True, scope="module")
def _seed() -> None:
    db = SessionLocal()
    try:
        db.add_all([
            Stock(code="76850", name="ＢｕｙＳｅｌｌ　Ｔｅｃｈｎｏｌｏｇｉｅｓ", market="グロース",
                  product_category="011", edinet_code="E35116"),
            Stock(code="31160", name="トヨタ紡織", market="プライム", product_category="011"),
            Stock(code="72030", name="トヨタ自動車", market="プライム", product_category="011",
                  edinet_code="E02144"),
            Stock(code="10010", name="日本トヨタ販売", market="スタンダード", product_category="011"),
            Stock(code="10020", name="ニューバイセル", market="スタンダード", product_category="011"),
        ])
        db.add_all([
            EdinetFiler(edinet_code="E35116", filer_name="株式会社ＢｕｙＳｅｌｌ　Ｔｅｃｈｎｏｌｏｇｉｅｓ",
                        filer_name_en="BuySell Technologies Co.,Ltd.", filer_name_kana="カブシキガイシヤバイセルテクノロジーズ",
                        updated_at=datetime(2026, 12, 2)),
            EdinetFiler(edinet_code="E02144", filer_name="トヨタ自動車株式会社",
                        filer_name_en="TOYOTA MOTOR CORPORATION", filer_name_kana="トヨタジドウシャカブシキカイシャ",
                        updated_at=datetime(2026, 12, 2)),
        ])
        db.commit()
    finally:
        db.close()


def _codes(c, q: str) -> list[str]:
    return [x["code"] for x in c.get("/api/stocks/search", params={"q": q}).json()]


@pytest.mark.parametrize("q", ["バイセル", "ばいせる", "ﾊﾞｲｾﾙ", "buysell", "BuySell", "ＢｕｙＳｅｌｌ", "buy sell", "technologies"])
def test_reading_and_width_insensitive(c, q: str) -> None:
    assert _codes(c, q)[0] == "76850"


def test_prefix_hits_come_first(c) -> None:
    assert _codes(c, "トヨタ") == ["31160", "72030", "10010"]
    assert _codes(c, "バイセル") == ["76850", "10020"]
    assert _codes(c, "とよたじどうしや") == ["72030"]
    assert _codes(c, "かぶしきがいしゃ") == []
    assert _codes(c, "toyota") == ["72030"]
    assert _codes(c, "7685") == ["76850"]
    assert _codes(c, "  ") == []
