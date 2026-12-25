from __future__ import annotations

from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import DailyPrice

PRIOR_DAYS = 5
MIN_RATIO = 0.5


_ROWS = func.count()
_CAPS = func.count(DailyPrice.market_cap)


def prior_counts(db: Session, day: date, counted=_ROWS) -> list[int]:
    rows = (
        db.query(DailyPrice.date, counted)
        .filter(DailyPrice.date < day)
        .group_by(DailyPrice.date)
        .order_by(DailyPrice.date.desc())
        .limit(PRIOR_DAYS)
        .all()
    )
    return sorted(int(n) for _, n in rows)


def is_short(count: int, counts: list[int]) -> bool:
    return bool(counts) and count < counts[len(counts) // 2] * MIN_RATIO


def _caps_gap(db: Session, day: date) -> tuple[int, int, list[int]] | None:
    priced, capped = db.query(_ROWS, _CAPS).filter(DailyPrice.date == day).one()
    counts = prior_counts(db, day, _CAPS)
    return (priced, capped, counts) if is_short(capped, counts) else None


def missing_caps(db: Session, day: date) -> int:
    gap = _caps_gap(db, day)
    return gap[0] if gap else 0


def price_gap_line(db: Session, day: date, *, zero_is_gap: bool) -> str | None:
    if day.weekday() >= 5:
        return None
    count = int(db.query(func.count()).filter(DailyPrice.date == day).scalar() or 0)
    if count == 0 and not zero_is_gap:
        return None
    counts = prior_counts(db, day)
    if is_short(count, counts):
        return _gap_line("gap daily_prices", day, count, counts)
    gap = _caps_gap(db, day)
    if gap:
        return _gap_line("gap daily_prices market_cap", day, gap[1], gap[2])
    return None


def _gap_line(head: str, day: date, count: int, counts: list[int]) -> str:
    return (f"{head} date={day.isoformat()} count={count} "
            f"prior_median={counts[len(counts) // 2]} prior_days={len(counts)}")


def report_price_gap(db: Session, day: date, *, zero_is_gap: bool) -> str | None:
    if zero_is_gap:
        db.rollback()
    line = price_gap_line(db, day, zero_is_gap=zero_is_gap)
    if line:
        print(line, flush=True)
    return line
