from __future__ import annotations

import zlib
from pathlib import Path

from app.market import briefing_index as bi

_GOOGLE_SLIDES_TOUNICODE = b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
1 begincodespacerange
<0000> <ffff>
endcodespacerange
2 beginbfchar
<0020> <52df>
<0021> <2ed1>
endbfchar
2 beginbfrange
<35df> <35e0> <969b>
<35ff> <3600> <96c6>
endbfrange
1 beginbfrange
<0010> <0011> <4eba>
endbfrange
endcmap
CMapName currentdict /CMap defineresource pop
end
end
"""


def _type0_pdf(
    codes: str, cmap: bytes = _GOOGLE_SLIDES_TOUNICODE, *, broken_checksum: bool = False, next_line: str = ""
) -> bytes:
    tounicode = zlib.compress(cmap)
    if broken_checksum:
        tounicode = tounicode[:-1] + bytes([tounicode[-1] ^ 0xFF])
    content = f"BT /F1 14 Tf 40 480 Td <{codes}> Tj ET".encode()
    if next_line:
        content += f" BT /F1 14 Tf 40 400 Td <{next_line}> Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 800 600] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 7 0 R >>"
        ),
        (
            b"<< /Type /Font /Subtype /Type0 /BaseFont /Dummy /Encoding /Identity-H "
            b"/DescendantFonts [5 0 R] /ToUnicode 6 0 R >>"
        ),
        (
            b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Dummy "
            b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /CIDToGIDMap /Identity >>"
        ),
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(tounicode) + tounicode + b"\nendstream",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for idx, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % idx + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_text_from_a_block_pdfium_drops_is_read_from_tounicode() -> None:
    pages, _meta = bi.extract_pages(_type0_pdf("0020 35ff 35e0 3600 0010 0021"))

    assert pages[0].text == "募集障雇人長"


def test_only_chars_pdfium_could_not_map_are_rewritten() -> None:
    cmap = _GOOGLE_SLIDES_TOUNICODE.replace(b"2 beginbfrange\n<35df>", b"3 beginbfrange\n<4eba> <4eba> <96c6>\n<35df>")

    pages, _meta = bi.extract_pages(_type0_pdf("4eba 0010", cmap))

    assert pages[0].text == "集人"


def test_line_breaks_pdfium_inserts_survive_a_dropped_block() -> None:
    cmap = _GOOGLE_SLIDES_TOUNICODE.replace(b"2 beginbfrange\n<35df>", b"3 beginbfrange\n<0009> <000d> <0028>\n<35df>")
    pdf = _type0_pdf("0020 35ff", cmap, next_line="0010 0021")

    assert bi.extract_pages(pdf)[0][0].text == "募集\n人長"


def test_unreadable_tounicode_leaves_pdfium_text_as_is() -> None:
    odd_hex = _GOOGLE_SLIDES_TOUNICODE.replace(b"<35ff> <3600> <96c6>", b"<35ff> <3600> <96c>")
    huge = _GOOGLE_SLIDES_TOUNICODE.replace(b"<35ff> <3600> <96c6>", b"<35ff> <ffffffff> <96c6>")

    assert bi.extract_pages(_type0_pdf("0020 0010", broken_checksum=True))[0][0].text == "募人"
    assert bi.extract_pages(_type0_pdf("0020 35e0", odd_hex))[0][0].text == "募障"
    assert bi.extract_pages(_type0_pdf("0020 35e0", huge))[0][0].text == "募障"


def test_garbled_words_are_searchable_and_radical_queries_match(tmp_path: Path) -> None:
    engine = bi.open_engine(tmp_path / "briefings.db")
    pdf = _type0_pdf("0020 35ff 0010 0021")
    doc = bi.SourceDocument("doc-g", "tdnet", "215A0", "2026-12-10 15:30:00", "説明資料", "215A/g.pdf", "local", "s1")
    bi.index_document(engine, doc, pdf)

    assert [h.page for h in bi.search("募集人", engine=engine)] == [1]
    assert [h.page for h in bi.search("⻑", engine=engine)] == [1]


def test_lookalike_middle_dots_and_slashes_are_searchable(tmp_path: Path) -> None:
    engine = bi.open_engine(tmp_path / "briefings.db")
    doc = bi.SourceDocument("doc-l", "tdnet", "215A0", "2026-12-10 15:30:00", "説明資料", "215A/l.pdf", "local", "s1")
    text = bi.norm_text("物流‧小売 FY26∕4 知見·ノウハウ 1⁄2 • 箇条書き")
    page = bi.ExtractedPage(1, "見出し", text, len(text), False, 0.0, 0, bi.PAGE_KIND_TEXT_ONLY, False)
    bi.store_document(engine, doc, [page], bi.ExtractedMeta(1, 1, 0, 0, bi.TEXT_STATUS_NATIVE, False, None, None))

    for query in ("物流・小売", "FY26/4", "知見・ノウハウ", "1/2", "物流‧小売"):
        assert [h.page for h in bi.search(query, engine=engine)] == [1], query
    assert "•" in text
