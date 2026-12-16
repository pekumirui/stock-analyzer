from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Engine

from app.paper_trade.db import ACCOUNT_STATES, Account, CashEntry, ReadLog, open_engine, read_engine

JST = ZoneInfo("Asia/Tokyo")
DEFAULT_INITIAL_CASH = 10_000_000
TOKEN_PREFIX = "pt_"
ACCOUNT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class Opening:
    account_id: str
    name: str
    opened_date: date
    benchmark_date: date
    benchmark_close: float
    initial_cash: int = DEFAULT_INITIAL_CASH
    slippage_bps: float = 5.0
    participation_rate: float = 0.10


@dataclass(frozen=True)
class Summary:
    account_id: str
    name: str
    status: str
    opened_date: date
    initial_cash: int
    cash: int
    benchmark_date: date
    benchmark_close: float
    token_issued_at: datetime


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_token() -> tuple[str, str]:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, token_hash(token)


def _now() -> datetime:
    return datetime.now(JST).replace(tzinfo=None)


def create(engine: Engine, opening: Opening) -> str:
    if not ACCOUNT_ID_RE.fullmatch(opening.account_id):
        raise ValueError(f"口座 ID は英小文字・数字・_・- の 64 字まで: {opening.account_id!r}")
    token, digest = _new_token()
    now = _now()
    with engine.begin() as conn:
        conn.execute(insert(Account).values(
            account_id=opening.account_id, name=opening.name, token_hash=digest, status="active",
            initial_cash=opening.initial_cash, slippage_bps=opening.slippage_bps,
            participation_rate=opening.participation_rate, opened_date=opening.opened_date,
            benchmark_date=opening.benchmark_date, benchmark_close=opening.benchmark_close,
            created_at=now, token_issued_at=now,
        ))
        conn.execute(insert(CashEntry).values(
            account_id=opening.account_id, booked_at=now, kind="deposit", amount=opening.initial_cash, note="初期資金",
        ))
    return token


def _update(engine: Engine, account_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        changed = conn.execute(update(Account).where(Account.account_id == account_id).values(**values)).rowcount
    if not changed:
        raise ValueError(f"口座が無い: {account_id}")


def rotate(engine: Engine, account_id: str) -> str:
    token, digest = _new_token()
    _update(engine, account_id, token_hash=digest, token_issued_at=_now())
    return token


def set_status(engine: Engine, account_id: str, status: str) -> None:
    if status not in ACCOUNT_STATES:
        raise ValueError(f"status は {ACCOUNT_STATES} のどれか: {status!r}")
    _update(engine, account_id, status=status)


def summaries(engine: Engine) -> list[Summary]:
    cash = (select(CashEntry.account_id, func.sum(CashEntry.amount).label("cash"))
            .group_by(CashEntry.account_id).subquery())
    query = (
        select(Account.account_id, Account.name, Account.status, Account.opened_date, Account.initial_cash,
               func.coalesce(cash.c.cash, 0), Account.benchmark_date, Account.benchmark_close, Account.token_issued_at)
        .outerjoin(cash, cash.c.account_id == Account.account_id)
        .order_by(Account.account_id)
    )
    with engine.connect() as conn:
        return [Summary(*row) for row in conn.execute(query)]


def account_for_token(path: Path, token: str) -> str | None:
    if not token or not path.is_file():
        return None
    query = select(Account.account_id).where(Account.token_hash == token_hash(token), Account.status == "active")
    with read_engine(path).connect() as conn:
        return conn.execute(query).scalar_one_or_none()


def is_active(path: Path, account_id: str) -> bool:
    if not path.is_file():
        return False
    query = select(Account.status).where(Account.account_id == account_id)
    with read_engine(path).connect() as conn:
        return conn.execute(query).scalar_one_or_none() == "active"


def log_read(path: Path, account_id: str, tool: str, args: dict[str, Any], is_error: bool, result_chars: int) -> None:
    with open_engine(path).begin() as conn:
        conn.execute(insert(ReadLog).values(
            account_id=account_id, called_at=_now(), tool=tool,
            args=json.dumps(args, ensure_ascii=False, sort_keys=True), is_error=is_error, result_chars=result_chars,
        ))
