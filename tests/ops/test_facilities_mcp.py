from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp"))

os.environ.setdefault("MCP_TOKEN", "test-token-for-ci-only")

import earnings_tools as et

from app.db import SessionLocal
from app.main import app
from app.models import Stock
from tests.edinet.test_edinet_facilities import MAJOR, PLAN, _doc, _html, _put


@pytest.fixture(scope="module", autouse=True)
def _seeded() -> None:
    db = SessionLocal()
    try:
        db.add_all([
            Stock(code="62840", name="日精エー・エス・ビー機械"),
            Stock(code="36360", name="三菱総研"),
            Stock(code="50000", name="手元なし"),
            Stock(code="40000", name="有報なし"),
            _doc(1, "S100ZMZX", "62840", datetime(2026, 12, 11, 15, 6)),
            _doc(2, "S100ZNAP", "36360", datetime(2026, 12, 11, 15, 17)),
            _doc(3, "S100NOZP", "50000", datetime(2026, 12, 11, 17, 0)),
        ])
        db.commit()
    finally:
        db.close()


@pytest.fixture
def get_json():
    _put("S100ZMZX", {MAJOR: _html("S100ZMZX_major.html"), PLAN: _html("S100ZMZX_plan.html")})
    _put("S100ZNAP", {MAJOR: _html("S100ZNAP_major.html")})
    client = TestClient(app)

    def get(path, params, timeout):
        r = client.get(path, params=params)
        r.raise_for_status()
        return r.json()
    return get


def test_tables_are_tsv_with_spanned_cells_left_blank(get_json) -> None:
    lines = et.tool_facilities({}, get_json, "62840").splitlines()
    assert lines[0] == "6284 有報 S100ZMZX 期末 2026-09-30 提出 2026-12-11 15:06"
    assert lines[2:5] == [
        "## 主要な設備の状況",
        "2026年9月30日現在における当社グループの主要な設備は次のとおりであります。",
        "（１）提出会社",
    ]
    assert lines[5].split("\t") == [
        "事業所名 （所在地）", "セグメント の名称", "設備の内容", "帳簿価額（百万円）", "", "", "", "",
        "従業員数 (外、平均臨 時雇用者数) (人)",
    ]
    assert lines[6].split("\t") == ["", "", "", "建物及び 構築物", "機械装置 及び運搬具", "土地 (面積千㎡)", "その他", "合計", ""]
    assert lines[7].split("\t") == [
        "本社 (長野県小諸市)", "東アジア", "開発・販売設備", "160", "10", "783 (158)", "38", "1,803", "137 (48)",
    ]
    assert lines[8].split("\t") == ["本社工場 (長野県小諸市)", "東アジア", "生産設備", "389", "410", "", "11", "", "25 (5)"]
    plan = lines.index("## 設備の新設、除却等の計画")
    assert lines[plan + 1] == "（１）重要な設備の新設"
    assert lines[plan + 4].split("\t")[3:5] == ["5,600", "－"]
    assert lines[-1] == "該当事項はありません。"


def test_missing_section_and_states(get_json) -> None:
    text = et.tool_facilities({}, get_json, "36360")
    assert text.endswith("## 設備の新設、除却等の計画\n（この有報に TextBlock が無い）")
    assert "(－)\t(335)" not in text
    assert "\t\t\t\t\t(－)\t\t\t\t\t(335)" in text
    assert et.tool_facilities({}, get_json, "50000") == (
        "5000 有報 S100NOZP 期末 2026-09-30 提出 2026-12-11 17:00: ZIP が手元に無い（取りに行かない）")
    assert et.tool_facilities({}, get_json, "40000") == "4000: 有報（XBRL つき）が無い"
