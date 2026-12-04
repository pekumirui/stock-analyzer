from __future__ import annotations

import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "jobs" / "xbrl"))

import purge_pdf_summary as job

from app import models as m
from app.db import SessionLocal
from app.xbrl import pdf_summary_purge

NOW = datetime(2026, 12, 4)
END = date(2026, 9, 30)
URI = "http://stock-analyzer.local/taxonomy/tdnet-pdf/"


def _filing(db, source: str, doc_id: str) -> m.XbrlFiling:
    f = m.XbrlFiling(code="99990", source=source, doc_id=doc_id, doc_type="quarterly", period_type="Q2",
                     fiscal_year_end=date(2027, 3, 31), submitted_at=NOW, raw_path=f"{source}:{doc_id}",
                     parse_status="parsed", created_at=NOW)
    db.add(f)
    db.flush()
    return f


def _element(db, ns: str, name: str) -> m.XbrlElement:
    e = m.XbrlElement(namespace_uri=URI + ns, namespace_key=ns, local_name=name, is_custom=True, first_seen_at=NOW)
    db.add(e)
    db.flush()
    return e


def _context(db, filing: m.XbrlFiling, ref: str) -> m.XbrlContext:
    c = m.XbrlContext(filing_id=filing.id, context_ref=ref, period_type="instant", end_date=END)
    db.add(c)
    db.flush()
    return c


def _fact(db, filing, element, context, value: int) -> m.XbrlFact:
    f = m.XbrlFact(filing_id=filing.id, element_id=element.id, context_id=context.id, unit="JPY",
                   value_num=Decimal(value))
    db.add(f)
    db.flush()
    return f


def _financial(db, std, fact: m.XbrlFact, layer: str) -> None:
    db.add(m.XbrlFinancial(code="99990", filing_id=fact.filing_id, std_item_id=std.id, is_consolidated=True,
                           period_type="Q2", period_end=END, value=fact.value_num, target_period="Q2",
                           source_fact_id=fact.id, source_element_id=fact.element_id, source_layer=layer,
                           generated_at=NOW))


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setattr(pdf_summary_purge, "FILING_CHUNK", 1)
    db = SessionLocal()
    try:
        for table in (m.XbrlSegment, m.XbrlFinancial, m.XbrlFact, m.XbrlContext, m.XbrlElement,
                      m.XbrlFiling, m.XbrlStdItem):
            db.query(table).delete()
        assets = m.XbrlStdItem(code="total_assets", statement="BS", label_ja="総資産")
        sales = m.XbrlStdItem(code="net_sales", statement="PL", label_ja="売上高")
        eps = m.XbrlStdItem(code="eps", statement="PL", label_ja="EPS")
        db.add_all([assets, sales, eps])
        pdf, pdf_only_summary, zip_ = (_filing(db, "tdnet_pdf", "1"), _filing(db, "tdnet_pdf", "2"),
                                       _filing(db, "tdnet", "3"))
        bs, sum_sales, sum_eps = _element(db, "pdf-bs", "資産合計"), _element(db, "pdf-sum", "売上高"), \
            _element(db, "pdf-sum", "1株当たり四半期純利益")
        zip_sales = _element(db, "tse-ed-t", "NetSales")
        shared, summary_only = _context(db, pdf, "C"), _context(db, pdf, "F")
        _financial(db, assets, _fact(db, pdf, bs, shared, 900), "primary")
        _financial(db, sales, _fact(db, pdf, sum_sales, shared, 100), "summary")
        _financial(db, eps, _fact(db, pdf, sum_eps, summary_only, 5), "summary")
        _fact(db, pdf_only_summary, sum_sales, _context(db, pdf_only_summary, "C"), 200)
        _financial(db, sales, _fact(db, zip_, zip_sales, _context(db, zip_, "C"), 300), "summary")
        db.commit()
    finally:
        db.close()


def _state() -> dict[str, list]:
    db = SessionLocal()
    try:
        return {
            "facts": sorted((f.filing_id, int(f.value_num)) for f in db.query(m.XbrlFact)),
            "financials": sorted((r.filing_id, int(r.value), r.source_layer) for r in db.query(m.XbrlFinancial)),
            "contexts": sorted((c.filing_id, c.context_ref) for c in db.query(m.XbrlContext)),
            "elements": sorted(e.namespace_key for e in db.query(m.XbrlElement)),
        }
    finally:
        db.close()


def test_dry_run_counts_without_writing(seeded, capsys):
    before = _state()
    assert job.main([]) == 0
    out = capsys.readouterr().out
    assert "filings=2 financials=2 facts=3 contexts=2 elements=2" in out
    assert _state() == before


def test_purge_removes_only_pdf_summary_and_is_idempotent(seeded, capsys):
    assert job.main(["--yes"]) == 0
    assert "消した: filings=2 financials=2 facts=3 contexts=2 elements=2" in capsys.readouterr().out
    after = _state()
    assert after == {
        "facts": [(1, 900), (3, 300)],
        "financials": [(1, 900, "primary"), (3, 300, "summary")],
        "contexts": [(1, "C"), (3, "C")],
        "elements": ["pdf-bs", "tse-ed-t"],
    }
    assert job.main(["--yes"]) == 0
    assert "消した: filings=0 financials=0 facts=0 contexts=0 elements=0" in capsys.readouterr().out
    assert _state() == after


def test_unexpected_reference_stops_before_deleting(seeded, capsys):
    db = SessionLocal()
    try:
        el = db.query(m.XbrlElement).filter_by(namespace_key="pdf-sum").first()
        db.add(m.XbrlSegment(code="99990", filing_id=1, std_item_id=1, axis="a", member="b", member_kind="segment",
                             is_consolidated=True, period_type="Q2", period_end=END, value=1,
                             source_element_id=el.id, generated_at=NOW))
        db.commit()
    finally:
        db.close()
    before = _state()
    assert job.main(["--yes"]) == 1
    assert "segments" in capsys.readouterr().out
    assert _state() == before
