from __future__ import annotations

from app.market import briefing_index as bi

_BODY = [("Body text line one about results", 10, 40, 300), ("Body text line two about costs", 10, 40, 280)] * 3


def _pdf(pages: list[dict], outline: list[tuple[str, int]] | None = None) -> bytes:
    objs: list[bytes] = [b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids: list[int] = []
    for spec in pages:
        parts = []
        for text, size, x, y in spec["texts"]:
            esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            matrix = f"0 1 -1 0 {x} {y}" if spec.get("rotate") else f"1 0 0 1 {x} {y}"
            parts.append(f"BT /F1 {size} Tf {matrix} Tm ({esc}) Tj ET")
        stream = "\n".join(parts).encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        box = "0 0 450 800" if spec.get("rotate") else "0 0 800 450"
        rotate = " /Rotate 90" if spec.get("rotate") else ""
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [{box}]{rotate} "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs)} 0 R >>".encode()
        )
        kids.append(len(objs))
    root = "<< /Type /Catalog /Pages 2 0 R"
    if outline:
        first = len(objs) + 2
        items = []
        for i, (title, page) in enumerate(outline):
            me = first + i
            links = (f" /Prev {me - 1} 0 R" if i else "") + (f" /Next {me + 1} 0 R" if i < len(outline) - 1 else "")
            hexed = (b"\xfe\xff" + title.encode("utf-16-be")).hex()
            target = f"{kids[page]} 0 R" if page < len(kids) else str(page)
            items.append(
                f"<< /Title <{hexed}> /Parent {first - 1} 0 R /Dest [{target} /Fit]{links} >>".encode()
            )
        objs.append(f"<< /Type /Outlines /First {first} 0 R /Last {first + len(items) - 1} 0 R /Count {len(items)} >>".encode())
        objs.extend(items)
        root += f" /Outlines {first - 1} 0 R"
    objs[0] = (root + " >>").encode()
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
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


def _headings(pages: list[dict], outline: list[tuple[str, int]] | None = None) -> list[str]:
    extracted, _meta = bi.extract_pages(_pdf(pages, outline))
    return [p.heading for p in extracted]


def test_title_at_the_top_wins_over_chart_labels_and_copyright_drawn_first() -> None:
    page = {"texts": [
        ("2-4 Q3", 12, 100, 120), ("21,986", 12, 300, 150), ("Copyright 2026 Timee Inc.", 6, 40, 20),
        *_BODY, ("Consolidated Results (Costs)", 22, 40, 410),
    ]}

    assert _headings([page]) == ["Consolidated Results (Costs)"]


def test_small_breadcrumb_above_a_larger_title_gives_way() -> None:
    page = {"texts": [("Appendix", 10, 40, 425), ("Shareholder Returns", 22, 40, 400), *_BODY]}

    assert _headings([page]) == ["Shareholder Returns"]


def test_logo_on_the_right_of_the_title_row_is_left_out() -> None:
    page = {"texts": [("Segment Results", 22, 40, 410), ("RESORTTRUST GROUP", 10, 650, 412), *_BODY]}

    assert _headings([page]) == ["Segment Results"]


def test_divider_with_text_only_mid_page_keeps_the_first_line() -> None:
    page = {"texts": [("02", 30, 300, 240), ("Financial Results", 30, 360, 240)]}

    assert _headings([page]) == ["02 Financial Results"]


def test_rotated_page_reads_the_title_at_the_visual_top() -> None:
    page = {"rotate": True, "texts": [
        ("12,345", 12, 300, 300), *[(t, s, 420 - y, x) for t, s, x, y in _BODY], ("Balance Sheet", 22, 40, 40),
    ]}

    assert _headings([page]) == ["Balance Sheet"]


def test_slide_bookmarks_name_the_page_unless_they_are_only_numbers() -> None:
    pages = [{"texts": [("Cover", 22, 40, 410), *_BODY]}, {"texts": [("Drawn Title", 22, 40, 410), *_BODY]}]

    assert _headings(pages, [("スライド 1: 決算ハイライト", 0), ("スライド 2", 1)]) == ["決算ハイライト", "Drawn Title"]
    assert _headings(pages, [("Slide 1: Highlights", 0), ("Slide Number 2", 1)]) == ["Highlights", "Drawn Title"]


def test_bookmarks_pointing_outside_the_document_do_not_count_toward_coverage() -> None:
    pages = [{"texts": [("Drawn One", 22, 40, 410), *_BODY]}, {"texts": [("Drawn Two", 22, 40, 410), *_BODY]}]
    outline = [("スライド 1: 決算ハイライト", 0), ("スライド 9: 範囲外", 5), ("スライド 10: 範囲外", 6)]

    assert _headings(pages, outline) == ["Drawn One", "Drawn Two"]


def test_notes_and_single_letters_at_the_top_are_not_titles() -> None:
    page = {"texts": [("* Do not edit this template", 12, 40, 430), ("X", 40, 40, 400), ("Business Overview", 22, 40, 370), *_BODY]}

    assert _headings([page]) == ["Business Overview"]
