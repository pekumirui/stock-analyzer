from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import MarginAlert as A


def alerts_on(db: Session, day: date) -> dict[str, A]:
    latest = db.scalar(select(A.app_date).where(A.app_date <= day, A.pub_date <= day)
                       .order_by(A.app_date.desc()).limit(1))
    rows = db.scalars(select(A).where(A.app_date == latest, A.pub_date <= day).order_by(A.pub_date))
    return {r.code: r for r in rows}
