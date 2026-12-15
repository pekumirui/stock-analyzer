from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

from sqlalchemy import delete

from app.db import SessionLocal
from app.edinet.major_customers import backfill, store_customers
from app.edinet.xbrl import pending_documents, retract, run
from app.models import XbrlFiling, XbrlMajorCustomer, XbrlMajorCustomerStatus
from app.xbrl.major_customers import read_customers
from jobs.edinet.major_customers import main as customers_main
from tests.edinet.test_edinet_xbrl import FakeClient, _doc, _reset, _zip
from tests.xbrl.customer_fixture import CURRENT, JP_CUSTOMERS, instance, para, table

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))
from alert_patterns import should_page

MILLION = 1_000_000
HTML = para("(単位：百万円)") + table(["顧客の名称又は氏名", "売上高", "関連するセグメント名"],
                                    ["Apple Inc.", "50", "電子部品"], ["株式会社 東芝", "30", "電子部品"])
CUSTOMERS = instance([(JP_CUSTOMERS, HTML, CURRENT)], [("NetSales", 200 * MILLION, CURRENT)])
EXPECTED = (
    ("parsed", MILLION, False, 200 * MILLION),
    [(0, "Apple Inc.", "電子部品", 50 * MILLION), (1, "株式会社 東芝", "電子部品", 30 * MILLION)],
)


def _with_instance(payload: bytes, xbrl: str = CUSTOMERS) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload)) as src, zipfile.ZipFile(buf, "w") as out:
        for name in src.namelist():
            out.writestr(name, src.read(name))
        out.writestr("XBRL/PublicDoc/jpcrp030000-asr-001_E02144-000_2026-03-31_01_2026-06-26.xbrl", xbrl)
    return buf.getvalue()


def _stored(db, filing_id: int) -> tuple[tuple | None, list]:
    status = db.query(XbrlMajorCustomerStatus).filter_by(filing_id=filing_id).one_or_none()
    rows = [(r.seq, r.name, r.segment, r.value)
            for r in db.query(XbrlMajorCustomer).filter_by(filing_id=filing_id).order_by(XbrlMajorCustomer.seq)]
    head = (status.status, status.unit_yen, status.unit_guessed, status.sales_yen) if status else None
    return head, rows


def _clear(db) -> None:
    db.execute(delete(XbrlMajorCustomer))
    db.execute(delete(XbrlMajorCustomerStatus))
    _reset(db)


def test_annual_report_ingestion_stores_customers_and_semiannual_does_not():
    db = SessionLocal()
    try:
        _clear(db)
        db.add_all([_doc(1, "S100ANNU"), _doc(2, "S100HALF", doc_type_code="160",
                                              doc_description="半期報告書－第122期中(2025/04/01－2025/09/30)")])
        db.commit()
        payload = _with_instance(_zip())
        assert run(db, FakeClient({"S100ANNU": payload, "S100HALF": payload}), pending_documents(db))["parsed"] == 2
        annual = db.query(XbrlFiling).filter_by(doc_id="S100ANNU").one()
        half = db.query(XbrlFiling).filter_by(doc_id="S100HALF").one()
        assert _stored(db, annual.id) == EXPECTED
        assert _stored(db, half.id) == (None, [])

        run(db, FakeClient({"S100ANNU": payload}), pending_documents(db, reparse=True, doc_id="S100ANNU"))
        assert _stored(db, annual.id) == EXPECTED

        retract(db, annual)
        assert _stored(db, annual.id) == (None, [])
    finally:
        db.close()


def test_unreadable_customers_in_the_hourly_ingestion_page_the_batch_alert(capsys):
    db = SessionLocal()
    try:
        _clear(db)
        db.add_all([_doc(1, "S100ANNU"), _doc(2, "S100DOLR")])
        db.commit()
        dollars = instance([(JP_CUSTOMERS, para("(単位：千米ドル)") + table(["顧客の名称又は氏名", "売上高"], ["Acme", "5,000"]),
                             CURRENT)], [("NetSales", 200 * MILLION, CURRENT)])
        client = FakeClient({"S100ANNU": _with_instance(_zip()), "S100DOLR": _with_instance(_zip(), dollars)})
        assert run(db, client, pending_documents(db))["parsed"] == 2
        lines = {line.split("doc_id=")[1][:8]: line for line in capsys.readouterr().out.splitlines()
                 if line.startswith("edinet xbrl parsed")}
        assert "customers=failed" in lines["S100DOLR"]
        assert should_page("batch", f"2026-12-15 10:50:23 {lines['S100DOLR']}")
        assert not should_page("batch", f"2026-12-15 10:50:23 {lines['S100ANNU']}")
    finally:
        db.close()


def test_rerun_replaces_the_previous_result_for_the_filing():
    db = SessionLocal()
    try:
        _clear(db)
        db.add(_doc(1, "S100ANNU"))
        db.commit()
        run(db, FakeClient({"S100ANNU": _with_instance(_zip())}), pending_documents(db))
        filing = db.query(XbrlFiling).filter_by(doc_id="S100ANNU").one()
        none = instance([(JP_CUSTOMERS, para("該当事項はありません。"), CURRENT)])
        store_customers(db, filing, read_customers(_with_instance(_zip(), none)))
        db.commit()
        assert _stored(db, filing.id) == (("none", None, False, None), [])
        store_customers(db, filing, read_customers(_with_instance(_zip())))
        store_customers(db, filing, read_customers(_with_instance(_zip())))
        db.commit()
        assert _stored(db, filing.id) == EXPECTED
    finally:
        db.close()


def test_backfill_matches_zips_to_annual_filings_by_doc_id(tmp_path, capsys):
    db = SessionLocal()
    try:
        _clear(db)
        db.add(_doc(1, "S100ANNU"))
        db.commit()
        run(db, FakeClient({"S100ANNU": _zip()}), pending_documents(db))
        filing = db.query(XbrlFiling).filter_by(doc_id="S100ANNU").one()
        assert _stored(db, filing.id) == (("no_table", None, False, None), [])
        folder = tmp_path / "120"
        folder.mkdir()
        (folder / "S100ANNU_type1.zip").write_bytes(_with_instance(_zip()))
        (folder / "S100OTHR_type1.zip").write_bytes(_with_instance(_zip()))

        assert customers_main(["--zips", str(tmp_path), "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "zips=2 matched=1 rows=2 dry_run=True" in out
        assert "  parsed 1" in out
        assert _stored(db, filing.id)[0][0] == "no_table"

        assert customers_main(["--zips", str(tmp_path), "--codes", "9999"]) == 0
        assert "matched=0" in capsys.readouterr().out

        for _ in range(2):
            assert customers_main(["--zips", str(tmp_path), "--codes", "7203"]) == 0
            db.expire_all()
            assert _stored(db, filing.id) == EXPECTED

        over = instance([(JP_CUSTOMERS, HTML, CURRENT)], [("NetSales", 40 * MILLION, CURRENT)])
        (folder / "S100ANNU_type1.zip").write_bytes(_with_instance(_zip(), over))
        report = backfill(db, tmp_path)
        assert report.problems == [("S100ANNU", "mismatch", f"Apple Inc.={50 * MILLION} sales={40 * MILLION}")]
        db.expire_all()
        assert _stored(db, filing.id) == (("mismatch", MILLION, False, 40 * MILLION), [])

        prose = instance([(JP_CUSTOMERS, para("３．主要な顧客ごとの情報", "当社はA社に製品を販売しております。"), CURRENT)])
        (folder / "S100ANNU_type1.zip").write_bytes(_with_instance(_zip(), prose))
        assert customers_main(["--zips", str(tmp_path), "--dry-run"]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert "  doc_id=S100ANNU status=failed reason=text_only:３．主要な顧客ごとの情報当社はA社に製品を販売しております。" in lines
        assert [line for line in lines if should_page("batch", f"2026-12-14 19:30:12 {line}")] == []
    finally:
        db.close()
