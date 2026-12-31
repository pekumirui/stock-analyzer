from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from app.corpus import JST, Document, Source
from app.corpus.plain import prose
from app.edinet.archive import archive_dir, archived, rclone_copy, rel_path
from app.edinet.textblocks import read_instance
from app.edinet.xbrl import pending_documents
from app.models import EdinetDocument

EXTRACTOR = "edinet-textblock-1"
DOC_TYPE = "annual"
ANNUAL = "120"
SEMIANNUAL = "160"
DOC_TYPES = (ANNUAL, SEMIANNUAL)
DOC_TYPE_MAP = {ANNUAL: "annual", SEMIANNUAL: "semiannual"}
PERIOD_TYPE_MAP = {ANNUAL: "FY", SEMIANNUAL: "Q2"}
AMENDMENT_CODES = frozenset({"130", "170"})
MAIN = 1
Copy = Callable[[list[str], Path], None]
SECTIONS = {
    "DescriptionOfBusinessTextBlock": "事業の内容",
    "BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock": "経営方針、経営環境及び対処すべき課題等",
    "IssuesToAddressTextBlock": "対処すべき課題（2018 年 3 月期より前の様式）",
    "DisclosureOfSustainabilityRelatedFinancialInformationTextBlock": "サステナビリティに関する考え方及び取組",
    "BusinessRisksTextBlock": "事業等のリスク",
    "ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "経営者による財政状態、経営成績及びキャッシュ・フローの状況の分析",
    "OverviewOfBusinessResultsTextBlock": "業績等の概要（2018 年 3 月期より前の様式）",
    "AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "財政状態、経営成績及びキャッシュ・フローの状況の分析（2018 年 3 月期より前の様式）",
    "CriticalContractsTextBlock": "経営上の重要な契約等",
    "CriticalContractsForOperationTextBlock": "経営上の重要な契約等（2023 年 3 月期より前の様式）",
    "ResearchAndDevelopmentActivitiesTextBlock": "研究開発活動",
    "OverviewOfCapitalExpendituresEtcTextBlock": "設備投資等の概要",
    "DividendPolicyTextBlock": "配当政策",
}
SECTION_SERIES = {
    "DescriptionOfBusinessTextBlock": "business",
    "BusinessPolicyBusinessEnvironmentIssuesToAddressEtcTextBlock": "issues",
    "IssuesToAddressTextBlock": "issues",
    "DisclosureOfSustainabilityRelatedFinancialInformationTextBlock": "sustainability",
    "BusinessRisksTextBlock": "risks",
    "ManagementAnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "mda",
    "OverviewOfBusinessResultsTextBlock": "mda",
    "AnalysisOfFinancialPositionOperatingResultsAndCashFlowsTextBlock": "mda",
    "CriticalContractsTextBlock": "contracts",
    "CriticalContractsForOperationTextBlock": "contracts",
    "ResearchAndDevelopmentActivitiesTextBlock": "rnd",
    "OverviewOfCapitalExpendituresEtcTextBlock": "capex",
    "DividendPolicyTextBlock": "dividend",
}


def extract(content: bytes, doc_id: str) -> dict[str, str]:
    facts = read_instance(content, doc_id).facts
    found = {name: prose(facts[name], table_rows=True) for name in SECTIONS if name in facts}
    return {name: body for name, body in found.items() if body}


def pending(db: Session, done: set[str], *, since: date | None, doc_id: str | None, limit: int) -> list[EdinetDocument]:
    docs = pending_documents(db, doc_types=DOC_TYPES, start=since, doc_id=doc_id, reparse=True)
    out = [d for d in docs if d.doc_id not in done]
    return out[:limit] if limit else out


def _rel(doc: EdinetDocument) -> str:
    return rel_path(doc.doc_type_code, doc.doc_id, MAIN)


def stage(db: Session, docs: list[EdinetDocument], staged: Path, *, copy: Copy | None = None) -> int:
    rels = [_rel(d) for d in docs if not (archive_dir() / _rel(d)).is_file() and archived(db, d.doc_id, MAIN)]
    if rels:
        (copy or rclone_copy)(rels, staged)
    return sum((staged / rel).is_file() for rel in rels)


def zip_bytes(doc: EdinetDocument, staged: Path) -> bytes | None:
    for base in (archive_dir(), staged):
        path = base / _rel(doc)
        if path.is_file():
            return path.read_bytes()
    return None


def document(doc: EdinetDocument, content: bytes) -> Document:
    return Document(
        Source.EDINET, doc.doc_id, doc.code, DOC_TYPE_MAP.get(doc.doc_type_code, DOC_TYPE),
        doc.submit_datetime.replace(tzinfo=JST),
        EXTRACTOR, extract(content, doc.doc_id),
        period_type=PERIOD_TYPE_MAP.get(doc.doc_type_code, "FY"), period_end=doc.period_end,
        is_amendment=doc.doc_type_code in AMENDMENT_CODES or doc.parent_doc_id is not None,
    )
