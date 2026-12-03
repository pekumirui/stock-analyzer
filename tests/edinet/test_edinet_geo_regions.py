from __future__ import annotations

import io
import zipfile

from sqlalchemy import delete

from app.db import SessionLocal
from app.edinet.geo_regions import backfill, store_geo
from app.edinet.xbrl import pending_documents, run
from app.models import XbrlFiling, XbrlGeoRegion, XbrlGeoStatus
from app.xbrl.geo_regions import read_geo
from jobs.edinet.geo_regions import main as geo_main
from tests.edinet.test_edinet_xbrl import FakeClient, _doc, _reset, _zip
from tests.xbrl.geo_fixture import JP_PPE, JP_REV, instance, para, table

MILLION = 1_000_000
REV_HTML = para("(1) 売上高", "(単位：百万円)") + table(["日本", "150"], ["米国", "50"], ["合計", "200"])
PPE_TEXT = para("(2) 有形固定資産", "本邦以外に所在している有形固定資産がないため、該当事項はありません。")
GEO = instance([(JP_REV, REV_HTML), (JP_PPE, PPE_TEXT)], facts={"NetSales": 200 * MILLION})


def _with_instance(payload: bytes, xbrl: str = GEO) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload)) as src, zipfile.ZipFile(buf, "w") as out:
        for name in src.namelist():
            out.writestr(name, src.read(name))
        out.writestr("XBRL/PublicDoc/jpcrp030000-asr-001_E02144-000_2026-03-31_01_2026-06-26.xbrl", xbrl)
    return buf.getvalue()


def _stored(db, filing_id: int) -> tuple[dict, list]:
    statuses = {s.metric: (s.status, s.total_yen, s.sales_yen)
                for s in db.query(XbrlGeoStatus).filter_by(filing_id=filing_id)}
    regions = [(r.metric, r.seq, r.region_label, r.value, r.is_domestic, r.is_total, r.in_sum)
               for r in db.query(XbrlGeoRegion).filter_by(filing_id=filing_id).order_by(XbrlGeoRegion.seq)]
    return statuses, regions


EXPECTED = (
    {"revenue": ("parsed", 200 * MILLION, 200 * MILLION), "ppe": ("omitted_domestic_90", None, None)},
    [
        ("revenue", 0, "日本", 150 * MILLION, True, False, True),
        ("revenue", 1, "米国", 50 * MILLION, False, False, True),
        ("revenue", 2, "合計", 200 * MILLION, None, True, False),
    ],
)


def _clear(db) -> None:
    db.execute(delete(XbrlGeoRegion))
    db.execute(delete(XbrlGeoStatus))
    _reset(db)


def test_annual_report_ingestion_stores_the_geographic_tables_and_semiannual_does_not():
    db = SessionLocal()
    try:
        _clear(db)
        db.add_all([_doc(1, "S100ANNU"), _doc(2, "S100HALF", doc_type_code="160",
                                              doc_description="半期報告書－第122期中(2025/04/01－2025/09/30)")])
        db.commit()
        payload = _with_instance(_zip())
        st = run(db, FakeClient({"S100ANNU": payload, "S100HALF": payload}), pending_documents(db))
        assert st["parsed"] == 2
        annual = db.query(XbrlFiling).filter_by(doc_id="S100ANNU").one()
        half = db.query(XbrlFiling).filter_by(doc_id="S100HALF").one()
        assert _stored(db, annual.id) == EXPECTED
        assert _stored(db, half.id) == ({}, [])

        st = run(db, FakeClient({"S100ANNU": payload}), pending_documents(db, reparse=True, doc_id="S100ANNU"))
        assert st["parsed"] == 1
        assert _stored(db, annual.id) == EXPECTED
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
        omitted = instance([(JP_REV, para("本邦の外部顧客への売上高が連結損益計算書の売上高の90%を超えるため、記載を省略しております。"))])
        store_geo(db, filing, read_geo(_with_instance(_zip(), omitted)))
        db.commit()
        statuses, regions = _stored(db, filing.id)
        assert {t: s[0] for t, s in statuses.items()} == {"revenue": "omitted_domestic_90", "ppe": "no_table"}
        assert regions == []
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
        assert _stored(db, filing.id) == (
            {"revenue": ("no_table", None, None), "ppe": ("no_table", None, None)}, [])
        folder = tmp_path / "120"
        folder.mkdir()
        (folder / "S100ANNU_type1.zip").write_bytes(_with_instance(_zip()))
        (folder / "S100OTHR_type1.zip").write_bytes(_with_instance(_zip()))
        mismatch = instance([(JP_REV, REV_HTML)], facts={"NetSales": 300 * MILLION})
        (folder / "S100NOPE_type1.zip").write_bytes(_with_instance(_zip(), mismatch))

        assert geo_main(["--zips", str(tmp_path), "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "zips=3 matched=1 dry_run=True" in out
        assert "revenue parsed 1" in out
        assert _stored(db, filing.id)[1] == []

        assert geo_main(["--zips", str(tmp_path), "--codes", "9999"]) == 0
        assert "matched=0" in capsys.readouterr().out
        db.expire_all()
        assert _stored(db, filing.id)[1] == []

        assert geo_main(["--zips", str(tmp_path), "--codes", "7203"]) == 0
        db.expire_all()
        assert _stored(db, filing.id) == EXPECTED

        (folder / "S100ANNU_type1.zip").write_bytes(_with_instance(_zip(), mismatch))
        report = backfill(db, tmp_path, dry_run=True)
        assert report.problems == [("S100ANNU", "revenue", "mismatch", report.problems[0][3])]
        assert "gap=-100000000" in report.problems[0][3]
    finally:
        db.close()
