from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db import run_sqlite_write, upsert
from app.edinet.client import reraise
from app.models import EdinetDocument, EdinetFiler, EdinetListDay, Stock

if TYPE_CHECKING:
    from app.edinet_wrapper import DocumentEntry, DocumentList, EdinetClient

JST = ZoneInfo("Asia/Tokyo")
MAX_LOOKBACK_DAYS = 10 * 365 + 7
DEFAULT_WINDOW_DAYS = 7
PLACEHOLDER_SEC_CODE = "00000"
_KEEP_ON_NULL = (
    "edinet_code", "sec_code", "jcn", "filer_name", "fund_code", "ordinance_code",
    "form_code", "doc_type_code", "period_start", "period_end", "submit_datetime",
    "doc_description", "issuer_edinet_code", "subject_edinet_code",
    "subsidiary_edinet_codes", "current_report_reasons", "parent_doc_id", "ope_datetime",
)


def now_jst() -> datetime:
    return datetime.now(JST).replace(tzinfo=None)


def _naive_jst(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(JST).replace(tzinfo=None)
    return dt


class CodeLookup:
    def __init__(self, stock_codes: set[str], edinet_to_sec: dict[str, str]):
        self.stock_codes = stock_codes
        self.edinet_to_sec = edinet_to_sec

    @classmethod
    def load(cls, db: Session) -> CodeLookup:
        codes = set(db.scalars(select(Stock.code)))
        e2s = dict(db.execute(
            select(EdinetFiler.edinet_code, EdinetFiler.sec_code)
            .where(EdinetFiler.sec_code.is_not(None))
        ).all())
        return cls(codes, e2s)

    def code_for(self, sec_code: str | None, edinet_code: str | None) -> str | None:
        if sec_code and sec_code in self.stock_codes:
            return sec_code
        sec = self.edinet_to_sec.get(edinet_code or "")
        if sec and sec in self.stock_codes:
            return sec
        return None


def entry_row(entry: DocumentEntry, fetched_at: datetime) -> dict:
    return {
        "file_date": entry.file_date,
        "seq_number": entry.seq_number,
        "doc_id": entry.doc_id,
        "edinet_code": entry.edinet_code,
        "sec_code": entry.sec_code,
        "jcn": entry.jcn,
        "filer_name": entry.filer_name,
        "fund_code": entry.fund_code,
        "ordinance_code": entry.ordinance_code,
        "form_code": entry.form_code,
        "doc_type_code": entry.doc_type_code,
        "period_start": entry.period_start,
        "period_end": entry.period_end,
        "submit_datetime": _naive_jst(entry.submit_datetime),
        "doc_description": entry.doc_description,
        "issuer_edinet_code": entry.issuer_edinet_code,
        "subject_edinet_code": entry.subject_edinet_code,
        "subsidiary_edinet_codes": ",".join(entry.subsidiary_edinet_codes) or None,
        "current_report_reasons": ",".join(entry.current_report_reasons) or None,
        "parent_doc_id": entry.parent_doc_id,
        "ope_datetime": _naive_jst(entry.ope_datetime),
        "withdrawal_status": str(entry.withdrawal_status),
        "doc_info_edit_status": str(entry.doc_info_edit_status),
        "disclosure_status": str(entry.disclosure_status),
        "xbrl_flag": entry.has_xbrl,
        "pdf_flag": entry.has_pdf,
        "attach_doc_flag": entry.has_attachment,
        "english_doc_flag": entry.has_english,
        "csv_flag": entry.has_csv,
        "legal_status": str(entry.legal_status),
        "fetched_at": fetched_at,
    }


def upsert_documents(db: Session, rows: list[dict]) -> None:
    if not rows:
        return
    table = EdinetDocument.__table__
    ins = sqlite_insert(table)
    keys = {"file_date", "seq_number"}
    set_ = {}
    for name in rows[0]:
        if name in keys:
            continue
        if name in _KEEP_ON_NULL:
            set_[name] = func.coalesce(ins.excluded[name], table.c[name])
        else:
            set_[name] = ins.excluded[name]
    stmt = ins.on_conflict_do_update(index_elements=sorted(keys), set_=set_)
    for i in range(0, len(rows), 1000):
        db.execute(stmt, rows[i:i + 1000])


def _is_event(row) -> bool:
    return (row.withdrawal_status == "1" or row.doc_info_edit_status == "1"
            or row.disclosure_status in ("1", "3"))


def apply_events(db: Session, doc_ids: set[str]) -> int:
    if not doc_ids:
        return 0
    T = EdinetDocument
    ids = sorted(doc_ids)
    changed = 0
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        rows = db.execute(
            select(T).where(or_(T.doc_id.in_(chunk), T.parent_doc_id.in_(chunk)))
            .order_by(T.file_date, T.seq_number)
        ).scalars().all()
        for d in chunk:
            mine = [r for r in rows if r.doc_id == d]
            base = [r for r in mine if not _is_event(r)]
            if not base:
                continue
            withdrawn = any(r.withdrawal_status == "1" and r.parent_doc_id == d for r in rows)
            edited = any(r.doc_info_edit_status == "1" for r in mine)
            disc = [r.disclosure_status for r in mine if r.disclosure_status in ("1", "3")]
            for r in base:
                vals = {}
                if withdrawn and r.withdrawal_status != "2":
                    vals["withdrawal_status"] = "2"
                if edited and r.doc_info_edit_status != "2":
                    vals["doc_info_edit_status"] = "2"
                if disc:
                    want = "2" if disc[-1] == "1" else "0"
                    if r.disclosure_status != want:
                        vals["disclosure_status"] = want
                if vals:
                    db.execute(update(T).where(
                        T.file_date == r.file_date, T.seq_number == r.seq_number,
                    ).values(**vals))
                    changed += 1
    return changed


def event_targets(entries) -> set[str]:
    out = set()
    for e in entries:
        out.add(e.doc_id)
        if e.parent_doc_id:
            out.add(e.parent_doc_id)
    return out


def is_finalized(day: date, process_datetime: datetime | None, fetched_at: datetime) -> bool:
    ref = _naive_jst(process_datetime) or fetched_at
    return ref.date() > day


def store_listing(db: Session, day: date, listing: DocumentList, fetched_at: datetime) -> dict:
    entries = list(listing.results)
    rows = [entry_row(e, fetched_at) for e in entries]
    meta = listing.metadata

    def write():
        upsert_documents(db, rows)
        db.flush()
        n_events = apply_events(db, event_targets(entries))
        upsert(db, EdinetListDay, [{
            "file_date": day,
            "count": meta.count,
            "max_seq": max((e.seq_number for e in entries), default=None),
            "process_datetime": _naive_jst(meta.process_datetime),
            "finalized": is_finalized(day, meta.process_datetime, fetched_at),
            "fetched_at": fetched_at,
        }], commit=False)
        return n_events

    n_events = run_sqlite_write(db, write)
    return {"rows": len(rows), "events": n_events}


def days_to_fetch(db: Session, today: date, start: date | None = None,
                  end: date | None = None, force: bool = False) -> list[date]:
    earliest = today - timedelta(days=MAX_LOOKBACK_DAYS)
    done = dict(db.execute(select(EdinetListDay.file_date, EdinetListDay.finalized)).all())
    if start is None:
        start = today - timedelta(days=DEFAULT_WINDOW_DAYS)
        opens = [d for d, f in done.items() if not f]
        if opens:
            start = min(start, min(opens))
    end = min(end or today, today)
    start = max(start, earliest)
    out = []
    d = start
    while d <= end:
        if force or not done.get(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def ingest_days(db: Session, client: EdinetClient, days: list[date], log=print) -> dict:
    total = {"days": 0, "rows": 0, "events": 0}
    for day in days:
        try:
            listing = client.list_documents(day)
        except Exception as exc:
            reraise(exc)
            raise
        st = store_listing(db, day, listing, now_jst())
        log(f"edinet list {day.isoformat()} count={listing.metadata.count} "
            f"rows={st['rows']} events={st['events']}")
        total["days"] += 1
        for k in ("rows", "events"):
            total[k] += st[k]
    return {**total, **link_codes(db, log)}


_CODES = """
WITH cand AS (
  SELECT d.file_date, d.seq_number, d.edinet_code, d.code AS old,
         COALESCE(d.code, CASE
           WHEN d.sec_code IN (SELECT code FROM stocks) THEN d.sec_code
           WHEN f.sec_code IN (SELECT code FROM stocks) THEN f.sec_code
           WHEN d.sec_code <> :placeholder THEN d.sec_code
         END) AS code
  FROM edinet_documents d LEFT JOIN edinet_filers f ON f.edinet_code = d.edinet_code
), reused AS (
  SELECT code, GROUP_CONCAT(DISTINCT edinet_code) AS edinet_codes, COUNT(*) AS docs
  FROM cand WHERE code IS NOT NULL GROUP BY code HAVING COUNT(DISTINCT edinet_code) > 1
)
"""


def link_codes(db: Session, log=print) -> dict:
    params = {"placeholder": PLACEHOLDER_SEC_CODE}
    reused = db.execute(text(_CODES + "SELECT code, edinet_codes, docs FROM reused ORDER BY code"), params).all()
    changes = [dict(r._mapping) for r in db.execute(text(_CODES + """
        SELECT file_date, seq_number, new AS code FROM (
          SELECT file_date, seq_number, old,
                 CASE WHEN code IN (SELECT code FROM reused) THEN NULL ELSE code END AS new
          FROM cand
        ) WHERE new IS NOT old"""), params)]

    def write():
        if changes:
            db.execute(text("UPDATE edinet_documents SET code = :code "
                            "WHERE file_date = :file_date AND seq_number = :seq_number"), changes)

    run_sqlite_write(db, write)
    for r in reused:
        log(f"WARNING edinet code-reused code={r.code} edinet_codes={r.edinet_codes} docs={r.docs}")
    return {"linked": sum(c["code"] is not None for c in changes),
            "unlinked": sum(c["code"] is None for c in changes), "reused": len(reused)}
