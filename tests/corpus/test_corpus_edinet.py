from __future__ import annotations

import io
import os
import zipfile
from datetime import date, datetime
from html import escape
from pathlib import Path

import pytest

from app import corpus
from app.corpus import JST, Source, edinet
from app.db import SessionLocal
from app.models import EdinetArchive, EdinetDocument
from jobs.corpus import edinet as job

RISK_TABLE = (
    "<table><tr><td>リスク</td><td>内容と対応</td></tr>"
    "<tr><td>人材</td><td>人手不足が続けば、店舗の営業時間を縮める可能性があります。採用と教育を強めています。</td></tr>"
    "<tr><td>売上高</td><td>1,234,567</td></tr></table>"
)
BLOCKS = {
    "DescriptionOfBusinessTextBlock": "<h3>３【事業の内容】</h3><p>当社は外食事業を営んでいます。</p>",
    "BusinessRisksTextBlock": "<p>（１）人材の確保</p>" + RISK_TABLE + "<p>(注) 金額は百万円未満を切り捨てています。</p>",
    "ResearchAndDevelopmentActivitiesNATextBlock": "<p>該当事項はありません。</p>",
    "NotesSegmentInformationEtcConsolidatedFinancialStatementsTextBlock": "<p>セグメント情報の注記。</p>",
    "DividendPolicyTextBlock": "<table><tr><td>1株配当</td><td>40円</td></tr></table>",
}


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
        zf.writestr("XBRL/PublicDoc/jpcrp030000-asr-001_E00001-000_2026-03-31_01_2026-06-20.xbrl", xml)
    return buf.getvalue()


ZIP = _zip(BLOCKS)


def _doc(seq: int, doc_id: str, code: str, *, doc_type_code: str = "120", withdrawal: str = "0",
         submitted: datetime | None = datetime(2026, 6, 20, 15, 30)) -> EdinetDocument:
    return EdinetDocument(
        file_date=date(2026, 6, 20 - seq), seq_number=seq, doc_id=doc_id, code=code, doc_type_code=doc_type_code,
        submit_datetime=submitted, withdrawal_status=withdrawal, doc_info_edit_status="0", disclosure_status="0",
        xbrl_flag=True, pdf_flag=True, attach_doc_flag=False, english_doc_flag=False, csv_flag=True,
        legal_status="1", fetched_at=datetime(2026, 6, 21),
    )


@pytest.fixture(scope="module", autouse=True)
def _seeded() -> None:
    db = SessionLocal()
    try:
        db.add_all([
            _doc(0, "S100LOCL", "11110"),
            _doc(1, "S100OFFS", "22220", submitted=datetime(2026, 6, 19, 9, 0)),
            _doc(2, "S100NONE", "33330"),
            _doc(3, "S100AMND", "44440", doc_type_code="130"),
            _doc(4, "S100GONE", "55550", withdrawal="2"),
            EdinetArchive(doc_id="S100OFFS", file_type=1, doc_type_code="120", rel_path="120/S100OFFS_type1.zip",
                          status="saved", bytes=len(ZIP), sha256="0" * 64, saved_at=datetime(2026, 6, 19)),
        ])
        db.commit()
    finally:
        db.close()


@pytest.fixture
def local_zip() -> None:
    path = Path(os.environ["EDINET_ARCHIVE_DIR"]) / "120" / "S100LOCL_type1.zip"
    path.parent.mkdir(parents=True)
    path.write_bytes(ZIP)


def test_extract_keeps_the_registered_prose_sections_and_prose_rows_of_tables() -> None:
    got = edinet.extract(ZIP, "S100LOCL")

    assert set(got) == {"DescriptionOfBusinessTextBlock", "BusinessRisksTextBlock"}
    assert got["DescriptionOfBusinessTextBlock"] == "３【事業の内容】\n当社は外食事業を営んでいます。"
    assert got["BusinessRisksTextBlock"] == (
        "（１）人材の確保\n人材 人手不足が続けば、店舗の営業時間を縮める可能性があります。採用と教育を強めています。"
    )


def _copy(fetched: list[str], content: bytes = ZIP):
    def copy(rels: list[str], dest: Path) -> None:
        for rel in rels:
            fetched.append(rel)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel).write_bytes(content)

    return copy


def test_job_reads_local_then_offsite_zips_and_reports_what_it_could_not_read(local_zip, tmp_path: Path, capsys) -> None:
    fetched: list[str] = []
    path = tmp_path / "corpus.db"

    rc = job.main(["--corpus", str(path)], copy=_copy(fetched))

    assert rc == 0 and fetched == ["120/S100OFFS_type1.zip"]
    out = capsys.readouterr().out
    assert "unavailable doc_id=S100NONE" in out
    assert "docs=2 sections=4 offsite=1 unavailable=1 failed=0" in out
    engine = corpus.read_engine(path)
    risks = corpus.latest(engine, Source.EDINET, "BusinessRisksTextBlock")
    assert [(e.doc_id, e.code, e.doc_type, e.extractor) for e in risks] == [
        ("S100LOCL", "11110", "annual", edinet.EXTRACTOR), ("S100OFFS", "22220", "annual", edinet.EXTRACTOR)]
    assert [e.available_at for e in risks] == [datetime(2026, 6, 20, 15, 30, tzinfo=JST), datetime(2026, 6, 19, 9, 0, tzinfo=JST)]
    assert [h.doc_id for h in corpus.search("人手不足", section="BusinessRisksTextBlock", engine=engine)] == ["S100LOCL", "S100OFFS"]

    fetched.clear()
    job.main(["--corpus", str(path)], copy=_copy(fetched))
    assert fetched == [] and corpus.sizes(engine) == {"sections": 4, "indexed": 4}


def test_doc_id_and_limit_pick_one_document(local_zip, tmp_path: Path) -> None:
    path = tmp_path / "corpus.db"
    job.main(["--corpus", str(path), "--doc-id", "S100OFFS"], copy=_copy([]))
    job.main(["--corpus", str(path), "--limit", "1", "--chunk", "1"], copy=_copy([]))

    assert corpus.extracted(corpus.read_engine(path), Source.EDINET, edinet.EXTRACTOR) == {"S100OFFS", "S100LOCL"}


def test_a_broken_zip_is_reported_and_tried_again_next_time(tmp_path: Path, capsys) -> None:
    path = tmp_path / "corpus.db"

    assert job.main(["--corpus", str(path), "--doc-id", "S100OFFS"], copy=_copy([], b"not a zip")) == 1

    assert "failed doc_id=S100OFFS" in capsys.readouterr().out
    assert corpus.extracted(corpus.read_engine(path), Source.EDINET, edinet.EXTRACTOR) == set()


def test_semiannual_160_is_extracted_as_semiannual_q2(tmp_path: Path) -> None:
    from sqlalchemy import delete, text

    db = SessionLocal()
    try:
        db.add(_doc(5, "S100SEMI", "68570", doc_type_code="160", submitted=datetime(2026, 11, 13, 11, 14)))
        db.commit()
    finally:
        db.close()
    try:
        semi_zip = _zip({
            "ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "<p>当中間期の業績分析。</p>",
            "BusinessRisksTextBlock": "<p>重要な変更はありません。</p>",
        })
        semi_path = Path(os.environ["EDINET_ARCHIVE_DIR"]) / "160" / "S100SEMI_type1.zip"
        semi_path.parent.mkdir(parents=True, exist_ok=True)
        semi_path.write_bytes(semi_zip)
        path = tmp_path / "corpus.db"
        rc = job.main(["--corpus", str(path), "--doc-id", "S100SEMI"], copy=_copy([]))
        assert rc == 0
        engine = corpus.read_engine(path)
        sections = corpus.document("S100SEMI", engine=engine)
        assert [(s.doc_type, s.section) for s in sections] == [
            ("semiannual", "BusinessRisksTextBlock"),
            ("semiannual", "ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock"),
        ]
        with engine.connect() as conn:
            period_type = conn.execute(text("SELECT period_type FROM documents WHERE doc_id = 'S100SEMI'")).scalar_one()
        assert period_type == "Q2"
    finally:
        db = SessionLocal()
        try:
            db.execute(delete(EdinetDocument).where(EdinetDocument.doc_id == "S100SEMI"))
            db.commit()
        finally:
            db.close()
