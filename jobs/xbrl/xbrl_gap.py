from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import exists
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import Statement, Stock, TdnetDisclosure, XbrlFiling, XbrlFinancial, XbrlJobRun
from app.point_in_time import readable_on
from app.xbrl.jobs import filings_pending_normalize
from jobs.xbrl.tdnet_xbrl_r2 import should_skip_infra_fund

JST = timezone(timedelta(hours=9))
LOOKBACK_DAYS = 30
GRACE = timedelta(hours=2)
CODES_SHOWN = 10
REPORT_DOC_TYPES = ("annual", "quarterly", "semiannual")


@dataclass(frozen=True)
class Missing:
    disclosure_no: str
    code: str
    day: date
    listed: bool


def _codes(codes: Iterable[str]) -> str:
    names = sorted(set(codes))
    more = f",+{len(names) - CODES_SHOWN}" if len(names) > CODES_SHOWN else ""
    return ",".join(names[:CODES_SHOWN]) + more


def missing_filings(db: Session, now: datetime) -> list[Missing]:
    since, until = now - timedelta(days=LOOKBACK_DAYS), now - GRACE
    stocks = {
        code for code, category, name in db.query(Stock.code, Stock.product_category, Stock.name)
        if not should_skip_infra_fund(category, name)
    }
    T, S = TdnetDisclosure, Statement
    listed = (
        db.query(T.disclosure_no, T.code, T.disclosed_at)
        .filter(T.xbrl_name.isnot(None), T.disclosed_at >= since)
        .filter(~exists().where(XbrlFiling.disclosure_no == T.disclosure_no))
    )
    reported = (
        db.query(S.disclosure_no, S.code, S.disclosed_date, S.disclosed_time)
        .filter(S.disclosed_date >= since.date())
        .filter(~exists().where(XbrlFiling.disclosure_no == S.disclosure_no))
    )
    found = {no: Missing(no, code, at.date(), True) for no, code, at in listed if code in stocks and at <= until}
    for no, code, day, clock in reported:
        if no not in found and code in stocks and readable_on(day, clock) <= until:
            found[no] = Missing(no, code, day, False)
    return list(found.values())


def missing_lines(missing: Iterable[Missing]) -> list[str]:
    days: dict[date, list[Missing]] = defaultdict(list)
    for m in missing:
        days[m.day].append(m)
    return [
        f"gap xbrl missing day={day.isoformat()} filings={len(ms)} "
        f"unlisted={sum(not m.listed for m in ms)} codes={_codes(m.code for m in ms)}"
        for day, ms in sorted(days.items())
    ]


def stuck_filings(db: Session) -> list[XbrlFiling]:
    last = (
        db.query(XbrlJobRun.started_at).filter_by(job_name="normalize", status="success")
        .order_by(XbrlJobRun.id.desc()).limit(1).scalar()
    )
    if last is None:
        return []
    return [f for f in filings_pending_normalize(db) if f.parsed_at is not None and f.parsed_at < last]


def empty_reports(db: Session, now: datetime) -> list[XbrlFiling]:
    F = XbrlFiling
    return (
        db.query(F)
        .filter(F.source == "tdnet", F.parse_status == "parsed", F.doc_type.in_(REPORT_DOC_TYPES))
        .filter(F.submitted_at >= now - timedelta(days=LOOKBACK_DAYS), F.submitted_at <= now - GRACE)
        .filter(~exists().where(XbrlFinancial.filing_id == F.id))
        .order_by(F.submitted_at)
        .all()
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="取り込めていない決算短信と、正規化が終わらない・空になった書類を数えて出す")
    ap.add_argument("--now", type=datetime.fromisoformat, default=datetime.now(JST).replace(tzinfo=None),
                    help="この時刻（JST）に流したものとして数える")
    args = ap.parse_args(argv)
    db = SessionLocal()
    try:
        missing = missing_filings(db, args.now)
        stuck = stuck_filings(db)
        empty = empty_reports(db, args.now)
        for line in missing_lines(missing):
            print(line, flush=True)
        if stuck:
            print(f"gap xbrl stuck filings={len(stuck)} codes={_codes(f.code for f in stuck)}", flush=True)
        for f in empty:
            print(f"gap xbrl empty doc_id={f.doc_id} code={f.code} submitted={f.submitted_at:%Y-%m-%dT%H:%M}", flush=True)
        print(f"xbrl_gap done missing={len(missing)} stuck={len(stuck)} empty={len(empty)}", flush=True)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
