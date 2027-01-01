from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

from app.market import briefing_index as bi
from app.market import briefing_ocr as ocr
from jobs.market import briefing_ocr as job
from tests.market.test_briefing_index import _build_pdf


def test_text_and_grid():
    tsv = "\n".join(f"5\t1\t1\t1\t1\t1\t{i*20}\t20\t20\t20\t{score}\t{word}"
                    for i, (word, score) in enumerate([("売上", 90), ("高", 91), ("garbage", 2)]))
    assert ocr.clean_tsv(tsv)[0] == "売上高"
    img = np.full((300, 300), 255, dtype=np.uint8)
    header = b"P5\n300 300\n255\n"
    assert ocr._without_grid(header + img.tobytes()) is None
    img[::30] = 0
    img[:, ::30] = 0
    img[12:15, 12:15] = 0
    result = ocr._without_grid(header + img.tobytes())
    assert result and result[len(header):].count(b"\x00") == 9


def test_contrast_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "_render", lambda *_: b"P5\n2 2\n255\n\x00\x99\xaa\xff")
    calls = []
    def read(img, mode, best):
        calls.append(mode)
        return "" if best else "5\t1\t1\t1\t1\t1\t0\t0\t120\t20\t90\t中間期業績見通し"
    monkeypatch.setattr(ocr, "_read", read)
    assert ocr.recognize(tmp_path / "doc.pdf", 1) == "中間期業績見通し"
    assert calls == [3, 6]


@pytest.fixture
def indexed(tmp_path, monkeypatch):
    monkeypatch.setenv("SHARE_ROOT", str(tmp_path))
    pdf = _build_pdf([{"lines": ["Native text"]}, {}, {}, {}])
    path = tmp_path / "briefing" / "doc.pdf"
    path.parent.mkdir()
    path.write_bytes(pdf)
    sha = hashlib.sha256(pdf).hexdigest()
    doc = bi.SourceDocument("x", "homepage", "22060", "2026-01-01", "決算", "doc.pdf", "local", sha)
    engine = bi.open_engine()
    bi.index_document(engine, doc, pdf)
    monkeypatch.setattr(job, "find_saved", lambda key: doc)
    yield engine, path, sha
    engine.dispose()


def test_resume_preserves_native_and_ignores_blank(indexed, monkeypatch, tmp_path):
    engine, _, sha = indexed
    calls = []
    def recognize(path, page):
        calls.append(page)
        return "" if page == 3 else "売上高の推移と見通し"
    monkeypatch.setattr(job, "recognize", recognize)
    assert job.main(["--pages", "2"]) == 0
    assert calls == [2, 3]
    assert job.main([]) == job.main([]) == 0
    assert calls == [2, 3, 4]
    assert len(bi.search("売上高", engine=engine)) == 2
    assert len(bi.search("Native", engine=engine)) == 1
    data = json.loads((tmp_path / "corpus" / "briefing_ocr" / f"{sha}.json").read_text())
    assert data["empty"] == [3]
    assert bi.get_page("x", 3, engine=engine).no_text


def test_busy_writer_reuses_cache(indexed, monkeypatch):
    engine, _, sha = indexed
    monkeypatch.setattr(job, "recognize", lambda *_: "中間期決算説明会")
    with job._sole_writer(bi.default_path()):
        first = job.Batch(3)
        job.process(engine, "x", sha, first)
        assert (first.tried, first.added) == (3, 0)
    second = job.Batch(3)
    job.process(engine, "x", sha, second)
    assert (second.tried, second.added) == (0, 3)


def test_mismatch_and_timeout_do_not_modify_index(indexed, monkeypatch):
    engine, path, sha = indexed
    def timeout(*_):
        raise TimeoutError
    monkeypatch.setattr(job, "recognize", timeout)
    assert job.main([]) == 1
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="PDF changed"):
        job.process(engine, "x", sha, job.Batch(3))
    assert bi.get_page("x", 2, engine=engine).no_text


@pytest.mark.parametrize("ruled", [True, False])
def test_table_recognition(tmp_path, monkeypatch, ruled):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("L", (720, 640), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=48)
    if ruled:
        for x in (10, 160, 455, 710):
            draw.line((x, 10, x, 310), fill=0)
        for y in (10, 110, 210, 310):
            draw.line((10, y, 710, y), fill=0)
    for y in (30, 130, 230):
        draw.polygon([(180,y+46),(198,y+14),(216,y+46)], fill=0)
        draw.text((225, y), "7,105", font=font, fill=0)
        draw.text((480, y), "12.5%", font=font, fill=0)
    tsv = "\n".join(
        f"5\t1\t1\t1\t{i}\t1\t{x}\t{y}\t45\t20\t85\t{word}"
        for i, y in enumerate([25, 84, 142])
        for x, word in [(5, "経費"), (109, "ム105"), (285, "12,5%")]
    )
    monkeypatch.setattr(ocr, "_render", lambda *_: b"P5\n720 640\n255\n" + img.tobytes())
    monkeypatch.setattr(ocr, "_read", lambda *_: tsv)
    assert ocr.recognize(tmp_path / "test.pdf", 1).splitlines() == ["経費 ▲7,105 12.5%"] * 3


def test_ambiguous_cells_and_signs():
    from app.market.briefing_cells import _number, _prefix

    triangle = np.zeros((31, 35), dtype=bool)
    for y in range(31):
        triangle[y, 17-y//2] = triangle[y, 17+y//2] = True
    triangle[-1, 2:33] = True
    assert _prefix(triangle[:, 2:33]) == "△"
    assert _prefix(np.ones((3, 20), dtype=bool)) == "-"
    plus = np.zeros((25, 25), dtype=bool)
    plus[:, 11:14] = plus[11:14] = True
    assert _prefix(plus) == "+"
    assert _number(np.ones((30, 30), dtype=bool)) is None


def test_cell_merge_preserves_unmatched_tokens_and_other_lines():
    from app.market.briefing_cells import Cell

    tsv = "\n".join(
        f"5\t1\t1\t1\t{y}\t1\t{x}\t{y}\t20\t15\t90\t{word}"
        for x,y,word in [(10,10,"純利益"),(50,10,"ム"),(75,10,"105"),(110,10,"不明"),(50,50,"次期")]
    )
    assert ocr.clean_tsv(tsv, [Cell(45,10,100,25,"▲7,105")])[0] == "純利益 ▲7,105 不明\n次期"


def test_four_is_not_a_plus_sign():
    from PIL import Image, ImageDraw, ImageFont
    from app.market.briefing_cells import _number

    image = Image.new("L", (220, 80))
    ImageDraw.Draw(image).text((5, 5), "40,000", font=ImageFont.load_default(size=48), fill=255)
    assert _number(np.asarray(image) >= 128) == "40,000"


def test_short_strokes_stay_in_label_and_small_chart_ticks_stay_separate():
    from app.market.briefing_cells import Cell

    tsv = "\n".join(
        f"5\t1\t1\t1\t{i}\t1\t{x}\t{y}\t20\t{height}\t90\t{word}"
        for i, (x,y,height,word) in enumerate([
            (0, 22, 2, "一"), (22, 18, 20, "般"), (60, 8, 16, "3,000"), (65, 23, 7, "7")
        ])
    )
    assert ocr.clean_tsv(tsv, [Cell(100, 10, 170, 46, "2,720")])[0] == "3,000\n一般 7 2,720"


@pytest.mark.parametrize("sign,raw,amount,unit", [("△","ん","353","人"), ("+","十","1.5","ポイント")])
def test_sign_before_unit_requires_same_digits_and_position(sign, raw, amount, unit):
    from app.market.briefing_cells import Cell

    tsv = "\n".join(
        f"5\t1\t1\t1\t1\t1\t{x}\t20\t20\t20\t90\t{word}"
        for x,word in [(20,raw),(40,amount),(60,unit)]
    )
    assert ocr.clean_tsv(tsv, [Cell(20,20,60,40,sign+amount,True)])[0] == sign+amount+unit
    for cell in [Cell(20,20,60,40,sign+"14",True), Cell(20,120,60,140,sign+amount,True)]:
        assert ocr.clean_tsv(tsv, [cell]) == ocr.clean_tsv(tsv)


def test_signed_amount_stops_at_unit():
    from PIL import Image, ImageDraw, ImageFont
    from app.market.briefing_cells import _signed_amount

    image = Image.new("L", (250, 80))
    draw = ImageDraw.Draw(image)
    draw.polygon([(5,46),(23,14),(41,46)], fill=255)
    draw.text((50, 0), "353", font=ImageFont.load_default(size=48), fill=255)
    draw.rectangle((160,10,195,46), fill=255)
    assert _signed_amount(np.asarray(image) >= 128)[2] == "▲353"
