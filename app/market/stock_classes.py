from __future__ import annotations

from datetime import date

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session

from ..models import StockClassInterval as T

BEFORE = date.min
OPEN = date.max
COLUMNS = ("sector33", "market", "scale_category", "product_category", "margin_type")


def listing_day(raw: list[dict]) -> date | None:
    days = {r["Date"] for r in raw}
    if len(days) > 1:
        raise ValueError(f"銘柄一覧の Date が 1 つでない: {sorted(days)}")
    return date.fromisoformat(days.pop()) if days else None


def last_day(db: Session) -> date | None:
    began = db.scalar(select(func.max(T.valid_from)))
    ended = db.scalar(select(func.max(T.valid_to)).where(T.valid_to < OPEN))
    return max((d for d in (began, ended) if d is not None), default=None)


def relisted_days(db: Session) -> dict[str, list[date]]:
    last_to = func.lag(T.valid_to).over(partition_by=T.code, order_by=T.valid_from).label("last_to")
    spans = select(T.code, T.valid_from, last_to).subquery()
    out: dict[str, list[date]] = {}
    for code, since in db.execute(select(spans.c.code, spans.c.valid_from).where(spans.c.last_to < spans.c.valid_from)
                                  .order_by(spans.c.code, spans.c.valid_from)):
        out.setdefault(code, []).append(since)
    return out


def record(db: Session, day: date | None, rows: list[dict], *, commit: bool = True) -> int:
    if day is None:
        return 0
    last = last_day(db)
    if last is not None and day < last:
        print(f"銘柄一覧 {day} は区間の表の {last} より前なので区間を変えない")
        return 0
    listed = {r["code"]: tuple(r[c] for c in COLUMNS) for r in rows}
    cols = [getattr(T, c) for c in COLUMNS]
    held = {code: (since, tuple(cls)) for code, since, *cls in
            db.execute(select(T.code, T.valid_from, *cols).where(T.valid_to == OPEN))}
    ended = [(code, since) for code, (since, cls) in held.items() if listed.get(code) != cls]
    started = [code for code, cls in listed.items() if code not in held or held[code][1] != cls]
    for code, since in ended:
        same = (T.code == code) & (T.valid_from == since)
        db.execute(delete(T).where(same) if since >= day else update(T).where(same).values(valid_to=day))
    if started:
        start = BEFORE if last is None else day
        db.execute(insert(T), [{"code": code, "valid_from": start, "valid_to": OPEN, **dict(zip(COLUMNS, listed[code]))}
                               for code in started])
    if commit:
        db.commit()
    return len(ended) + len(started)
