from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import XbrlFiling, XbrlGeoRegion, XbrlGeoStatus
from app.xbrl.geo_regions import FAILED, MISMATCH, PARSED, GeoReading, read_geo

SOURCE = "edinet"
_IN_CHUNK = 500


@dataclass
class BackfillReport:
    zips: int = 0
    matched: int = 0
    statuses: Counter = field(default_factory=Counter)
    problems: list[tuple[str, str, str, str | None]] = field(default_factory=list)


def delete_geo(db: Session, filing_id: int) -> None:
    db.execute(delete(XbrlGeoRegion).where(XbrlGeoRegion.filing_id == filing_id))
    db.execute(delete(XbrlGeoStatus).where(XbrlGeoStatus.filing_id == filing_id))


def store_geo(db: Session, filing: XbrlFiling, reading: GeoReading) -> dict[str, str]:
    delete_geo(db, filing.id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for t in reading.tables:
        db.add(XbrlGeoStatus(
            code=filing.code, filing_id=filing.id, metric=t.metric, status=t.status, reason=t.reason,
            period_start=t.period_start, period_end=t.period_end, is_consolidated=t.is_consolidated,
            unit_yen=t.unit_yen, total_yen=t.total_yen, sales_yen=t.sales_yen, generated_at=now,
        ))
        if t.status != PARSED:
            continue
        db.add_all(
            XbrlGeoRegion(
                code=filing.code, filing_id=filing.id, metric=t.metric, seq=r.seq,
                region_label=r.region_label, raw_label=r.raw_label, is_domestic=r.is_domestic,
                is_total=r.is_total, in_sum=r.in_sum, value=r.value, period_start=t.period_start,
                period_end=t.period_end, is_consolidated=t.is_consolidated, generated_at=now,
            )
            for r in t.regions
        )
    db.flush()
    return {t.metric: t.status for t in reading.tables}


def _annual_filings(db: Session, doc_ids: list[str], codes: set[str] | None) -> dict[str, XbrlFiling]:
    out: dict[str, XbrlFiling] = {}
    for i in range(0, len(doc_ids), _IN_CHUNK):
        q = select(XbrlFiling).where(
            XbrlFiling.source == SOURCE, XbrlFiling.doc_type == "annual",
            XbrlFiling.doc_id.in_(doc_ids[i:i + _IN_CHUNK]),
        )
        if codes:
            q = q.where(XbrlFiling.code.in_(sorted(codes)))
        out.update((f.doc_id, f) for f in db.scalars(q))
    return out


def backfill(db: Session, zips: Path, *, codes: set[str] | None = None, dry_run: bool = False) -> BackfillReport:
    paths: dict[str, Path] = {}
    for path in sorted(zips.rglob("*.zip")):
        paths.setdefault(path.stem.split("_")[0], path)
    report = BackfillReport(zips=len(paths))
    filings = _annual_filings(db, sorted(paths), codes)
    report.matched = len(filings)
    for doc_id, filing in sorted(filings.items()):
        reading = read_geo(paths[doc_id].read_bytes())
        for t in reading.tables:
            report.statuses[(t.metric, t.status)] += 1
            if t.status in (FAILED, MISMATCH):
                report.problems.append((doc_id, t.metric, t.status, t.reason))
        if not dry_run:
            store_geo(db, filing, reading)
            db.commit()
    return report
