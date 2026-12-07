from __future__ import annotations

import gzip
from datetime import date, datetime
from pathlib import Path

import pytest

from app import corpus
from app.corpus import JST, Source, tanshin
from app.db import SessionLocal
from app.models import XbrlDocument, XbrlFiling
from jobs.corpus import tanshin as job

QUAL = (
    "<html><head><title>t</title><script>var x = 1;</script></head><body>"
    "<p>{body}</p><table><tr><td>売上高</td><td>1,234</td></tr></table>"
    "<p>今後の見通し　強気</p></body></html>"
)


def _seed() -> None:
    db = SessionLocal()
    try:
        for i, (code, body, part, source) in enumerate([
            ("11110", "値上げが進んだ", "qualitative", "tdnet"),
            ("22220", "人手不足が続く", "qualitative", "tdnet"),
            ("33330", "前期の話", "qualitative", "tdnet"),
            ("44440", "本表だけ", "attachment", "tdnet"),
            ("55550", "PDF の話", "qualitative", "tdnet_pdf"),
        ]):
            f = XbrlFiling(
                code=code, source=source, doc_id=f"0812202611{i:02d}", doc_type="quarterly", period_type="Q2",
                submitted_at=datetime(2026, 11, 10 - i, 15, 0), title="短信", raw_path=f"r{i}.zip",
                parse_status="parsed", created_at=datetime(2026, 11, 10),
            )
            db.add(f)
            db.flush()
            raw = QUAL.format(body=body).encode("utf-8")
            db.add(XbrlDocument(
                filing_id=f.id, seq=1, part=part, file_name="qualitative.htm",
                html_gz=gzip.compress(raw), bytes=len(raw), sha256="0" * 64, created_at=datetime(2026, 11, 10),
            ))
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="module", autouse=True)
def _seeded() -> None:
    _seed()


def test_job_puts_each_tdnet_qualitative_as_one_section_keyed_by_the_tdnet_id(tmp_path: Path, capsys) -> None:
    path = tmp_path / "corpus.db"

    assert job.main(["--corpus", str(path)]) == 0

    engine = corpus.read_engine(path)
    got = corpus.latest_documents(engine, Source.TDNET)
    assert [d.doc_id for d in got] == ["081220261100", "081220261101", "081220261102"]
    assert [d.code for d in got] == ["11110", "22220", "33330"]
    assert got[0].available_at == datetime(2026, 11, 10, 15, 0, tzinfo=JST)
    assert {d.doc_type for d in got} == {"quarterly"}
    assert {e.extractor for d in got for e in corpus.document(d.doc_id, engine=engine)} == {tanshin.EXTRACTOR}
    assert corpus.document_text(engine, got[0]) == "値上げが進んだ\n今後の見通し 強気"
    assert "docs=3 sections=3" in capsys.readouterr().out


def test_rerun_adds_nothing_and_since_limit_narrow_the_first_run(tmp_path: Path) -> None:
    path = tmp_path / "corpus.db"
    job.main(["--corpus", str(path), "--since", "2026-11-09", "--limit", "1"])
    assert [d.doc_id for d in corpus.latest_documents(corpus.read_engine(path), Source.TDNET)] == ["081220261100"]

    job.main(["--corpus", str(path)])
    job.main(["--corpus", str(path)])

    engine = corpus.read_engine(path)
    assert corpus.sizes(engine) == {"sections": 3, "indexed": 3}
    assert [h.code for h in corpus.search("人手不足", engine=engine)] == ["22220"]
    assert corpus.search("売上高", engine=engine) == []
    assert corpus.latest_documents(engine, Source.TDNET, since=date(2026, 11, 9))[-1].doc_id == "081220261101"
