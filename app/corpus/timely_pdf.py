from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.corpus import JST
from app.corpus.timely import DISCLOSURE_NO, Notice, Stop, pdf_path, save
from app.models import BriefingDocument, Stock, TdnetDisclosure, TdnetPdfDocument, XbrlDocument, XbrlFiling

ORDINARY = "011"
JAPANESE = re.compile(r"[ぁ-んァ-ヶ一-鿿]")
MAX_FAILED_IN_A_ROW = 5


def unsaved(db: Session, dest: Path, since: date) -> list[Notice]:
    T, F, P, B = TdnetDisclosure, XbrlFiling, TdnetPdfDocument, BriefingDocument
    q = (select(T.disclosure_no, T.code, T.title, T.disclosed_at, T.pdf_name)
         .join(Stock, Stock.code == T.code)
         .where(Stock.product_category == ORDINARY, T.code.like("____0"), T.title.is_not(None),
                T.disclosed_at >= datetime.combine(since, datetime.min.time()),
                ~exists().where(F.source == "tdnet", F.disclosure_no == T.disclosure_no, XbrlDocument.filing_id == F.id),
                ~exists().where(P.disclosure_no == T.disclosure_no, P.status == "ok", P.html_gz.is_not(None)))
         .order_by(T.disclosed_at.desc(), T.disclosure_no.desc()))
    briefings = {doc_id[-DISCLOSURE_NO:] for doc_id in
                 db.scalars(select(B.document_id).where(B.source.in_(("tdnet", "irbank"))))}
    found = (Notice(no, code, title, at.replace(tzinfo=JST), (), pdf_name)
             for no, code, title, at, pdf_name in db.execute(q) if no not in briefings and JAPANESE.search(title))
    return [n for n in found if not pdf_path(dest, n).is_file()]


@dataclass
class Counts:
    saved: int = 0
    missing: int = 0
    failed: int = 0
    stopped: str = "done"

    def line(self, listed: int) -> str:
        left = listed - self.saved - self.missing - self.failed
        return (f"stopped={self.stopped} listed={listed} saved={self.saved} missing={self.missing} "
                f"failed={self.failed} left={left}")


def save_all(notices: list[Notice], fetch: Callable[[Notice], bytes | None], dest: Path, misses: dict[str, str],
             *, log: Callable[[str], None] = print) -> Counts:
    counts = Counts()
    in_a_row: dict[str, str] = {}
    for n in notices:
        try:
            data = fetch(n)
        except Stop as exc:
            counts.stopped = str(exc)
            break
        except Exception as exc:
            counts.failed += 1
            in_a_row[n.no] = f"{type(exc).__name__}: {exc}"
            log(f"fail {n.code} {n.no} {n.title}: {in_a_row[n.no]}")
            if len(in_a_row) == MAX_FAILED_IN_A_ROW:
                counts.stopped = "failed_in_a_row"
                return counts
            continue
        misses.update(in_a_row)
        in_a_row.clear()
        if data is None:
            counts.missing += 1
            misses[n.no] = "404"
            log(f"missing {n.code} {n.no} {n.title}")
            continue
        save(pdf_path(dest, n), data)
        counts.saved += 1
        log(f"saved {n.code} {n.published_at:%Y-%m-%d %H:%M} {n.no} {len(data)} {n.title}")
    misses.update(in_a_row)
    return counts
