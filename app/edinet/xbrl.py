from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import XBRL_CACHE_DIR
from app.edinet.archive import download
from app.edinet.client import is_not_found, reraise
from app.edinet.geo_regions import delete_geo, store_geo
from app.edinet.major_customers import delete_customers, store_customers
from app.edinet_wrapper.enums import Ordinance
from app.models import EdinetDocument, XbrlFiling, XbrlFinancial, XbrlSegment
from app.xbrl.context import ParsedContext, classify_title
from app.xbrl.geo_regions import read_geo
from app.xbrl.major_customers import read_customers
from app.xbrl.normalize import normalize_filing
from app.xbrl.parser import ParsedFact
from app.xbrl.segments import is_segment_context
from app.xbrl.shareholders import delete_shareholders, keep_shareholder_fact, refresh_versions
from app.xbrl.store import mark_failed, parse_zip_into_filing

if TYPE_CHECKING:
    from app.edinet_wrapper import EdinetClient

SOURCE = "edinet"
ANNUAL = ("120", "130")
SEMIANNUAL = ("160", "170")
QUARTERLY = ("140", "150")
DEFAULT_DOC_TYPES = ANNUAL + SEMIANNUAL + QUARTERLY
AMENDMENTS = ("130", "150", "170")
DEI_KEY = "jpdei_cor"
CRP_KEY = "jpcrp_cor"
_QUARTER_RE = re.compile(r"第([123])四半期")


def title_meta(doc_type_code: str, description: str | None) -> dict:
    meta = classify_title(description or "")
    if doc_type_code in ANNUAL:
        meta.update(doc_type="annual", period_type="FY")
    elif doc_type_code in SEMIANNUAL:
        meta.update(doc_type="semiannual", period_type="Q2")
    elif doc_type_code in QUARTERLY:
        m = _QUARTER_RE.search(unicodedata.normalize("NFKC", description or ""))
        meta.update(doc_type="quarterly", period_type=f"Q{m[1]}" if m else None)
    meta["is_amendment"] = doc_type_code in AMENDMENTS
    meta["accounting_standard"] = None
    return meta


def keep_fact(fact: ParsedFact, ctx: ParsedContext | None) -> bool:
    if ctx is None:
        return False
    if fact.namespace_key == DEI_KEY:
        return True
    if ctx.relative_period == "prior1" and ctx.start_date is not None and is_segment_context(ctx):
        return fact.value_num is not None
    if ctx.relative_period != "current":
        return not ctx.has_dimensions and fact.namespace_key != CRP_KEY and fact.value_num is not None
    if ctx.only_consol_dimensions() or is_segment_context(ctx):
        return True
    return keep_shareholder_fact(fact, ctx)


def pending_documents(
    db: Session,
    *,
    doc_types: tuple[str, ...] = DEFAULT_DOC_TYPES,
    start: date | None = None,
    end: date | None = None,
    code: str | None = None,
    doc_id: str | None = None,
    retry_failed: bool = False,
    reparse: bool = False,
    limit: int | None = None,
) -> list[EdinetDocument]:
    T = EdinetDocument
    q = (select(T)
         .where(T.code.is_not(None), T.doc_type_code.in_(doc_types), T.xbrl_flag.is_(True),
                T.withdrawal_status != "2", T.disclosure_status.in_(("0",)),
                T.doc_info_edit_status != "1",
                or_(T.ordinance_code.is_(None), T.ordinance_code != Ordinance.SPECIFIED_SECURITIES))
         .order_by(T.file_date.desc(), T.seq_number))
    if start:
        q = q.where(T.file_date >= start)
    if end:
        q = q.where(T.file_date <= end)
    if code:
        q = q.where(T.code == code)
    if doc_id:
        q = q.where(T.doc_id == doc_id)
    docs = db.scalars(q).all()
    status = dict(db.execute(
        select(XbrlFiling.doc_id, XbrlFiling.parse_status).where(XbrlFiling.source == SOURCE)
    ).all())
    out, seen = [], set()
    for d in docs:
        if d.doc_id in seen:
            continue
        seen.add(d.doc_id)
        st = status.get(d.doc_id)
        if st in ("parsed", "skipped") and not reparse:
            continue
        if st == "failed" and not (retry_failed or reparse):
            continue
        out.append(d)
        if limit and len(out) >= limit:
            break
    return out


def withdrawn_filings(db: Session) -> list[XbrlFiling]:
    T = EdinetDocument
    gone = set(db.scalars(
        select(T.doc_id).where((T.withdrawal_status == "2") | (T.disclosure_status == "2"))
    ))
    if not gone:
        return []
    return db.scalars(
        select(XbrlFiling).where(XbrlFiling.source == SOURCE, XbrlFiling.doc_id.in_(gone),
                                 XbrlFiling.parse_status == "parsed")
    ).all()


def retract(db: Session, filing: XbrlFiling) -> None:
    from app.xbrl.store import delete_filing_payload

    db.query(XbrlFinancial).filter_by(filing_id=filing.id).delete()
    db.query(XbrlSegment).filter_by(filing_id=filing.id).delete()
    delete_geo(db, filing.id)
    delete_customers(db, filing.id)
    delete_shareholders(db, filing.id)
    delete_filing_payload(db, filing.id)
    filing.parse_status = "skipped"
    filing.parse_error = "withdrawn"
    db.commit()


def _jst_naive(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def store_missing(db: Session, doc: EdinetDocument, exc: BaseException) -> None:
    meta = title_meta(doc.doc_type_code or "", doc.doc_description)
    filing = db.query(XbrlFiling).filter_by(source=SOURCE, doc_id=doc.doc_id).one_or_none()
    if filing is None:
        filing = XbrlFiling(
            code=doc.code, source=SOURCE, doc_id=doc.doc_id, raw_path=f"edinet:{doc.doc_id}",
            submitted_at=doc.submit_datetime or datetime.combine(doc.file_date, datetime.min.time()),
            title=doc.doc_description, doc_type=meta["doc_type"] or "other",
            period_type=meta["period_type"], is_amendment=meta["is_amendment"],
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(filing)
        db.flush()
    mark_failed(db, filing, exc)


def ingest_document(db: Session, client: EdinetClient, doc: EdinetDocument,
                    cache_dir: Path | None = None) -> str:
    from app.edinet_wrapper import DocumentFileType

    with TemporaryDirectory(prefix="edinet-xbrl-") as tmp:
        zip_path = Path(tmp) / f"{doc.doc_id}.zip"
        try:
            content = download(db, client, doc, DocumentFileType.MAIN).content
            zip_path.write_bytes(content)
        except Exception as exc:
            reraise(exc)
            if is_not_found(exc):
                store_missing(db, doc, exc)
                print(f"edinet xbrl missing doc_id={doc.doc_id} code={doc.code} err={exc}", flush=True)
                return "missing"
            print(f"edinet xbrl download-failed doc_id={doc.doc_id} code={doc.code} err={exc}", flush=True)
            return "error"
        sha = hashlib.sha256(content).hexdigest()
        try:
            filing = parse_zip_into_filing(
                db,
                zip_path=zip_path,
                code=doc.code,
                doc_id=doc.doc_id,
                title=doc.doc_description or "",
                raw_path=f"edinet:{doc.doc_id}",
                raw_sha256=sha,
                submitted_at=_jst_naive(doc.submit_datetime),
                cache_dir=Path(cache_dir or XBRL_CACHE_DIR),
                source=SOURCE,
                title_meta=title_meta(doc.doc_type_code or "", doc.doc_description),
                keep_fact=keep_fact,
            )
        except Exception as exc:
            filing = db.query(XbrlFiling).filter_by(source=SOURCE, doc_id=doc.doc_id).one_or_none()
            if filing is not None:
                mark_failed(db, filing, exc)
            print(f"edinet xbrl failed doc_id={doc.doc_id} code={doc.code} err={exc}", flush=True)
            return "error"
    if filing.parse_status != "parsed":
        print(f"edinet xbrl {filing.parse_status} doc_id={doc.doc_id} code={doc.code} "
              f"err={filing.parse_error}", flush=True)
        return filing.parse_status
    try:
        stats = normalize_filing(db, filing)
        if doc.doc_type_code in ANNUAL:
            stats["geo"] = store_geo(db, filing, read_geo(content))
            stats["customers"] = store_customers(db, filing, read_customers(content))
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"edinet xbrl normalize-failed doc_id={doc.doc_id} code={doc.code} err={exc}", flush=True)
        return "error"
    missing = stats.get("missing_required") or []
    print(f"edinet xbrl parsed doc_id={doc.doc_id} code={doc.code} type={doc.doc_type_code} "
          f"std={filing.accounting_standard} items={stats.get('upserted')} segs={stats.get('segments')}"
          f" holders={stats.get('shareholders', 0)}"
          + (f" geo={stats['geo']}" if "geo" in stats else "")
          + (f" customers={stats['customers']}" if "customers" in stats else "")
          + (f" missing={missing}" if missing else ""), flush=True)
    return "parsed"


def run(db: Session, client: EdinetClient, docs: list[EdinetDocument]) -> dict:
    out = {"parsed": 0, "skipped": 0, "failed": 0, "missing": 0, "errors": 0, "retracted": 0,
           "refreshed": 0}
    for filing in withdrawn_filings(db):
        retract(db, filing)
        print(f"edinet xbrl retracted doc_id={filing.doc_id} code={filing.code}", flush=True)
        out["retracted"] += 1
    for doc in docs:
        st = ingest_document(db, client, doc)
        if st == "parsed":
            out["parsed"] += 1
        elif st == "skipped":
            out["skipped"] += 1
        elif st == "failed":
            out["failed"] += 1
        elif st == "missing":
            out["missing"] += 1
        else:
            out["errors"] += 1
    out["refreshed"] = refresh_versions(db)
    return out
