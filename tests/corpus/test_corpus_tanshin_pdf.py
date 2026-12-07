from __future__ import annotations

import gzip
import re
import unicodedata
from datetime import datetime
from pathlib import Path

import pytest

from app import corpus
from app.corpus import JST, Source, tanshin_pdf
from app.corpus.tanshin_sections import split
from app.db import SessionLocal
from app.models import TdnetPdfDocument, XbrlDocument, XbrlFiling
from jobs.corpus import tanshin_pdf as job

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "corpus" / "tanshin_pdf"
FORECAST = Path(__file__).resolve().parents[1] / "golden" / "tdnet_pdf" / "html" / "20211215452790.html.gz"


def _html(path: Path) -> str:
    return gzip.decompress(path.read_bytes()).decode("utf-8")


def _paragraphs(body: str) -> set[str]:
    lines = (re.sub(r"\s+", "", unicodedata.normalize("NFKC", ln)) for ln in body.split("\n"))
    return {ln for ln in lines if ln and not tanshin_pdf.TOC_ENTRY.search(ln)}


@pytest.mark.parametrize(("no", "zip_only", "pdf_only"), [
    ("20261013549981", set(), {"当第3四半期連結累計期間前第3四半期連結累計期間"}),
    ("20260928541171", {"1品種別製品生産実績(百万円)"}, {"当中間会計期間", "前年同期比"}),
])
def test_pdf_paragraphs_match_the_zip_paragraphs_of_the_same_disclosure(no: str, zip_only: set, pdf_only: set) -> None:
    zip_paras = _paragraphs((GOLDEN / f"{no}.zip.txt").read_text())
    pdf_paras = _paragraphs(tanshin_pdf.text(_html(GOLDEN / f"{no}.html.gz")))

    assert zip_paras - pdf_paras == zip_only
    assert pdf_paras - zip_paras == pdf_only


def test_svg1_text_starts_at_the_attachment_and_drops_furniture_and_tables() -> None:
    body = tanshin_pdf.text(_html(GOLDEN / "20260727500063.html.gz"))
    lines = body.split("\n")

    assert lines[:3] == ["○添付資料の目次", "１．経営成績等の概況", "（１）当四半期の経営成績の概況"]
    assert ("以上の結果、営業利益は前年同四半期比１億43百万円増の１億50百万円、経常利益は１億23百万円増の"
            "１億48百万円、四半期純利益は85百万円増の99百万円となりました。") in lines
    assert not any("重松製作所（7980）" in ln or "…" in ln or "上場会社名" in ln for ln in lines)
    assert not any(tanshin_pdf.NUMBERS.fullmatch(re.sub(r"\s+", "", ln)) for ln in lines)


def test_lines_indented_with_spaces_join_into_one_paragraph() -> None:
    lines = tanshin_pdf.text(_html(GOLDEN / "20260406599085.html.gz")).split("\n")

    assert lines[3].startswith("当第１四半期連結累計期間における当社グループの経営環境は、各国の政策動向や地政学リスクのさらなる高まりに")
    assert lines[3].endswith("継続的な需給環境のひっ迫などにより高水準で推移しました。")


def test_middle_dot_toc_is_dropped_and_a_line_starting_with_kanji_continues() -> None:
    lines = tanshin_pdf.text(_html(GOLDEN / "20220203579393.html.gz")).split("\n")

    assert not any("···" in ln for ln in lines)
    assert any(ln.endswith("資本剰余金が134,971百万円、自己株式が11,612百万円となっております。") for ln in lines)


@pytest.mark.parametrize(("no", "first"), [
    ("20260713592340", ["〇添付資料の目次", "１．当四半期決算に関する定性的情報", "（１）経営成績に関する説明"]),
    ("20250512541775", ["１．経営成績等の概況", "（１）当期の経営成績の概況"]),
])
def test_attachment_starts_at_the_toc_whatever_its_heading(no: str, first: list[str]) -> None:
    lines = tanshin_pdf.text(_html(GOLDEN / f"{no}.html.gz")).split("\n")

    assert lines[:len(first)] == first


def test_a_notice_without_an_attachment_gives_no_text() -> None:
    assert tanshin_pdf.text(_html(FORECAST)) == ""


SVG3 = "20261013549981"


def _seed() -> None:
    html = (GOLDEN / f"{SVG3}.html.gz").read_bytes()
    db = SessionLocal()
    try:
        for no, doc_type, status in [
            (SVG3, "quarterly", "ok"),
            ("20310101000002", "annual", "ok"),
            ("20310101000003", "forecast_revision", "ok"),
            ("20310101000004", "quarterly", "failed"),
        ]:
            db.add(XbrlFiling(
                code="22110", source="tdnet_pdf", doc_id=no, doc_type=doc_type, period_type="Q3",
                submitted_at=datetime(2026, 10, 26, 15, 30), title="短信", raw_path=f"tdnet_pdf:{no}",
                parse_status="parsed", created_at=datetime(2026, 10, 26),
            ))
            db.add(TdnetPdfDocument(
                disclosure_no=no, code="22110", status=status, html_gz=html if status == "ok" else None,
                created_at=datetime(2026, 10, 26),
            ))
        z = XbrlFiling(
            code="22110", source="tdnet", doc_id="081220310101000002", doc_type="annual", period_type="FY",
            submitted_at=datetime(2026, 10, 26, 15, 30), title="短信", raw_path="z.zip",
            parse_status="parsed", created_at=datetime(2026, 10, 26),
        )
        db.add(z)
        db.flush()
        db.add(XbrlDocument(filing_id=z.id, seq=1, part="qualitative", file_name="qualitative.htm",
                            html_gz=gzip.compress(b"<p>zip</p>"), bytes=10, sha256="0" * 64,
                            created_at=datetime(2026, 10, 26)))
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def _seeded() -> None:
    _seed()


def test_job_puts_tanshin_pdfs_beside_zip_sections_keyed_by_the_disclosure_no(tmp_path: Path, capsys) -> None:
    path = tmp_path / "corpus.db"

    assert job.main(["--corpus", str(path)]) == 0
    job.main(["--corpus", str(path)])

    engine = corpus.read_engine(path)
    (doc,) = corpus.latest_documents(engine, Source.TDNET)
    assert (doc.doc_id, doc.code, doc.doc_type) == (SVG3, "22110", "quarterly")
    assert doc.available_at == datetime(2026, 10, 26, 15, 30, tzinfo=JST)
    parts = split(tanshin_pdf.text(_html(GOLDEN / f"{SVG3}.html.gz")))
    entries = corpus.document(SVG3, engine=engine)
    assert [(e.section, e.extractor) for e in entries] == [(name, tanshin_pdf.EXTRACTOR) for name in parts]
    assert corpus.document_text(engine, doc) == "\n".join(parts.values())
    assert corpus.sizes(engine) == {"sections": len(parts), "indexed": len(parts)}
    out = capsys.readouterr().out
    assert f"docs=1 sections={len(parts)}" in out and "docs=0 sections=0" in out
