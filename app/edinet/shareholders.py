from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import run_sqlite_write
from app.models import XbrlFiling, XbrlShareholderFiling
from app.xbrl.parser import ParsedPackage
from app.xbrl.presentation_backfill import Fetch, ZipGone, ZipUnavailable, edinet_fetcher
from app.xbrl.shareholders import keep_shareholder_fact, normalize_shareholders, refresh_versions
from app.xbrl.store import parse_zip, store_facts

PROGRESS_EVERY = 500


class _NoTable(Exception):
    pass


def _say(line: str) -> None:
    print(line, flush=True)


def missing_filings(db: Session, *, code: str | None = None) -> list[int]:
    F = XbrlFiling
    q = select(F.id).where(
        F.source == "edinet", F.parse_status == "parsed",
        or_(F.doc_type.in_(("annual", "semiannual")), F.period_type.is_(None), F.period_type == "Q2"),
        F.id.not_in(select(XbrlShareholderFiling.filing_id)),
    )
    if code:
        q = q.where(F.code == code)
    return list(db.scalars(q.order_by(F.submitted_at.desc(), F.id.desc())))


def read_shareholders(filing: XbrlFiling, content: bytes) -> ParsedPackage:
    with TemporaryDirectory(prefix="edinet-holders-") as tmp:
        path = Path(tmp) / f"{filing.doc_id}.zip"
        path.write_bytes(content)
        pkg = parse_zip(path, title=filing.title or "", submitted_at=str(filing.submitted_at),
                        doc_id=filing.doc_id, facts_only=True)
    contexts = {c.context_ref: c for c in pkg.contexts}
    pkg.facts = [f for f in pkg.facts if keep_shareholder_fact(f, contexts.get(f.context_ref))]
    used = {f.context_ref for f in pkg.facts}
    pkg.contexts = [c for c in pkg.contexts if c.context_ref in used]
    return pkg


def fill_one(db: Session, filing_id: int, fetch: Fetch) -> str:
    filing = db.get(XbrlFiling, filing_id)
    try:
        pkg = read_shareholders(filing, fetch(filing).content)
    except (ZipGone, ZipUnavailable):
        return "no_zip"

    def write() -> None:
        store_facts(db, filing_id, pkg)
        db.flush()
        if not normalize_shareholders(db, db.get(XbrlFiling, filing_id)):
            raise _NoTable

    try:
        run_sqlite_write(db, write)
    except _NoTable:
        return "no_table"
    return "filled"


def fill_missing(db: Session, *, code: str | None = None, fetch: Fetch | None = None,
                 report: Callable[[str], None] = _say) -> Counter:
    fetch = fetch or edinet_fetcher(db, None)
    ids = missing_filings(db, code=code)
    report(f"edinet shareholders fill docs={len(ids)}")
    counts: Counter = Counter()
    for n, filing_id in enumerate(ids, 1):
        try:
            counts[fill_one(db, filing_id, fetch)] += 1
        except Exception as exc:
            db.rollback()
            counts["errors"] += 1
            report(f"edinet shareholders fill error id={filing_id} err={exc!r}"[:500])
        db.expunge_all()
        if n % PROGRESS_EVERY == 0:
            report(f"edinet shareholders fill {n}/{len(ids)} {dict(counts)}")
    refresh_versions(db)
    return counts
