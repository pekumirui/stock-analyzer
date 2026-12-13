from __future__ import annotations

import io
import os
import zipfile
from datetime import date, datetime
from html import escape
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.edinet.facilities import layout
from app.models import EdinetDocument, Stock

DATA = Path(__file__).resolve().parent / "testdata" / "facilities"
MAJOR = "MajorFacilitiesTextBlock"
PLAN = "PlannedAdditionsRetirementsEtcOfFacilitiesTextBlock"


def _html(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


def _zip(blocks: dict[str, str]) -> bytes:
    facts = "".join(
        f'<jpcrp_cor:{k} contextRef="FilingDateInstant">{escape(v)}</jpcrp_cor:{k}>' for k, v in blocks.items()
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
        'xmlns:jpcrp_cor="http://disclosure.edinet-fsa.go.jp/taxonomy/jpcrp/2025-11-01/jpcrp_cor">'
        f"{facts}</xbrli:xbrl>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("XBRL/PublicDoc/jpcrp030000-asr-001_E00001-000_2026-09-30_01_2026-12-11.xbrl", xml)
    return buf.getvalue()


def _doc(seq: int, doc_id: str, code: str, submitted: datetime, *, doc_type_code: str = "120",
         withdrawal: str = "0") -> EdinetDocument:
    return EdinetDocument(
        file_date=submitted.date(), seq_number=seq, doc_id=doc_id, code=code, doc_type_code=doc_type_code,
        period_end=date(2026, 9, 30),
        submit_datetime=submitted, withdrawal_status=withdrawal, doc_info_edit_status="0", disclosure_status="0",
        xbrl_flag=True, pdf_flag=True, attach_doc_flag=False, english_doc_flag=False, csv_flag=True,
        legal_status="1", fetched_at=submitted,
    )


def _put(doc_id: str, blocks: dict[str, str]) -> None:
    path = Path(os.environ["EDINET_ARCHIVE_DIR"]) / "120" / f"{doc_id}_type1.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_zip(blocks))


def _cell(text: str, colspan: int = 1, rowspan: int = 1) -> dict:
    return {"text": text, "colspan": colspan, "rowspan": rowspan}


@pytest.fixture(scope="module", autouse=True)
def _seeded() -> None:
    db = SessionLocal()
    try:
        db.add_all([
            Stock(code="62840", name="日精エー・エス・ビー機械"),
            Stock(code="36360", name="三菱総研"),
            Stock(code="40000", name="有報なし"),
            Stock(code="50000", name="手元なし"),
            _doc(1, "S100ZMZX", "62840", datetime(2026, 12, 11, 9, 0)),
            _doc(2, "S100OLD1", "62840", datetime(2025, 12, 12, 9, 0)),
            _doc(3, "S100GONE", "62840", datetime(2026, 12, 12, 9, 0), withdrawal="2"),
            _doc(4, "S100AMND", "62840", datetime(2026, 12, 13, 9, 0), doc_type_code="130"),
            _doc(5, "S100ZNAP", "36360", datetime(2026, 12, 11, 10, 30)),
            _doc(6, "S100NOZP", "50000", datetime(2026, 12, 11, 11, 0)),
        ])
        db.commit()
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _zips() -> None:
    _put("S100ZMZX", {MAJOR: _html("S100ZMZX_major.html"), PLAN: _html("S100ZMZX_plan.html")})
    _put("S100OLD1", {MAJOR: "<p>古い有報</p>", PLAN: "<p>古い有報</p>"})
    _put("S100GONE", {MAJOR: "<p>取り下げた有報</p>"})
    _put("S100ZNAP", {MAJOR: _html("S100ZNAP_major.html")})


def _section(body: dict, key: str) -> dict:
    return next(s for s in body["sections"] if s["key"] == key)


def test_latest_annual_report_keeps_the_filers_layout(c):
    r = c.get("/api/stock/6284/facilities")
    assert r.status_code == 200
    body = r.json()
    assert {k: body[k] for k in ("code", "status", "doc_id", "period_end", "submitted_at")} == {
        "code": "62840", "status": "ok", "doc_id": "S100ZMZX", "period_end": "2026-09-30",
        "submitted_at": "2026-12-11 09:00",
    }
    major = _section(body, "major")
    assert major["title"] == "主要な設備の状況"
    blocks = major["blocks"]
    assert [b["kind"] for b in blocks] == ["text", "text", "table", "text", "text", "text", "text"]
    assert [b["text"] for b in blocks if b["kind"] == "text"] == [
        "2026年9月30日現在における当社グループの主要な設備は次のとおりであります。",
        "（１）提出会社",
        "（注）１．帳簿価額の「その他」は、工具、器具及び備品、リース資産及び建設仮勘定であります。",
        "２．従業員数は、就業人員を記載しております。",
        "（２）国内子会社",
        "主要な設備として記載すべき事項はありません。",
    ]
    rows = blocks[2]["rows"]
    assert rows[0] == [
        _cell("事業所名\n（所在地）", rowspan=2), _cell("セグメント\nの名称", rowspan=2), _cell("設備の内容", rowspan=2),
        _cell("帳簿価額（百万円）", colspan=5), _cell("従業員数\n(外、平均臨\n時雇用者数)\n(人)", rowspan=2),
    ]
    assert rows[2] == [
        _cell("本社\n(長野県小諸市)"), _cell("東アジア"), _cell("開発・販売設備"), _cell("160"), _cell("10"),
        _cell("783\n(158)", rowspan=2), _cell("38"), _cell("1,803", rowspan=2), _cell("137\n(48)"),
    ]
    assert [c["text"] for c in rows[3]] == ["本社工場\n(長野県小諸市)", "東アジア", "生産設備", "389", "410", "11", "25\n(5)"]


def test_plan_section_keeps_spans_notes_and_none_lines(c):
    plan = _section(c.get("/api/stock/62840/facilities").json(), "plan")
    assert plan["title"] == "設備の新設、除却等の計画"
    blocks = plan["blocks"]
    rows = blocks[1]["rows"]
    assert [(x["text"], x["colspan"], x["rowspan"]) for x in rows[0]] == [
        ("会社名", 1, 2), ("事業所名\n（所在地）", 1, 2), ("設備の内容", 1, 2), ("投資予定金額", 2, 1),
        ("資金調達\n方法", 1, 2), ("着手及び完了予定年月", 2, 1), ("完成後の\n増加能力", 1, 2),
    ]
    assert [x["text"] for x in rows[2]] == [
        "ASB INTERNATIONAL\nPVT. LTD.", "インド第4工場\n(インドアンベルナス市)", "生産設備", "5,600", "－",
        "自己資金", "2027年9月期", "2028年9月期", "（注）1",
    ]
    assert [b.get("text") for b in blocks] == [
        "（１）重要な設備の新設", None, "（注）１．完成後の増加能力は、算定が困難なため記載しておりません。",
        "（２）重要な設備の除却等", "該当事項はありません。",
    ]


def test_value_and_area_on_separate_rows_stay_separate(c):
    body = c.get("/api/stock/36360/facilities").json()
    rows = _section(body, "major")["blocks"][2]["rows"]
    assert rows[0][-1] == _cell("2026年９月30日現在", colspan=4)
    assert rows[1][3] == _cell("帳簿価額", colspan=7)
    assert [x["text"] for x in rows[4]][:6] == [
        "本社\n（東京都\n千代田区）", "シンクタンク・コンサルティングサービス", "事務所及び設備", "700", "233", "－",
    ]
    assert rows[4][0]["rowspan"] == 2 and rows[4][5]["rowspan"] == 1
    assert rows[5] == [_cell("(－)"), _cell("(335)")]
    notes = [b["text"] for b in _section(body, "major")["blocks"] if b["kind"] == "text"]
    assert "４．従業員数の（　）は、臨時雇用者数を外書きしております。" in notes


def test_textblock_absent_from_instance_is_null(c):
    body = c.get("/api/stock/36360/facilities").json()
    assert _section(body, "plan")["blocks"] is None


def test_nothing_to_report_is_a_text_block():
    assert layout(_html("S100ZNIV_plan.html")) == [{"kind": "text", "text": "該当事項はありません。"}]


def test_zip_not_on_disk(c):
    body = c.get("/api/stock/50000/facilities").json()
    assert body == {
        "code": "50000", "status": "zip_missing", "doc_id": "S100NOZP", "period_end": "2026-09-30",
        "submitted_at": "2026-12-11 11:00", "sections": [],
    }


def test_no_annual_report(c):
    assert c.get("/api/stock/40000/facilities").json() == {
        "code": "40000", "status": "no_annual_report", "doc_id": None, "period_end": None,
        "submitted_at": None, "sections": [],
    }


def test_unknown_stock_is_404(c):
    r = c.get("/api/stock/9999/facilities")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"
