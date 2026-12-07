from __future__ import annotations

import gzip
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from app import corpus
from app.corpus import JST, Document, Source, documents, edinet, tanshin, tanshin_sections
from app.db import SessionLocal
from app.models import EdinetDocument, XbrlDocument, XbrlFiling
from jobs.corpus import documents as backfill_job


def _doc(
    doc_id: str,
    at: str,
    sections: dict[str, str],
    *,
    source: Source = Source.EDINET,
    code: str = "72030",
    doc_type: str = "annual",
    period_type: str | None = "FY",
    period_end: date | None = None,
    is_amendment: bool = False,
    extractor: str = "x-1",
) -> Document:
    return Document(
        source, doc_id, code, doc_type,
        datetime.fromisoformat(at).replace(tzinfo=JST),
        extractor, sections,
        period_type=period_type, period_end=period_end, is_amendment=is_amendment,
    )


def test_edinet_section_series_covers_every_section_and_groups_renamed_ones() -> None:
    assert set(edinet.SECTION_SERIES) == set(edinet.SECTIONS)
    assert edinet.SECTION_SERIES["OverviewOfBusinessResultsTextBlock"] == "mda"
    assert edinet.SECTION_SERIES["AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock"] == "mda"
    assert edinet.SECTION_SERIES["ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock"] == "mda"
    assert edinet.SECTION_SERIES["IssuesToAddressTextBlock"] == "issues"
    assert edinet.SECTION_SERIES["BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock"] == "issues"
    assert edinet.SECTION_SERIES["CriticalContractsForOperationTextBlock"] == "contracts"
    assert edinet.SECTION_SERIES["CriticalContractsTextBlock"] == "contracts"


def test_section_yoy_aligns_renamed_edinet_sections_and_merges_old_mda_in_order(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    corpus.add(engine, _doc(
        "S2016", "2016-06-25 15:00",
        {
            "AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "2016分析",
            "OverviewOfBusinessResultsTextBlock": "2016業績概要",
            "IssuesToAddressTextBlock": "2016課題",
        },
        period_end=date(2016, 3, 31),
    ))
    corpus.add(engine, _doc(
        "S2017", "2017-06-25 15:00",
        {
            "AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "2017分析",
            "OverviewOfBusinessResultsTextBlock": "2017業績概要",
            "IssuesToAddressTextBlock": "2017課題",
        },
        period_end=date(2017, 3, 31),
    ))
    corpus.add(engine, _doc(
        "S2018", "2018-06-25 15:00",
        {
            "ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "2018統合MD&A",
            "BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock": "2018経営方針と課題",
        },
        period_end=date(2018, 3, 31),
    ))
    corpus.add(engine, _doc(
        "S2022", "2022-06-25 15:00",
        {"CriticalContractsForOperationTextBlock": "2022重要契約"},
        period_end=date(2022, 3, 31),
    ))
    corpus.add(engine, _doc(
        "S2023", "2023-06-25 15:00",
        {"CriticalContractsTextBlock": "2023重要契約"},
        period_end=date(2023, 3, 31),
    ))

    mda = corpus.yoy(engine, source=Source.EDINET, series="mda")
    assert [(p.period_end, p.prev_period_end, p.doc_id, p.prev_doc_id) for p in mda] == [
        (date(2018, 3, 31), date(2017, 3, 31), "S2018", "S2017"),
        (date(2017, 3, 31), date(2016, 3, 31), "S2017", "S2016"),
    ]
    assert mda[0].text == "2018統合MD&A"
    assert mda[0].chars == len("2018統合MD&A")
    assert mda[0].prev_text == "2017業績概要\n\n2017分析"
    assert mda[0].prev_chars == len("2017業績概要\n\n2017分析")
    assert mda[0].prev_sections == (
        "OverviewOfBusinessResultsTextBlock",
        "AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock",
    )
    assert mda[1].text == "2017業績概要\n\n2017分析"
    assert mda[1].prev_text == "2016業績概要\n\n2016分析"

    issues = corpus.yoy(engine, source=Source.EDINET, series="issues")
    assert [(p.doc_id, p.prev_doc_id, p.sections, p.prev_sections) for p in issues] == [
        ("S2018", "S2017", ("BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock",), ("IssuesToAddressTextBlock",)),
        ("S2017", "S2016", ("IssuesToAddressTextBlock",), ("IssuesToAddressTextBlock",)),
    ]

    contracts = corpus.yoy(engine, source=Source.EDINET, series="contracts")
    assert len(contracts) == 1
    assert contracts[0].sections == ("CriticalContractsTextBlock",)
    assert contracts[0].prev_sections == ("CriticalContractsForOperationTextBlock",)


def test_canonical_documents_prefers_first_non_amendment_and_falls_back_to_amendment(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    corpus.add(engine, _doc(
        "D2025_ORIG", "2025-11-10 15:30", {"qualitative": "2025本短信"},
        source=Source.TDNET, doc_type="quarterly", period_type="Q2", period_end=date(2025, 9, 30),
    ))
    corpus.add(engine, _doc(
        "D2025_REV", "2025-11-20 15:30", {"qualitative": "2025期中レビュー完了"},
        source=Source.TDNET, doc_type="quarterly", period_type="Q2", period_end=date(2025, 9, 30),
    ))
    corpus.add(engine, _doc(
        "D2025_AMD", "2025-11-25 15:30", {"qualitative": "2025訂正"},
        source=Source.TDNET, doc_type="quarterly", period_type="Q2", period_end=date(2025, 9, 30),
        is_amendment=True,
    ))
    corpus.add(engine, _doc(
        "D2026_AMD_ONLY_1", "2026-11-12 15:30", {"qualitative": "2026訂正1"},
        source=Source.TDNET, doc_type="quarterly", period_type="Q2", period_end=date(2026, 9, 30),
        is_amendment=True,
    ))
    corpus.add(engine, _doc(
        "D2026_AMD_ONLY_2", "2026-11-18 15:30", {"qualitative": "2026訂正2"},
        source=Source.TDNET, doc_type="quarterly", period_type="Q2", period_end=date(2026, 9, 30),
        is_amendment=True,
    ))
    corpus.add(engine, _doc(
        "D2026_EMPTY", "2026-11-10 15:30", {"qualitative": ""},
        source=Source.TDNET, doc_type="quarterly", period_type="Q2", period_end=date(2026, 9, 30),
        is_amendment=False,
    ))

    pairs = corpus.yoy(engine, source=Source.TDNET, code="72030", period_type="Q2")
    assert len(pairs) == 1
    p = pairs[0]
    assert p.prev_doc_id == "D2025_ORIG" and p.prev_text == "2025本短信" and not p.prev_is_amendment
    assert p.doc_id == "D2026_AMD_ONLY_1" and p.text == "2026訂正1" and p.is_amendment


def test_yoy_handles_leap_year_month_ends_extractor_versions_and_non_matching_days(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    corpus.add(engine, _doc("F23", "2023-05-20 15:00", {"BusinessRisksTextBlock": "23リスク"}, period_end=date(2023, 2, 28)))
    corpus.add(engine, _doc("F24", "2024-05-20 15:00", {"BusinessRisksTextBlock": "24旧版"}, period_end=date(2024, 2, 29), extractor="x-1"))
    corpus.add(engine, _doc("F24", "2024-05-20 15:00", {"BusinessRisksTextBlock": "24新版"}, period_end=date(2024, 2, 29), extractor="x-2"))
    corpus.add(engine, _doc("F25", "2025-05-20 15:00", {"BusinessRisksTextBlock": "25リスク"}, period_end=date(2025, 2, 28)))
    corpus.add(engine, _doc("D20_25", "2025-05-20 15:00", {"BusinessRisksTextBlock": "20日決算"}, code="99990", period_end=date(2025, 2, 20)))
    corpus.add(engine, _doc("D28_26", "2026-05-20 15:00", {"BusinessRisksTextBlock": "月末決算"}, code="99990", period_end=date(2026, 2, 28)))

    pairs = corpus.yoy(engine, code="72030", series="risks")
    assert [(p.prev_period_end, p.period_end, p.prev_text, p.text) for p in pairs] == [
        (date(2024, 2, 29), date(2025, 2, 28), "24新版", "25リスク"),
        (date(2023, 2, 28), date(2024, 2, 29), "23リスク", "24新版"),
    ]
    assert corpus.yoy(engine, code="99990") == []


def test_backfill_documents_fills_edinet_tdnet_zip_and_tdnet_pdf_from_stock_db(tmp_path: Path) -> None:
    db = SessionLocal()
    try:
        db.add_all([
            EdinetDocument(
                file_date=date(2025, 6, 20), seq_number=1, doc_id="S100BF01", code="12340", doc_type_code="120",
                period_start=date(2024, 4, 1), period_end=date(2025, 3, 31),
                submit_datetime=datetime(2025, 6, 20, 15, 0), withdrawal_status="0", doc_info_edit_status="0",
                disclosure_status="0", xbrl_flag=True, pdf_flag=True, attach_doc_flag=False,
                english_doc_flag=False, csv_flag=True, legal_status="1", fetched_at=datetime(2025, 6, 21),
            ),
            EdinetDocument(
                file_date=date(2025, 6, 21), seq_number=2, doc_id="S100BF01", code="12340", doc_type_code="120",
                period_start=date(2024, 4, 1), period_end=date(2025, 3, 31),
                submit_datetime=datetime(2025, 6, 20, 15, 0), withdrawal_status="2", doc_info_edit_status="0",
                disclosure_status="0", xbrl_flag=True, pdf_flag=True, attach_doc_flag=False,
                english_doc_flag=False, csv_flag=True, legal_status="1", fetched_at=datetime(2025, 6, 21),
            ),
            EdinetDocument(
                file_date=date(2026, 6, 20), seq_number=1, doc_id="S100BF02", code="12340", doc_type_code="120",
                period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                submit_datetime=datetime(2026, 6, 20, 15, 0), withdrawal_status="0", doc_info_edit_status="0",
                disclosure_status="0", xbrl_flag=True, pdf_flag=True, attach_doc_flag=False,
                english_doc_flag=False, csv_flag=True, legal_status="1", fetched_at=datetime(2026, 6, 21),
            ),
            XbrlFiling(
                code="12340", source="tdnet", doc_id="081220261110500001", doc_type="quarterly",
                period_type="Q2", fiscal_year_end=date(2026, 9, 30), is_amendment=False,
                submitted_at=datetime(2026, 11, 10, 15, 30), title="2027年3月期 第2四半期",
                raw_path="z.zip", parse_status="parsed", created_at=datetime(2026, 11, 10),
            ),
            XbrlFiling(
                code="12340", source="tdnet_pdf", doc_id="20251110500001", doc_type="quarterly",
                period_type="Q2", fiscal_year_end=date(2025, 9, 30), is_amendment=False,
                submitted_at=datetime(2025, 11, 10, 15, 30), title="2QFinancialStatements",
                raw_path="tdnet_pdf:20251110500001", parse_status="parsed", created_at=datetime(2025, 11, 10),
            ),
        ])
        db.flush()
        f = db.query(XbrlFiling).filter_by(doc_id="081220261110500001").one()
        raw = "<p>定性本文</p>".encode("utf-8")
        db.add(XbrlDocument(
            filing_id=f.id, seq=1, part="qualitative", file_name="q.htm",
            html_gz=gzip.compress(raw), bytes=len(raw), sha256="0" * 64, created_at=datetime(2026, 11, 10),
        ))
        db.commit()

        td = tanshin.document(db, f)
        assert (td.period_type, td.period_end, td.is_amendment) == ("Q2", date(2026, 9, 30), False)
    finally:
        db.close()

    path = tmp_path / "corpus.db"
    engine = corpus.open_engine(path)
    corpus.add(engine, _doc("S100BF01", "2025-06-20 15:00", {"BusinessRisksTextBlock": "25リスク"}, code="12340"))
    corpus.add(engine, _doc("S100BF02", "2026-06-20 15:00", {"BusinessRisksTextBlock": "26リスク"}, code="12340"))
    corpus.add(engine, _doc("S100MISS", "2026-06-20 15:00", {"BusinessRisksTextBlock": "欠損"}, code="12340"))
    corpus.add(engine, _doc("081220261110500001", "2026-11-10 15:30", {"qualitative": "26短信"},
                            source=Source.TDNET, code="12340", doc_type="quarterly"))
    corpus.add(engine, _doc("20251110500001", "2025-11-10 15:30", {"qualitative": "25PDF短信"},
                            source=Source.TDNET, code="12340", doc_type="quarterly"))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM documents"))

    assert backfill_job.main(["--corpus", str(path)]) == 0
    with SessionLocal() as db:
        again = documents.backfill(db, engine)
    assert again == {"edinet": 2, "tdnet": 2, "missing_edinet": 1, "missing_tdnet": 0}

    ed_pairs = corpus.yoy(engine, source=Source.EDINET, code="12340")
    assert [(p.doc_id, p.prev_doc_id) for p in ed_pairs] == [("S100BF02", "S100BF01")]

    td_pairs = corpus.yoy(engine, source=Source.TDNET, code="12340")
    assert [(p.doc_id, p.prev_doc_id, p.text, p.prev_text) for p in td_pairs] == [
        ("081220261110500001", "20251110500001", "26短信", "25PDF短信"),
    ]


def test_tanshin_sections_pair_one_to_one_with_last_year_and_old_versions_drop_out(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    kw = {"source": Source.TDNET, "doc_type": "quarterly", "period_type": "Q2"}
    corpus.add(engine, _doc("P25", "2025-11-10 15:30", {"qualitative": "25まるごと"}, period_end=date(2025, 9, 30),
                            extractor="tanshin-pdf-1", **kw))
    corpus.add(engine, _doc("P25", "2025-11-10 15:30", {"results": "25経営成績", "outlook": "25見通し"},
                            period_end=date(2025, 9, 30), extractor="tanshin-pdf-2", **kw))
    corpus.add(engine, _doc("Z26", "2026-11-10 15:30", {"qualitative": "26まるごと"}, period_end=date(2026, 9, 30),
                            extractor="tanshin-qualitative-1", **kw))
    corpus.add(engine, _doc("Z26", "2026-11-10 15:30", {"results": "26経営成績", "notes": "26注記"},
                            period_end=date(2026, 9, 30), extractor="tanshin-qualitative-2", **kw))

    pairs = corpus.yoy(engine, source=Source.TDNET, code="72030")

    assert [(p.series, p.sections, p.prev_sections, p.prev_text, p.text) for p in pairs] == [
        ("results", ("results",), ("results",), "25経営成績", "26経営成績"),
    ]
    assert {(r["section"], r["series"]) for r in corpus.series_rows() if r["source"] == "tdnet"} == {
        (name, name) for name in (*tanshin_sections.SECTIONS, "qualitative")
    }


def test_add_rejects_unknown_period_type(tmp_path: Path) -> None:
    engine = corpus.open_engine(tmp_path / "corpus.db")
    with pytest.raises(ValueError):
        corpus.add(engine, _doc("S1", "2026-06-20 15:00", {"BusinessRisksTextBlock": "x"}, period_type="Q4"))
