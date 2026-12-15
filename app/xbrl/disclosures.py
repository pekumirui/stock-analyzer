from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import upsert
from app.models import TdnetDisclosure
from app.xbrl.codes import jq_lookup_code

ORIGINS: tuple[str, ...] = tuple(TdnetDisclosure.__table__.c.origin.type.enums)
RANK = {origin: i for i, origin in enumerate(ORIGINS)}
FILLED = ("title", "pdf_name", "xbrl_name")
NO_LEN = 14
_NO_RE = re.compile(rf"\d{{{NO_LEN}}}")
_NAME_RE = re.compile(rf"[0-9A-Za-z]{{4}}\d{{{NO_LEN}}}")
_CHUNK = 500


@dataclass(frozen=True)
class Disclosure:
    disclosure_no: str
    code: str
    disclosed_at: datetime
    title: str | None
    pdf_name: str | None
    xbrl_name: str | None
    origin: str


def disclosure(no: str, code: str, at: datetime, title: str | None, origin: str, *,
               pdf_name: str | None = None, xbrl_name: str | None = None) -> Disclosure | None:
    if not _NO_RE.fullmatch(no or "") or not code:
        return None
    return Disclosure(no, code, at.replace(second=0, microsecond=0, tzinfo=None),
                      (title or "").strip() or None, pdf_name, xbrl_name, origin)


def file_stem(url_or_name: str | None) -> str | None:
    stem = (url_or_name or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem if _NAME_RE.fullmatch(stem) else None


def from_list_row(row: dict) -> Disclosure | None:
    pdf, zip_ = file_stem(row.get("document_url")), file_stem(row.get("url_xbrl"))
    no = (pdf or zip_ or "")[-NO_LEN:]
    return disclosure(no, jq_lookup_code(str(row.get("company_code") or "")),
                      datetime.fromisoformat(str(row["pubdate"])), row.get("title"), "tdnet_list",
                      pdf_name=pdf, xbrl_name=zip_ if zip_ and zip_.endswith(no) else None)


def merge(old: Disclosure | None, new: Disclosure) -> Disclosure:
    if old is None:
        return new
    hi, lo = (new, old) if RANK[new.origin] <= RANK[old.origin] else (old, new)
    return replace(hi, **{f: getattr(hi, f) or getattr(lo, f) for f in FILLED})


def _stored(db: Session, nos: list[str]) -> dict[str, Disclosure]:
    out: dict[str, Disclosure] = {}
    for i in range(0, len(nos), _CHUNK):
        for row in db.scalars(select(TdnetDisclosure).where(TdnetDisclosure.disclosure_no.in_(nos[i:i + _CHUNK]))):
            out[row.disclosure_no] = Disclosure(row.disclosure_no, row.code, row.disclosed_at, row.title,
                                                row.pdf_name, row.xbrl_name, row.origin)
    return out


def store(db: Session, rows: Iterable[Disclosure]) -> int:
    incoming: dict[str, Disclosure] = {}
    for row in rows:
        incoming[row.disclosure_no] = merge(incoming.get(row.disclosure_no), row)
    stored = _stored(db, sorted(incoming))
    changed = [m for no, d in incoming.items() if (m := merge(stored.get(no), d)) != stored.get(no)]
    upsert(db, TdnetDisclosure, [asdict(d) for d in changed], commit=False)
    return len(changed)
