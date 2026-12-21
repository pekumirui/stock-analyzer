from __future__ import annotations

from bisect import bisect_right
from datetime import date, datetime
import hashlib
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session, run_sqlite_write
from ..market.analytics import is_after_close
from ..market.limit_reason import parse_limit_reason
from ..market.price_ranking import (
    PRICE_RANKING_KINDS,
    PriceRankingKind,
    compute_price_ranking,
    limit_targets_for_date,
    resolve_trading_date,
    trading_dates,
)
from ..models import DailyPrice, EarningsEvent, LimitMoveReason, Stock, Topix
from .model import _author_ai, _dry_run, _dump, _only_keys
from .monthly._common import ApiError, _jst_now, _parse_code, _require_object, forbid_proxied_write
from .shape import Shape


router = APIRouter()

LIMIT_POST_KEYS = frozenset({"code", "date", "side", "reason", "sources", "dry_run", "author_ai", "author_version"})


class EarningsPerfRow(Shape):
    code: str
    name: str
    market: str | None
    sector33: str | None
    disclosed_date: str
    disclosed_time: str | None
    session: Literal["after", "intraday"]
    base_date: str | None
    base_price: float | None
    return_to_next: float | None
    alpha_to_next: float | None
    next_disclosed_date: str | None
    end_date: str | None
    bdays: int | None
    rank: int


class EarningsPerf(Shape):
    months: list[str]
    month: str | None
    as_of: str | None
    rows: list[EarningsPerfRow]


class LimitReasonSource(Shape):
    title: str
    url: str
    date: str | None = None
    note: str | None = None


class PriceRankingRow(Shape):
    rank: int
    code: str
    name: str
    market: str | None
    sector33: str | None
    close: float | None
    base_close: float | None
    base_date: str | None
    chg: float | None
    chg_pct: float | None
    extremum: float | None = None
    prev_extremum: float | None = None
    volume: float | None
    turnover: float | None
    market_cap: float | None
    reason_id: int | None = None
    reason: str | None = None
    reason_author: str | None = None
    reason_saved_at: datetime | None = None
    reason_sources: list[LimitReasonSource] | None = None


class PriceRanking(Shape):
    kind: PriceRankingKind
    dates: list[str]
    date: str | None
    latest_date: str | None
    base_date: str | None
    total: int
    rows: list[PriceRankingRow]


class RankingDates(Shape):
    dates: list[str]
    date: str | None
    latest_date: str | None
    stop_high_count: int
    stop_low_count: int


class DisclosureBrief(Shape):
    disclosure_no: str
    disclosed_at: str | None
    title: str | None


class LimitTargetRow(PriceRankingRow):
    side: Literal["upper", "lower"]
    disclosures: list[DisclosureBrief]


class LimitReasonList(Shape):
    dates: list[str]
    date: str | None
    rows: list[LimitTargetRow]


class LimitReasonSaved(Shape):
    code: str
    date: str
    side: Literal["upper", "lower"]
    dry_run: bool
    saved: bool
    unchanged: bool
    id: int | None
    saved_at: datetime | None
    author_ai: str


class LimitReasonDeleted(Shape):
    id: int
    code: str
    date: str
    side: Literal["upper", "lower"]
    author_ai: str
    saved_at: datetime
    deleted: bool


MONTHS_LIMIT = 36


def _month_ok(s: str) -> bool:
    try:
        y, m = s.split("-")
        date(int(y), int(m), 1)
    except ValueError:
        return False
    return len(y) == 4 and len(m) == 2


def _parse_iso_date(raw: object, field: str = "date") -> date:
    if not isinstance(raw, str) or len(raw) != 10:
        raise ApiError(400, "INVALID_PARAM", f"{field} は YYYY-MM-DD で指定します。")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ApiError(400, "INVALID_PARAM", f"{field} は YYYY-MM-DD で指定します。") from exc


def _resolve_side(px: DailyPrice, requested_side: object) -> Literal["upper", "lower"]:
    ul = px.upper_limit == 1
    ll = px.lower_limit == 1
    if not ul and not ll:
        raise ApiError(
            404, "NOT_FOUND",
            f"{px.code} は {px.date.isoformat()} にストップ高・ストップ安を付けていません。",
        )
    if requested_side is not None:
        if requested_side not in ("upper", "lower"):
            raise ApiError(400, "INVALID_PARAM", "side は upper（ストップ高）か lower（ストップ安）です。")
        if (requested_side == "upper" and not ul) or (requested_side == "lower" and not ll):
            raise ApiError(
                400, "INVALID_PARAM",
                f"{px.code} の {px.date.isoformat()} は指定された方向（{requested_side}）の制限値幅に達していません。",
            )
        return requested_side
    if ul and ll:
        raise ApiError(
            400, "INVALID_PARAM",
            f"{px.code} の {px.date.isoformat()} はストップ高とストップ安の両方を付けているため、side に upper か lower を指定してください。",
        )
    return "upper" if ul else "lower"


@router.get("/ranking/earnings-perf", response_model=EarningsPerf, response_model_exclude_unset=True)
def earnings_perf(month: str | None = None, db: Session = Depends(get_session)):
    """その期の最初の決算短信（earnings_events.is_first。日次バッチが入れる）だけを並べる。

    表示のたびに statements（raw_json を持つ重い表）を読まない。
    """
    if month is not None and not _month_ok(month):
        raise HTTPException(400, "month は YYYY-MM")
    ym = func.strftime("%Y-%m", EarningsEvent.disclosed_date)
    months = [m for (m,) in db.query(ym).filter(EarningsEvent.is_first.is_(True))
              .distinct().order_by(ym.desc()).limit(MONTHS_LIMIT)]
    pick = month or (months[0] if months else None)
    as_of = db.query(func.max(DailyPrice.date)).scalar()
    out = {"months": months, "month": pick, "as_of": as_of.isoformat() if as_of else None, "rows": []}
    if pick is None:
        return out
    y, m = (int(x) for x in pick.split("-"))
    start, end = date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
    evs = (db.query(EarningsEvent)
           .filter(EarningsEvent.is_first.is_(True),
                   EarningsEvent.disclosed_date >= start, EarningsEvent.disclosed_date < end).all())
    stocks = {c: (n, mk, sec) for c, n, mk, sec in
              db.query(Stock.code, Stock.name, Stock.market, Stock.sector33)
              .filter(Stock.code.in_({e.code for e in evs})).all()}
    bdays = [d for (d,) in db.query(Topix.date).filter(Topix.date > start).order_by(Topix.date)]

    def held(e) -> int | None:
        if not e.end_date:
            return None
        return bisect_right(bdays, e.end_date) - bisect_right(bdays, e.disclosed_date)

    rows = []
    for e in evs:
        name, market, sector = stocks.get(e.code, (None, None, None))
        rows.append({
            "code": e.code, "name": name or e.code, "market": market, "sector33": sector,
            "disclosed_date": e.disclosed_date.isoformat(),
            "disclosed_time": (e.disclosed_time or "")[:5] or None,
            "session": "after" if is_after_close(e.disclosed_date, e.disclosed_time) else "intraday",
            "base_date": e.base_date.isoformat() if e.base_date else None, "base_price": e.base_price,
            "return_to_next": e.return_to_next, "alpha_to_next": e.alpha_to_next,
            "next_disclosed_date": e.next_disclosed_date.isoformat() if e.next_disclosed_date else None,
            "end_date": e.end_date.isoformat() if e.end_date else None,
            "bdays": held(e),
        })
    rows.sort(key=lambda r: (r["return_to_next"] is None, -(r["return_to_next"] or 0), r["code"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return {**out, "rows": rows}


@router.get("/ranking/dates", response_model=RankingDates, response_model_exclude_unset=True)
def ranking_dates(date: str | None = None, db: Session = Depends(get_session)):
    req = _parse_iso_date(date) if date is not None else None
    picked = resolve_trading_date(db, req)
    dates = trading_dates(db, picked)
    latest = dates[0] if dates else None
    if picked is None:
        return {"dates": dates, "date": None, "latest_date": latest, "stop_high_count": 0, "stop_low_count": 0}
    sh, sl = db.connection().exec_driver_sql(
        "SELECT COALESCE(SUM(upper_limit = 1), 0), COALESCE(SUM(lower_limit = 1), 0) "
        "FROM daily_prices WHERE date = ?",
        (picked.isoformat(),),
    ).fetchone()
    return {
        "dates": dates,
        "date": picked.isoformat(),
        "latest_date": latest,
        "stop_high_count": int(sh or 0),
        "stop_low_count": int(sl or 0),
    }


@router.get("/ranking/price", response_model=PriceRanking, response_model_exclude_unset=True)
def price_ranking(
    kind: PriceRankingKind = Query("up_1d"),
    date: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_session),
):
    if kind not in PRICE_RANKING_KINDS:
        raise ApiError(400, "INVALID_PARAM", f"kind は {', '.join(PRICE_RANKING_KINDS)} から選びます。")
    req = _parse_iso_date(date) if date is not None else None
    picked = resolve_trading_date(db, req)
    dates = trading_dates(db, picked)
    latest = dates[0] if dates else None
    if picked is None:
        return {
            "kind": kind, "dates": dates, "date": None, "latest_date": latest,
            "base_date": None, "total": 0, "rows": [],
        }
    rows, total, base_date = compute_price_ranking(db, kind, picked, limit=limit)
    return {
        "kind": kind,
        "dates": dates,
        "date": picked.isoformat(),
        "latest_date": latest,
        "base_date": base_date,
        "total": total,
        "rows": rows,
    }


@router.get("/ranking/limit-reasons", response_model=LimitReasonList, response_model_exclude_unset=True)
def list_limit_reasons(
    date: str | None = Query(None),
    missing_only: bool = Query(False),
    db: Session = Depends(get_session),
):
    req = _parse_iso_date(date) if date is not None else None
    picked = resolve_trading_date(db, req)
    dates = trading_dates(db, picked)
    if picked is None:
        return {"dates": dates, "date": None, "rows": []}
    return {
        "dates": dates,
        "date": picked.isoformat(),
        "rows": limit_targets_for_date(db, picked, missing_only=missing_only),
    }


@router.post("/ranking/limit-reasons", response_model=LimitReasonSaved, response_model_exclude_unset=True)
def post_limit_reason(
    payload: dict | None = Body(None),
    db: Session = Depends(get_session),
    _: None = Depends(forbid_proxied_write),
):
    body = _require_object(payload)
    _only_keys(body, LIMIT_POST_KEYS)
    code5 = _parse_code(str(body.get("code") or ""))
    day = _parse_iso_date(body.get("date"))
    author = _author_ai(body)
    dry_run = _dry_run(body)
    px = db.get(DailyPrice, (code5, day))
    if px is None:
        raise ApiError(404, "NOT_FOUND", f"{code5} の {day.isoformat()} の日足がありません。")
    side = _resolve_side(px, body.get("side"))
    raw_doc: dict[str, Any] = {}
    if "reason" in body:
        raw_doc["reason"] = body["reason"]
    if "sources" in body:
        raw_doc["sources"] = body["sources"]
    doc, issues = parse_limit_reason(raw_doc)
    if doc is None:
        raise ApiError(
            422, "LIMIT_REASON_INVALID",
            f"検証で error が {len(issues)} 件あり、保存していない。issues を全部直して送り直す。",
            extra={"issues": [issue.to_dict() for issue in issues]},
        )
    sources_json = _dump(doc.get("sources") or [])
    canonical = _dump({"reason": doc["reason"], "sources": doc.get("sources") or []})
    doc_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    out = {
        "code": code5, "date": day.isoformat(), "side": side, "dry_run": dry_run,
        "saved": False, "unchanged": False, "id": None, "saved_at": None, "author_ai": author.label,
    }
    if dry_run:
        return out

    def write() -> tuple[int, datetime, bool]:
        latest = (
            db.query(LimitMoveReason)
            .filter(
                LimitMoveReason.code == code5,
                LimitMoveReason.date == day,
                LimitMoveReason.side == side,
                LimitMoveReason.author_ai == author.label,
            )
            .order_by(LimitMoveReason.id.desc())
            .first()
        )
        if latest is not None and latest.doc_hash == doc_hash:
            return latest.id, latest.saved_at, True
        row = LimitMoveReason(
            code=code5, date=day, side=side,
            ai_vendor=author.vendor, ai_model=author.model, ai_version=author.version,
            author_ai=author.label, reason=doc["reason"], sources_json=sources_json,
            doc_hash=doc_hash, saved_at=_jst_now(),
        )
        db.add(row)
        db.flush()
        return row.id, row.saved_at, False

    rid, saved_at, unchanged = run_sqlite_write(db, write)
    return {**out, "saved": not unchanged, "unchanged": unchanged, "id": rid, "saved_at": saved_at}


@router.delete("/ranking/limit-reasons/{reason_id}", response_model=LimitReasonDeleted, response_model_exclude_unset=True)
def delete_limit_reason(
    reason_id: int,
    db: Session = Depends(get_session),
    _: None = Depends(forbid_proxied_write),
):
    def write() -> dict[str, Any]:
        row = db.get(LimitMoveReason, reason_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", f"ストップ高・ストップ安の理由 {reason_id} はありません。")
        out = {
            "id": row.id, "code": row.code, "date": row.date.isoformat(), "side": row.side,
            "author_ai": row.author_ai, "saved_at": row.saved_at, "deleted": True,
        }
        db.delete(row)
        db.flush()
        return out

    return run_sqlite_write(db, write)
