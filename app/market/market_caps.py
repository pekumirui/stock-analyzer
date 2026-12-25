from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from .wire import _f

_SET = text("UPDATE daily_prices SET market_cap = :cap WHERE code = :code AND date = :date AND market_cap IS NOT :cap")


def caps_of(valuation: Iterable[dict]) -> dict[str, float]:
    return {r["Code"]: cap for r in valuation if (cap := _f(r.get("MktCap"))) is not None}


def set_market_caps(db: Session, day: date, caps: dict[str, float]) -> int:
    if not caps:
        return 0
    return db.execute(_SET, [{"code": c, "date": day.isoformat(), "cap": v} for c, v in caps.items()]).rowcount
