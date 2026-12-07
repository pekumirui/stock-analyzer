from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from app.db import SessionLocal
from app.market import briefing_index as bi
from app.models import BriefingDocument, Stock
from jobs.market import briefing_index as job

JST = timezone(timedelta(hours=9))


def _build_pdf(pages_spec: list[dict]) -> bytes:
    objs: list[bytes] = [b"", b""]
    font_id = 3
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    img_id = 4
    objs.append(
        b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB "
        b"/BitsPerComponent 8 /Length 12 >>\nstream\n"
        + bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0])
        + b"\nendstream"
    )
    kids: list[bytes] = []
    for spec in pages_spec:
        parts: list[bytes] = []
        if spec.get("image_box"):
            x, y, w, h = spec["image_box"]
            parts.append(f"q {w} 0 0 {h} {x} {y} cm /Im1 Do Q".encode())
        for i in range(spec.get("paths", 0)):
            yy = 10 + (i % 50) * 5
            parts.append(f"10 {yy} m 100 {yy} l S".encode())
        lines = spec.get("lines") or []
        if lines:
            y = 480
            for line in lines:
                esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                parts.append(f"BT /F1 14 Tf 40 {y} Td ({esc}) Tj ET".encode())
                y -= 24
        stream = b"\n".join(parts)
        content_id = len(objs) + 1
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_id = len(objs) + 1
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 800 600] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> /XObject << /Im1 {img_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode()
        )
        kids.append(f"{page_id} 0 R".encode())
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(kids)
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % idx + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def _image_only_pdf(pages: int = 2) -> bytes:
    imgs = [Image.new("RGB", (400, 300), (240, 240, 250)) for _ in range(pages)]
    buf = io.BytesIO()
    imgs[0].save(buf, format="PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


def test_extract_pages_classifies_text_images_and_outlined() -> None:
    native_pdf = _build_pdf([
        {"lines": ["1", "FY2026 Q2 Presentation"]},
        {"lines": ["Order Backlog and Revenue", "Strong growth in AI semiconductor testing orders " * 5]},
        {"lines": ["FX Sensitivity Chart", "USD JPY rate impact on operating profit " * 5], "image_box": (50, 50, 500, 300)},
    ])
    pages, meta = bi.extract_pages(native_pdf)
    assert meta.pages == 3
    assert meta.text_status == bi.TEXT_STATUS_IMAGE_CHARTS
    assert meta.has_no_text is False
    assert pages[0].heading == "FY2026 Q2 Presentation"
    assert pages[0].page_kind == bi.PAGE_KIND_SHORT_DIVIDER
    assert pages[1].page_kind == bi.PAGE_KIND_TEXT_ONLY
    assert pages[2].page_kind == bi.PAGE_KIND_TEXT_WITH_IMAGE
    assert pages[2].has_large_image is True

    scan_pages, scan_meta = bi.extract_pages(_image_only_pdf(2))
    assert scan_meta.text_status == bi.TEXT_STATUS_ALL_IMAGE
    assert scan_meta.has_no_text is True
    assert all(p.no_text and p.page_kind == bi.PAGE_KIND_NO_TEXT for p in scan_pages)

    outlined_pdf = _build_pdf([{"paths": 80}, {"paths": 75}])
    _, out_meta = bi.extract_pages(outlined_pdf)
    assert out_meta.text_status == bi.TEXT_STATUS_ALL_OUTLINED
    assert out_meta.has_no_text is True

    partial_pdf = _build_pdf([
        {"lines": ["Summary Page", "Orders increased strongly across every business segment " * 4]},
        {"lines": ["Guidance Page", "Full year outlook revised upward with higher margin " * 4]},
        {"image_box": (0, 0, 800, 600)},
    ])
    _, part_meta = bi.extract_pages(partial_pdf)
    assert part_meta.text_status == bi.TEXT_STATUS_PARTIAL_NO_TEXT
    assert part_meta.has_no_text is True


def test_search_and_as_of_never_leak_future_documents(tmp_path: Path) -> None:
    engine = bi.open_engine(tmp_path / "briefings.db")
    old_doc = bi.SourceDocument("doc-old", "irbank", "68570", "2025-10-28 15:30:00", "2026年3月期 2Q説明資料", "6857/old.pdf", "local", "s1")
    mid_doc = bi.SourceDocument("doc-mid", "tdnet", "68570", "2026-01-28 15:30:00", "2026年3月期 3Q説明資料", "6857/mid.pdf", "local", "s2")
    new_doc = bi.SourceDocument("doc-new", "tdnet", "68570", "2026-04-28 15:31:00", "2026年3月期 通期説明資料", "6857/new.pdf", "local", "s3")
    other_doc = bi.SourceDocument("doc-iij", "tdnet", "37740", "2026-02-06 12:00:00", "IIJ 3Q説明資料", "3774/iij.pdf", "local", "s4")

    bi.store_document(
        engine,
        old_doc,
        [
            bi.ExtractedPage(1, "表紙", "2026年3月期 2Q決算説明会", 13, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False),
            bi.ExtractedPage(2, "受注と為替の動向", "受注が好調で為替は円安が追い風となった。ARR も伸びた。", 29, True, 0.4, 5, bi.PAGE_KIND_TITLE_WITH_IMAGE, False),
        ],
        bi.ExtractedMeta(2, 2, 0, 1, bi.TEXT_STATUS_IMAGE_CHARTS, False, None, None),
    )
    bi.store_document(
        engine,
        mid_doc,
        [
            bi.ExtractedPage(1, "受注見通し", "半導体テスタの受注見通しを上方修正。為替前提は150円。", 28, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False),
        ],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )
    bi.store_document(
        engine,
        new_doc,
        [
            bi.ExtractedPage(1, "来期受注計画", "来期の受注は過去最高を見込む。為替と ARR の詳細。", 25, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False),
        ],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )
    bi.store_document(
        engine,
        other_doc,
        [
            bi.ExtractedPage(1, "ストック収益と受注", "法人向けのストック収益とシステム構築の受注が伸長。", 25, False, 0.0, 0, bi.PAGE_KIND_SHORT_DIVIDER, False),
        ],
        bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None),
    )

    hits_2char = bi.search("受注", code="68570", engine=engine)
    assert [h.document_id for h in hits_2char] == ["doc-new", "doc-mid", "doc-old"]

    hits_and = bi.search("受注 為替", code="68570", engine=engine)
    assert [h.document_id for h in hits_and] == ["doc-new", "doc-mid", "doc-old"]

    hits_ci = bi.search("arr", code="68570", engine=engine)
    assert [h.document_id for h in hits_ci] == ["doc-new", "doc-old"]

    hits_trigram = bi.search("ストック", code="37740", engine=engine)
    assert [h.document_id for h in hits_trigram] == ["doc-iij"]

    before_new = bi.search("受注", code="68570", as_of="2026-04-28T15:30:59+09:00", engine=engine)
    assert [h.document_id for h in before_new] == ["doc-mid", "doc-old"]
    assert all(h.pubdate <= "2026-04-28 15:30:59" for h in before_new)

    exact_new = bi.search("受注", code="68570", as_of=datetime(2026, 4, 28, 6, 31, tzinfo=timezone.utc), engine=engine)
    assert [h.document_id for h in exact_new] == ["doc-new", "doc-mid", "doc-old"]

    date_only = bi.search("受注", as_of="2026-01-28", engine=engine)
    assert [h.document_id for h in date_only] == ["doc-old"]

    assert bi.get_document("doc-new", as_of="2026-04-28T15:30:00+09:00", engine=engine) is None
    assert bi.get_toc("doc-new", as_of="2026-04-28T15:30:00+09:00", engine=engine) == []
    assert bi.get_page("doc-new", 1, as_of="2026-04-28T15:30:00+09:00", engine=engine) is None
    assert [d.document_id for d in bi.list_documents(engine, code="68570", as_of="2026-01-28T15:30:00+09:00")] == ["doc-mid", "doc-old"]

    with pytest.raises(FileNotFoundError):
        bi.read_pdf("doc-new", as_of="2026-04-28T15:30:00+09:00", engine=engine)

    with pytest.raises(ValueError):
        bi.format_as_of(datetime(2026, 4, 28, 15, 30))


def test_reindex_replaces_fts_without_duplicates_and_renders_png(tmp_path: Path) -> None:
    engine = bi.open_engine(tmp_path / "briefings.db")
    pdf1 = _build_pdf([{"lines": ["Old Heading", "Alpha beta gamma revenue details"]}])
    pdf2 = _build_pdf([{"lines": ["New Heading", "Delta epsilon guidance details"]}])
    doc = bi.SourceDocument("doc-1", "tdnet", "68570", "2026-10-28 15:00:00", "説明資料", "6857/doc-1.pdf", "local", "h1")
    bi.index_document(engine, doc, pdf1)
    assert len(bi.search("Alpha", engine=engine)) == 1

    bi.index_document(engine, bi.SourceDocument(**{**doc.__dict__, "sha256": "h2"}), pdf2)
    assert bi.search("Alpha", engine=engine) == []
    assert len(bi.search("Delta", engine=engine)) == 1

    png = bi.render_page_png(pdf2, 1, dpi=96)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    with pytest.raises(IndexError):
        bi.render_page_png(pdf2, 2)
    with pytest.raises(ValueError):
        bi.render_page_png(pdf2, 0)


def test_job_indexes_incrementally_and_reports_stats(tmp_path: Path) -> None:
    briefing_root = tmp_path / "briefing"
    (briefing_root / "6857").mkdir(parents=True)
    pdf_ok = _build_pdf([
        {"lines": ["Q2 Earnings Highlights", "Order growth accelerated across semiconductor testers " * 4]},
        {"lines": ["FX Outlook", "Exchange rate sensitivity table and forecast"]},
    ])
    pdf_scan = _image_only_pdf(1)
    (briefing_root / "6857" / "ok.pdf").write_bytes(pdf_ok)
    (briefing_root / "6857" / "scan.pdf").write_bytes(pdf_scan)

    code = "68580"
    now = datetime(2026, 11, 1, 12, 0)
    db = SessionLocal()
    try:
        db.merge(Stock(code=code, name="テスト銘柄"))
        db.merge(BriefingDocument(
            source="tdnet", document_id="idx-ok", code=code, company_name="テスト銘柄",
            pubdate="2026-10-28 15:00:00", title="決算説明資料 2Q", rel_path="6857/ok.pdf",
            url="https://example.com/ok.pdf", sha256="sha-ok", size=len(pdf_ok), status="saved", saved_at=now,
        ))
        db.merge(BriefingDocument(
            source="irbank", document_id="idx-ok", code=code, company_name="テスト銘柄",
            pubdate="2026-10-28 15:00:00", title="決算説明資料 2Q", rel_path="6857/ok.pdf",
            url="https://example.com/irbank-ok.pdf", sha256="sha-ok", size=len(pdf_ok), status="saved", saved_at=now,
        ))
        db.merge(BriefingDocument(
            source="irbank", document_id="idx-scan", code=code, company_name="テスト銘柄",
            pubdate="2026-07-28 15:00:00", title="決算説明資料 1Q", rel_path="6857/scan.pdf",
            url=None, sha256="sha-scan", size=len(pdf_scan), status="saved", saved_at=now,
        ))
        db.merge(BriefingDocument(
            source="irbank", document_id="idx-missing", code=code, company_name="テスト銘柄",
            pubdate="2026-04-28 15:00:00", title="欠損ファイル", rel_path="6857/missing.pdf",
            url=None, sha256="sha-miss", size=1, status="saved", saved_at=now,
        ))
        db.commit()
    finally:
        db.close()

    index_path = tmp_path / "briefings.db"
    logs: list[str] = []
    args = job.parse_args(["--code", code, "--index", str(index_path), "--dry-run"])
    assert job.run(args, briefing_root=briefing_root, log=logs.append) == 0
    assert "pending=3" in logs[-1]

    logs.clear()
    args = job.parse_args(["--code", code, "--index", str(index_path), "--progress", "0"])
    assert job.run(args, briefing_root=briefing_root, log=logs.append) == 0
    assert any("indexed=2 failed=1 added_pages=3 added_no_text_docs=1" in line for line in logs)

    logs.clear()
    args2 = job.parse_args(["--code", code, "--index", str(index_path), "--progress", "0"])
    assert job.run(args2, briefing_root=briefing_root, log=logs.append) == 0
    assert any("indexed=0 failed=1" in line for line in logs)

    eng = bi.read_engine(index_path)
    st = bi.stats(eng)
    assert st["documents"] == 2
    assert st["pages"] == 3
    assert st["no_text_documents"] == 1
    assert bi.get_document("idx-ok", engine=eng).source == "tdnet"
    assert len(bi.search("semiconductor", code=code, engine=eng)) == 1
