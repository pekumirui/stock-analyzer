from __future__ import annotations

import gzip
from datetime import date, datetime, timedelta

from app.db import SessionLocal
from app.models import (
    EdinetDocument, MonthlyPublication, Stock, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling,
)
from app.point_in_time import JST

CODE = "61450"
NOW = datetime(2026, 12, 1, 12, 0)
RECENT = (datetime.now(JST) - timedelta(days=2)).replace(tzinfo=None, second=0, microsecond=0)
ORDER_NO = "20261211595498"
ZIP_NO = "20261111574390"
ZIP_EMPTY_NO = "20260806511313"
PDF_NO = "20260514535543"
REVISION_NO = "20260213559137"
OLD_ORDER_NO = "20240222541891"
OTHER_NO = "20261120500001"
MONTHLY_NO = "20261110500002"
FUTURE_NO = "20991231599999"
CODE_TITLE_NO = "20251110594885"


def _edinet(doc_id: str, type_code: str, at: datetime, description: str, seq: int, **status) -> EdinetDocument:
    flags = {"withdrawal_status": "0", "doc_info_edit_status": "0", "disclosure_status": "0", **status}
    return EdinetDocument(
        file_date=at.date(), seq_number=seq, doc_id=doc_id, code=CODE, doc_type_code=type_code, submit_datetime=at,
        doc_description=description, xbrl_flag=True, pdf_flag=True, attach_doc_flag=False, english_doc_flag=False,
        csv_flag=False, legal_status="1", fetched_at=NOW, **flags,
    )


def _seed() -> None:
    db = SessionLocal()
    if db.get(Stock, CODE) is not None:
        db.close()
        return
    db.add(Stock(code=CODE, name="ＮＩＴＴＯＫＵ"))
    for no, at, title, pdf_name, origin in (
        (ORDER_NO, RECENT, "大型受注に関するお知らせ（開示事項の経過）", f"1401{ORDER_NO}", "tdnet_list"),
        (ZIP_NO, datetime(2026, 11, 13, 15, 30), "2027年３月期 第２四半期（中間期）決算短信〔日本基準〕(連結)", None, "xbrl"),
        (PDF_NO, datetime(2026, 5, 15, 18, 0), "FYFinancialStatements_Consolidated_JP", None, "xbrl"),
        (REVISION_NO, datetime(2026, 2, 13, 15, 30), "EarnForecastRevision", None, "xbrl"),
        (OLD_ORDER_NO, datetime(2024, 3, 1, 15, 0), "株式会社アステクノスの株式取得（子会社化）に関するお知らせ", None, "corpus_timely"),
        (OTHER_NO, datetime(2026, 11, 20, 15, 0), "自己株式の取得状況に関するお知らせ", f"1401{OTHER_NO}", "tdnet_list"),
        (MONTHLY_NO, datetime(2026, 11, 10, 15, 0), "2026年10月度 月次受注状況", f"1401{MONTHLY_NO}", "tdnet_list"),
        (FUTURE_NO, datetime(2099, 12, 31, 15, 0), "2100年３月期 業績予想の修正に関するお知らせ", None, "tdnet_list"),
        (CODE_TITLE_NO, datetime(2025, 11, 14, 15, 30), "EarnForecastRevision", None, "xbrl"),
    ):
        db.add(TdnetDisclosure(disclosure_no=no, code=CODE, disclosed_at=at, title=title, pdf_name=pdf_name, origin=origin))
    with_docs = XbrlFiling(
        code=CODE, source="tdnet", doc_id=f"0812{ZIP_NO}", doc_type="quarterly", period_type="Q2",
        submitted_at=datetime(2026, 11, 13, 15, 30), title="2027年３月期 第２四半期（中間期）決算短信",
        raw_path="a.zip", parse_status="parsed", created_at=NOW,
    )
    no_docs = XbrlFiling(
        code=CODE, source="tdnet", doc_id=f"0812{ZIP_EMPTY_NO}", doc_type="quarterly", period_type="Q1",
        submitted_at=datetime(2026, 8, 7, 15, 30), title="2027年３月期 第１四半期決算短信",
        raw_path="b.zip", parse_status="parsed", created_at=NOW,
    )
    revision = XbrlFiling(
        code=CODE, source="tdnet", doc_id=f"0812{REVISION_NO}", doc_type="forecast_revision",
        submitted_at=datetime(2026, 2, 13, 15, 30), title="業績予想の修正に関するお知らせ",
        raw_path="c.zip", parse_status="parsed", created_at=NOW,
    )
    db.add_all([with_docs, no_docs, revision])
    db.flush()
    db.add(XbrlDocument(filing_id=with_docs.id, seq=0, part="summary", file_name="s.htm",
                        html_gz=gzip.compress(b"<p>s</p>"), bytes=8, sha256="0" * 64, created_at=NOW))
    for no, day, title in ((ZIP_EMPTY_NO, date(2026, 8, 7), "2027年３月期 第１四半期決算短信〔日本基準〕(連結)"),
                           (PDF_NO, date(2026, 5, 15), "2026年３月期 決算短信〔日本基準〕(連結)")):
        db.add(TdnetPdfDocument(disclosure_no=no, code=CODE, disclosed_date=day, disclosed_time="15:30:00", title=title,
                                status="ok", html_gz=gzip.compress(b"<p>pdf</p>"), bytes=10, sha256="ab" * 32, pages=3,
                                created_at=NOW))
    db.add_all([
        _edinet("S100YKQX", "120", datetime(2026, 6, 25, 14, 38), "有価証券報告書－第54期(2025/04/01－2026/03/31)", 1),
        _edinet("S100GONE", "180", datetime(2026, 6, 30, 9, 39), "臨時報告書", 2),
        _edinet("S100GONE", "180", datetime(2026, 6, 30, 9, 39), "臨時報告書", 3, withdrawal_status="2"),
        _edinet("S100CONF", "135", datetime(2026, 6, 25, 14, 41), "確認書", 4),
        _edinet("S100LATE", "120", datetime(2099, 6, 25, 14, 0), "有価証券報告書－第127期", 5),
    ])
    for month, day, basis in ((10, date(2026, 11, 10), "tdnet"), (9, date(2026, 10, 9), "ir_page")):
        db.add(MonthlyPublication(code=CODE, year=2026, month=month, published_on=day, basis=basis,
                                  confidence="exact", recorded_at=NOW))
    db.commit()
    db.close()


def _rows(c, **params) -> dict[str, dict]:
    r = c.get(f"/api/stock/{CODE}/filings", params=params)
    assert r.status_code == 200
    return {f["key"]: f for f in r.json()["filings"]}


def test_one_row_per_disclosure_with_the_original_attached(c) -> None:
    _seed()
    rows = _rows(c)
    zip_row = rows[f"t{ZIP_NO}"]
    assert (zip_row["category"], zip_row["label"]) == ("earnings", "決算")
    assert zip_row["doc_id"] == f"0812{ZIP_NO}"
    assert [d["part"] for d in zip_row["documents"]] == ["summary"]
    assert zip_row["documents"][0]["url"].startswith("/api/stock/filings/")
    assert zip_row["attribution"] is None
    pdf_only = rows[f"t{PDF_NO}"]
    assert pdf_only["title"] == "2026年３月期 決算短信〔日本基準〕(連結)"
    assert pdf_only["category"] == "earnings"
    assert pdf_only["documents"] == [{"seq": 0, "part": "pdf", "url": f"/api/stock/pdf/{PDF_NO}", "file_name": None, "pages": 3}]
    assert pdf_only["attribution"].startswith("IR BANK")
    zip_without_html = rows[f"t{ZIP_EMPTY_NO}"]
    assert zip_without_html["documents"][0]["part"] == "pdf"
    assert sum(1 for f in rows.values() if f["disclosure_no"] == ZIP_EMPTY_NO) == 1


def test_timely_edinet_and_monthly_rows_appear_with_their_category(c) -> None:
    _seed()
    rows = _rows(c)
    order = rows[f"t{ORDER_NO}"]
    assert (order["category"], order["label"]) == ("timely", "受注・契約")
    assert order["documents"] == []
    assert order["link"] == f"https://www.release.tdnet.info/inbs/1401{ORDER_NO}.pdf"
    old = rows[f"t{OLD_ORDER_NO}"]
    assert (old["category"], old["label"]) == ("timely", "M&A")
    assert old["link"] is None
    assert (rows[f"t{REVISION_NO}"]["category"], rows[f"t{REVISION_NO}"]["label"]) == ("revision", "修正")
    assert rows[f"t{OTHER_NO}"]["category"] == "other"
    assert rows[f"t{CODE_TITLE_NO}"]["title"] == "業績予想の修正（EarnForecastRevision）"
    assert rows[f"t{CODE_TITLE_NO}"]["category"] == "revision"
    assert rows[f"t{MONTHLY_NO}"]["category"] == "monthly"
    annual = rows["eS100YKQX"]
    assert (annual["source"], annual["category"], annual["label"]) == ("edinet", "edinet", "有報")
    assert annual["title"] == "有価証券報告書－第54期(2025/04/01－2026/03/31)"
    assert annual["link"] == "https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?S100YKQX,,"
    assert "eS100GONE" not in rows and "eS100CONF" not in rows
    assert rows["m2026-09"]["link"] == f"#monthly/{CODE}"
    assert rows["m2026-09"]["submitted_at"] == "2026-10-09"
    assert "m2026-10" not in rows
    order_of = [f["submitted_at"] for f in rows.values()]
    assert order_of == sorted(order_of, reverse=True)


def test_as_of_hides_rows_disclosed_later(c) -> None:
    _seed()
    assert f"t{FUTURE_NO}" in _rows(c) and "eS100LATE" in _rows(c)
    cut = _rows(c, as_of="2026-11-13T15:29")
    assert f"t{ZIP_NO}" not in cut and f"t{FUTURE_NO}" not in cut and "eS100LATE" not in cut
    assert f"t{MONTHLY_NO}" in cut and "eS100YKQX" in cut
    assert f"t{ZIP_NO}" in _rows(c, as_of="2026-11-13T15:30")
    assert set(_rows(c, as_of="2026-05-15")) == {f"t{REVISION_NO}", f"t{OLD_ORDER_NO}", f"t{CODE_TITLE_NO}"}
