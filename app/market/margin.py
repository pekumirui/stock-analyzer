from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..models import MarginAlert as A
from ..models import MarginBalance as B
from ..models import LendingFee, LendingStop, SectorShortSelling, ShortPosition, Stock, StockClassInterval, Topix
from ..paper_trade.calendar import next_session, previous_session

MARGIN_TYPES = ("貸借", "信用", "その他")
UNDATED_PUBLISHED_AFTER = 2
SHORT_REPORT_MIN = 0.005
SHORT_REPORT_DAYS = 365
CANCELLED = re.compile(r"取り?消|取り?下げ|撤回|cancel|withdr", re.IGNORECASE)


@dataclass(frozen=True)
class Balance:
    app_date: date
    pub_date: date | None
    short_vol: float | None
    long_vol: float | None
    short_std_vol: float | None
    short_neg_vol: float | None
    long_std_vol: float | None
    long_neg_vol: float | None

    @property
    def ratio(self) -> float | None:
        return margin_ratio(self.long_vol, self.short_vol)


@dataclass(frozen=True)
class GenbikiStop:
    effective_on: date
    afternoon: bool


def margin_ratio(long_vol: float | None, short_vol: float | None) -> float | None:
    return round(long_vol / short_vol, 2) if long_vol is not None and short_vol else None


def margin_types_on(db: Session, day: date, code: str | None = None) -> dict[str, str | None]:
    t = StockClassInterval
    q = select(t.code, t.margin_type).where(t.valid_from <= day, t.valid_to > day)
    return dict(db.execute(q if code is None else q.where(t.code == code)).all())


def tradable_margin_types(db: Session, day: date) -> dict[str, str | None]:
    known = {code: kind for code, kind in margin_types_on(db, day).items() if kind}
    return {**dict(db.execute(select(Stock.code, Stock.margin_type)).all()), **known}


def alerts_on(db: Session, day: date) -> dict[str, A]:
    latest = db.scalar(select(A.app_date).where(A.app_date <= day, A.pub_date <= day)
                       .order_by(A.app_date.desc()).limit(1))
    rows = db.scalars(select(A).where(A.app_date == latest, A.pub_date <= day).order_by(A.pub_date))
    return {r.code: r for r in rows}


def has_alerts_published_on(db: Session, day: date) -> bool:
    return db.scalar(select(A.code).where(A.pub_date == day).limit(1)) is not None


def _undated_visible_before(db: Session, day: date) -> date:
    return db.scalar(select(Topix.date).where(Topix.date <= day).order_by(Topix.date.desc())
                     .offset(UNDATED_PUBLISHED_AFTER - 1).limit(1)) or date.min


def balance_published_on(counted: date, pub_date: date | None, sessions: Sequence[date]) -> date | None:
    if pub_date is not None:
        return pub_date
    at = bisect_right(sessions, counted) + UNDATED_PUBLISHED_AFTER - 1
    return sessions[at] if at < len(sessions) else None


def balances_on(db: Session, day: date, code: str | None = None) -> dict[str, B]:
    visible = or_(B.pub_date <= day, and_(B.pub_date.is_(None), B.date < _undated_visible_before(db, day)))
    latest = db.scalar(select(B.date).where(B.date <= day, visible).order_by(B.date.desc()).limit(1))
    q = select(B).where(B.date == latest)
    return {r.code: r for r in db.scalars(q if code is None else q.where(B.code == code))}


def newest_balance(balance: B | None, alert: A | None) -> Balance | None:
    if alert is not None and (balance is None or alert.app_date > balance.date):
        return Balance(alert.app_date, alert.pub_date, alert.short_out, alert.long_out, alert.short_std_out,
                       alert.short_neg_out, alert.long_std_out, alert.long_neg_out)
    if balance is None:
        return None
    return Balance(balance.date, balance.pub_date, balance.short_vol, balance.long_vol, balance.short_std_vol,
                   balance.short_neg_vol, balance.long_std_vol, balance.long_neg_vol)


class ShortReports:
    def __init__(self) -> None:
        self._held: dict[tuple, dict[date, Any]] = {}
        self._latest: dict[tuple, Any] = {}

    def add(self, r: Any) -> None:
        seller = r.seller, r.client, r.fund
        reports = self._held.setdefault(seller, {})
        if r.ratio == 0 and CANCELLED.search(r.notes or ""):
            if r.calc_date in reports and reports[r.calc_date].disc_date < r.disc_date:
                del reports[r.calc_date]
        else:
            reports[r.calc_date] = r
        self._latest[seller] = reports[max(reports)] if reports else None

    def outstanding(self, day: date) -> list:
        since = day - timedelta(days=SHORT_REPORT_DAYS)
        return [r for r in self._latest.values()
                if r is not None and r.calc_date >= since and (r.ratio or 0) >= SHORT_REPORT_MIN]


def short_reports_on(db: Session, code: str, day: date) -> list[ShortPosition]:
    p = ShortPosition
    reports = ShortReports()
    for r in db.scalars(select(p).where(p.code == code, p.disc_date <= day,
                                        p.calc_date >= day - timedelta(days=SHORT_REPORT_DAYS))
                        .order_by(p.disc_date, p.seq)):
        reports.add(r)
    return sorted(reports.outstanding(day), key=lambda r: -r.ratio)


def sector_short_ratios_on(db: Session, day: date) -> tuple[date | None, dict[str, float]]:
    s = SectorShortSelling
    latest = db.scalar(select(s.date).where(s.date <= day).order_by(s.date.desc()).limit(1))
    out = {}
    for r in db.scalars(select(s).where(s.date == latest, s.sector33.isnot(None))):
        shorts = (r.short_restricted_value or 0) + (r.short_unrestricted_value or 0)
        total = shorts + (r.sell_ex_short_value or 0)
        if total:
            out[r.sector33] = shorts / total
    return latest, out


def lending_fees_for(db: Session, app_date: date) -> dict[str, float] | None:
    rows = db.execute(select(LendingFee.code, LendingFee.fee).where(LendingFee.app_date == app_date)).all()
    return {code: fee or 0.0 for code, fee in rows} or None


def fee_per_day(row: LendingFee) -> float:
    return row.fee / row.days if row.fee else 0.0


def latest_lending_date(db: Session, day: date) -> date | None:
    published = previous_session(previous_session(next_session(day)))
    return db.scalar(select(LendingFee.app_date).where(LendingFee.app_date <= published)
                     .order_by(LendingFee.app_date.desc()).limit(1))


def lending_fees_on(db: Session, day: date, code: str | None = None) -> tuple[date | None, dict[str, LendingFee]]:
    latest = latest_lending_date(db, day)
    q = select(LendingFee).where(LendingFee.app_date == latest)
    return latest, {r.code: r for r in db.scalars(q if code is None else q.where(LendingFee.code == code))}


def latest_lending_stops_date(db: Session, session: date) -> date | None:
    return db.scalar(select(func.max(LendingStop.taken_on)).where(LendingStop.taken_on < session))


def genbiki_stops_for(db: Session, session: date) -> dict[str, GenbikiStop] | None:
    s = LendingStop
    latest = latest_lending_stops_date(db, session)
    if latest is None:
        return None
    in_force = or_(and_(s.taken_on == latest, s.effective_on <= session),
                   and_(s.taken_on == session, s.effective_on == session))
    rows = db.execute(select(s.code, s.effective_on, s.afternoon).where(s.blocks_genbiki, in_force).order_by(s.taken_on))
    return {code: GenbikiStop(effective_on, afternoon) for code, effective_on, afternoon in rows}
