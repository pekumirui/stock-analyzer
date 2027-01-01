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
        return ("", 0) if best else ("中間期業績見通し", 80)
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
