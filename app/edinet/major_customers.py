from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.edinet.geo_regions import annual_filings
from app.models import XbrlFiling, XbrlMajorCustomer, XbrlMajorCustomerStatus
from app.xbrl.major_customers import FAILED, MISMATCH, PARSED, CustomerReading, read_customers


@dataclass
class BackfillReport:
    zips: int = 0
    matched: int = 0
    statuses: Counter = field(default_factory=Counter)
    rows: int = 0
    problems: list[tuple[str, str, str | None]] = field(default_factory=list)


def delete_customers(db: Session, filing_id: int) -> None:
    db.execute(delete(XbrlMajorCustomer).where(XbrlMajorCustomer.filing_id == filing_id))
    db.execute(delete(XbrlMajorCustomerStatus).where(XbrlMajorCustomerStatus.filing_id == filing_id))


def store_customers(db: Session, filing: XbrlFiling, reading: CustomerReading) -> str:
    delete_customers(db, filing.id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(XbrlMajorCustomerStatus(
        code=filing.code, filing_id=filing.id, status=reading.status, reason=reading.reason,
        period_start=reading.period_start, period_end=reading.period_end, is_consolidated=reading.is_consolidated,
        unit_yen=reading.unit_yen, unit_guessed=reading.unit_guessed, sales_yen=reading.sales_yen, generated_at=now,
    ))
    if reading.status == PARSED:
        db.add_all(
            XbrlMajorCustomer(
                code=filing.code, filing_id=filing.id, seq=r.seq, name=r.name, segment=r.segment, value=r.value_yen,
                period_end=reading.period_end, is_consolidated=reading.is_consolidated is not False, generated_at=now,
            )
            for r in reading.rows
        )
    db.flush()
    return reading.status


def backfill(db: Session, zips: Path, *, codes: set[str] | None = None, dry_run: bool = False) -> BackfillReport:
    paths: dict[str, Path] = {}
    for path in sorted(zips.rglob("*.zip")):
        paths.setdefault(path.stem.split("_")[0], path)
    report = BackfillReport(zips=len(paths))
    filings = annual_filings(db, sorted(paths), codes)
    report.matched = len(filings)
    for doc_id, filing in sorted(filings.items()):
        reading = read_customers(paths[doc_id].read_bytes())
        report.statuses[reading.status] += 1
        report.rows += len(reading.rows) if reading.status == PARSED else 0
        if reading.status in (FAILED, MISMATCH):
            report.problems.append((doc_id, reading.status, reading.reason))
        if not dry_run:
            store_customers(db, filing, reading)
            db.commit()
    return report
