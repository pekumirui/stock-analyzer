from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import String, exists, func, or_, tuple_, type_coerce

from ..models import MonthlyPublication, MonthlyValue, XbrlFiling
from ..point_in_time import visible_sql

_JST = ZoneInfo("Asia/Tokyo")

BASIS = ("tdnet", "ir_page", "manual", "first_seen", "unknown")
REASONS = ("carried_history", "manual", "no_source", "no_page_date", "unspecified")
CONFIDENCE = ("exact", "estimated", "unknown")
RANK = {"unknown": 0, "first_seen": 1, "manual": 2, "ir_page": 3, "tdnet": 4}
_CONF = {"unknown": 0, "estimated": 1, "exact": 2}
_TIME_RE_LEN = (5, 8)


class PublicationError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Pub:
    basis: str
    on: date | None
    time: str | None
    reason: str | None
    ref: str | None
    confidence: str

    def as_dict(self) -> dict:
        return {
            "basis": self.basis,
            "on": self.on.isoformat() if self.on is not None else None,
            "time": self.time,
            "reason": self.reason,
            "ref": self.ref,
            "confidence": self.confidence,
        }


def unknown(reason: str, ref: str | None = None) -> Pub:
    return Pub(
        basis="unknown", on=None, time=None, reason=reason, ref=ref, confidence="unknown",
    )


def dated(
    basis: str,
    on: date,
    time: str | None = None,
    ref: str | None = None,
    confidence: str | None = None,
) -> Pub:
    if confidence is None:
        confidence = "estimated" if basis == "first_seen" else "exact"
    return Pub(
        basis=basis, on=on, time=time or None, reason=None, ref=ref, confidence=confidence,
    )


def check(pub: Pub) -> Pub:
    if pub.basis not in RANK:
        raise PublicationError(f"basis は {' / '.join(BASIS)} です。")
    if pub.confidence not in _CONF:
        raise PublicationError(f"confidence は {' / '.join(CONFIDENCE)} です。")
    if pub.basis == "unknown" and pub.confidence != "unknown":
        raise PublicationError("unknown の confidence は unknown です。")
    if pub.basis != "unknown" and pub.confidence == "unknown":
        raise PublicationError("日付がある行の confidence は exact か estimated です。")
    if pub.time is not None and (
        len(pub.time) not in _TIME_RE_LEN or pub.time[2] != ":"
        or not pub.time.replace(":", "").isdigit()
    ):
        raise PublicationError("time は HH:MM または HH:MM:SS です。")
    if pub.basis == "unknown":
        if pub.on is not None or pub.time is not None:
            raise PublicationError("unknown に日付は入れません。")
        if pub.reason not in REASONS:
            raise PublicationError(f"reason は {' / '.join(REASONS)} です。")
        return pub
    if pub.on is None:
        raise PublicationError("日付が要ります。")
    if pub.reason is not None:
        raise PublicationError("日付がある行に reason は入れません。")
    return pub


def parse_publication(raw: object) -> Pub:
    if raw is None:
        return check(unknown("unspecified"))
    if not isinstance(raw, dict):
        raise PublicationError("publication はオブジェクトです。")
    basis = raw.get("basis")
    if not isinstance(basis, str):
        raise PublicationError(f"basis は {' / '.join(BASIS)} です。")
    on = _parse_on(raw.get("on"))
    clock = _parse_time(raw.get("time"))
    reason = raw.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise PublicationError("reason は文字列です。")
    ref = raw.get("ref")
    if ref is not None and (not isinstance(ref, str) or len(ref) > 240):
        raise PublicationError("ref は 240 字までの文字列です。")
    confidence = raw.get("confidence")
    if confidence is None:
        confidence = "unknown" if basis == "unknown" else (
            "estimated" if basis == "first_seen" else "exact"
        )
    if not isinstance(confidence, str):
        raise PublicationError(f"confidence は {' / '.join(CONFIDENCE)} です。")
    if basis == "unknown":
        if on is not None or clock is not None:
            raise PublicationError("unknown に日付は入れません。")
        return check(Pub(
            basis="unknown", on=None, time=None,
            reason=reason if isinstance(reason, str) else None,
            ref=ref, confidence="unknown",
        ))
    return check(Pub(
        basis=basis, on=on, time=clock,
        reason=reason if isinstance(reason, str) else None,
        ref=ref, confidence=confidence,
    ))


def _parse_on(raw: object) -> date | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise PublicationError("on は YYYY-MM-DD です。")
    try:
        got = date.fromisoformat(raw)
    except ValueError as exc:
        raise PublicationError("on は YYYY-MM-DD です。") from exc
    if got.isoformat() != raw:
        raise PublicationError("on は YYYY-MM-DD です。")
    return got


def _parse_time(raw: object) -> str | None:
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise PublicationError("time は HH:MM または HH:MM:SS です。")
    if len(raw) == 5:
        raw = raw + ":00"
    if len(raw) != 8 or raw[2] != ":" or raw[5] != ":":
        raise PublicationError("time は HH:MM または HH:MM:SS です。")
    hh, mm, ss = raw.split(":")
    if not (hh.isdigit() and mm.isdigit() and ss.isdigit()):
        raise PublicationError("time は HH:MM または HH:MM:SS です。")
    if not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59 and 0 <= int(ss) <= 59):
        raise PublicationError("time は HH:MM または HH:MM:SS です。")
    return raw


def better(current: Pub, incoming: Pub) -> Pub:
    if _CONF[current.confidence] != _CONF[incoming.confidence]:
        return current if _CONF[current.confidence] > _CONF[incoming.confidence] else incoming
    if current.confidence == "unknown":
        return current
    assert current.on is not None and incoming.on is not None
    if current.on != incoming.on:
        return current if current.on < incoming.on else incoming
    if RANK[current.basis] != RANK[incoming.basis]:
        return current if RANK[current.basis] > RANK[incoming.basis] else incoming
    if bool(current.time) != bool(incoming.time):
        return current if current.time else incoming
    return current


def _now() -> datetime:
    return datetime.now(_JST).replace(tzinfo=None)


def _from_row(row: MonthlyPublication) -> Pub:
    return Pub(
        basis=row.basis,
        on=row.published_on,
        time=row.published_time,
        reason=row.unknown_reason,
        ref=row.source_ref,
        confidence=row.confidence,
    )


def _write(row: MonthlyPublication, pub: Pub, now: datetime) -> None:
    row.published_on = pub.on
    row.published_time = pub.time
    row.basis = pub.basis
    row.unknown_reason = pub.reason
    row.source_ref = pub.ref
    row.confidence = pub.confidence
    row.recorded_at = now


def note(db, code: str, year: int, month: int, pub: Pub) -> str:
    check(pub)
    db.flush()
    row = db.get(MonthlyPublication, (code, year, month))
    now = _now()
    if row is None:
        db.add(MonthlyPublication(
            code=code, year=year, month=month,
            published_on=pub.on, published_time=pub.time, basis=pub.basis,
            unknown_reason=pub.reason, source_ref=pub.ref, confidence=pub.confidence,
            recorded_at=now,
        ))
        return "insert"
    chosen = better(_from_row(row), pub)
    if (
        chosen.basis == row.basis
        and chosen.on == row.published_on
        and chosen.time == row.published_time
        and chosen.reason == row.unknown_reason
        and chosen.ref == row.source_ref
        and chosen.confidence == row.confidence
    ):
        return "keep"
    _write(row, chosen, now)
    return "replace"


def value_months(db, code: str) -> set[tuple[int, int]]:
    db.flush()
    rows = (
        db.query(MonthlyValue.year, MonthlyValue.month)
        .filter(MonthlyValue.code == code)
        .distinct()
        .all()
    )
    return {(int(year), int(month)) for year, month in rows}


def drop(db, code: str, year: int, month: int) -> None:
    row = db.get(MonthlyPublication, (code, year, month))
    if row is not None:
        db.delete(row)


def _drop_gone(db, code: str, before: set[tuple[int, int]], after: set[tuple[int, int]]) -> None:
    for year, month in before - after:
        drop(db, code, year, month)


def record_written(
    db, code: str, before: set[tuple[int, int]], pub: Pub, newest: tuple[int, int] | None,
    month_pubs: dict[tuple[int, int], Pub] | None = None,
) -> None:
    check(pub)
    owned = {ym: check(extra) for ym, extra in (month_pubs or {}).items()}
    after = value_months(db, code)
    _drop_gone(db, code, before, after)
    history = unknown("carried_history", pub.ref)
    for year, month in after - before:
        key = (year, month)
        if key == newest:
            chosen = pub
        elif key in owned:
            chosen = owned[key]
        else:
            chosen = history
        note(db, code, year, month, chosen)


class NoMonthValues(PublicationError):
    pass


def _has_value(db, code: str, year: int, month: int) -> bool:
    db.flush()
    return (
        db.query(MonthlyValue.code)
        .filter(
            MonthlyValue.code == code,
            MonthlyValue.year == year,
            MonthlyValue.month == month,
        )
        .first()
        is not None
    )


def _same_day_clock(row: MonthlyPublication, pub: Pub) -> bool:
    return (
        pub.confidence == "exact"
        and pub.on is not None
        and pub.on == row.published_on
        and not row.published_time
        and bool(pub.time)
    )


def assign(db, code: str, year: int, month: int, pub: Pub, *, override: bool = False) -> str:
    check(pub)
    if not _has_value(db, code, year, month):
        raise NoMonthValues("その月の値がありません。")
    row = db.get(MonthlyPublication, (code, year, month))
    if row is not None and row.confidence == "exact" and not override:
        if _same_day_clock(row, pub):
            _write(row, replace(_from_row(row), time=pub.time), _now())
            return "replace"
        return "keep"
    if row is not None and override:
        _write(row, check(pub), _now())
        return "replace"
    return note(db, code, year, month, pub)


def record_manual(db, code: str, before: set[tuple[int, int]]) -> None:
    after = value_months(db, code)
    _drop_gone(db, code, before, after)
    manual = unknown("manual")
    for year, month in after - before:
        note(db, code, year, month, manual)


_VISIBLE = ("exact", "estimated")
ASSUMED_MARGIN_DAYS = 3


def _publication_payload(row) -> dict:
    return {
        "date": row.published_on.isoformat(),
        "confidence": row.confidence,
        "year": row.year,
        "month": row.month,
    }


def readable_by(as_of: datetime):
    p = MonthlyPublication
    stamp = type_coerce(p.published_on, String) + " " + func.coalesce(p.published_time, "00:00:00")
    return visible_sql(stamp, as_of)


def month_readable_by(as_of: datetime, assumed: list[tuple[str, int, int]] | None = None):
    p = MonthlyPublication
    dated = (
        exists()
        .where(p.code == MonthlyValue.code, p.year == MonthlyValue.year, p.month == MonthlyValue.month,
               readable_by(as_of))
    )
    if not assumed:
        return dated
    return or_(dated, tuple_(MonthlyValue.code, MonthlyValue.year, MonthlyValue.month).in_(assumed))


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def assumed_months(db, as_of: datetime, codes: list[str] | None = None) -> list[tuple[str, int, int]]:
    p = MonthlyPublication
    q = db.query(p.code, p.year, p.month).filter(p.published_on.is_(None))
    if codes is not None:
        if not codes:
            return []
        q = q.filter(p.code.in_(codes))
    open_rows = q.all()
    if not open_rows:
        return []
    owners = sorted({r.code for r in open_rows})
    fy_months: dict[str, set[int]] = defaultdict(set)
    for code, fy_end in (db.query(XbrlFiling.code, XbrlFiling.fiscal_year_end)
                         .filter(XbrlFiling.code.in_(owners), XbrlFiling.period_type == "FY",
                                 XbrlFiling.fiscal_year_end.isnot(None))
                         .distinct()):
        fy_months[code].add(fy_end.month)
    lags: dict[tuple[str, bool], int] = {}
    for r in (db.query(p.code, p.year, p.month, p.published_on)
              .filter(p.code.in_(owners), p.confidence == "exact", p.published_on.isnot(None))):
        key = (r.code, r.month in fy_months[r.code])
        lag = (r.published_on - _month_end(r.year, r.month)).days
        lags[key] = max(lags.get(key, lag), lag)
    out = []
    for r in open_rows:
        lag = lags.get((r.code, r.month in fy_months[r.code]))
        if lag is None:
            continue
        wait = lag + ASSUMED_MARGIN_DAYS + 1
        if datetime.combine(_month_end(r.year, r.month) + timedelta(days=wait), time()) <= as_of:
            out.append((r.code, r.year, r.month))
    return out


def _visible_publication_rows(
    db, *, code: str | None = None, codes: list[str] | None = None, as_of: datetime | None = None,
):
    q = db.query(
        MonthlyPublication.code,
        MonthlyPublication.year,
        MonthlyPublication.month,
        MonthlyPublication.published_on,
        MonthlyPublication.confidence,
    ).filter(
        MonthlyPublication.confidence.in_(_VISIBLE),
        MonthlyPublication.published_on.isnot(None),
    )
    if as_of is not None:
        q = q.filter(readable_by(as_of))
    if code is not None:
        q = q.filter(MonthlyPublication.code == code)
    elif codes is not None:
        if not codes:
            return []
        q = q.filter(MonthlyPublication.code.in_(codes))
    return q.all()


def latest_visible_publications(
    db, codes: list[str], *, as_of: datetime | None = None,
) -> dict[str, dict]:
    best = {}
    for row in _visible_publication_rows(db, codes=codes, as_of=as_of):
        prev = best.get(row.code)
        if prev is None or (row.year, row.month) > (prev.year, prev.month):
            best[row.code] = row
    return {code: _publication_payload(row) for code, row in best.items()}


def visible_publication_marks(db, code: str) -> list[dict]:
    rows = _visible_publication_rows(db, code=code)
    rows.sort(key=lambda r: (r.published_on, r.year, r.month))
    return [_publication_payload(r) for r in rows]
