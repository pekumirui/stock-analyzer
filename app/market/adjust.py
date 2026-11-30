from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import DailyPrice

RIGHTS_ISSUE = "3"
_PRICE = (("open", "adj_open"), ("high", "adj_high"), ("low", "adj_low"), ("close", "adj_close"))
_UPDATE = text(
    "UPDATE daily_prices SET adj_open = :adj_open, adj_high = :adj_high, adj_low = :adj_low, "
    "adj_close = :adj_close, adj_volume = :adj_volume WHERE code = :code AND date = :date")


def _r1(x: float | None) -> float | None:
    if x is None:
        return None
    return float(Decimal(repr(x)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def adjusted_rows(rows: list) -> list[dict]:
    cum = cum_vol = 1.0
    out = []
    for r in rows:
        new = {adj: _r1(None if getattr(r, raw) is None else getattr(r, raw) * cum)
               for raw, adj in _PRICE}
        new["adj_volume"] = _r1(None if r.volume is None else r.volume / cum_vol)
        if r.close is not None and any(getattr(r, k) != v for k, v in new.items()):
            out.append({"code": r.code, "date": r.date.isoformat(), **new})
        factor = r.adj_factor or 1.0
        cum *= factor
        if r.ex_rt != RIGHTS_ISSUE:
            cum_vol *= factor
    return out


def readjust(db: Session, codes: list[str] | None = None) -> int:
    if codes is None:
        codes = [c for (c,) in db.query(DailyPrice.code).distinct().order_by(DailyPrice.code)]
    n = 0
    for code in codes:
        rows = (db.query(DailyPrice.code, DailyPrice.date, DailyPrice.open, DailyPrice.high,
                         DailyPrice.low, DailyPrice.close, DailyPrice.volume, DailyPrice.adj_factor,
                         DailyPrice.ex_rt, DailyPrice.adj_open, DailyPrice.adj_high, DailyPrice.adj_low,
                         DailyPrice.adj_close, DailyPrice.adj_volume)
                .filter(DailyPrice.code == code).order_by(DailyPrice.date.desc()).all())
        upd = adjusted_rows(rows)
        if upd:
            db.execute(_UPDATE, upd)
            db.commit()
            n += len(upd)
    return n
