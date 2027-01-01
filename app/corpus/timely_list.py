from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import irbank_api
from app.market.tanshin_cover import is_cover_target
from app.models import Stock, TdnetDisclosure
from app.xbrl import disclosures as tdnet_disclosures

MAX_FAILED_IN_A_ROW = 5
_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}[0-9]?$")


@dataclass(frozen=True)
class Issuer:
    code: str
    code4: str


def code5(raw: str) -> str:
    s = raw.strip().upper()
    if not _CODE_RE.fullmatch(s):
        raise ValueError(f"code は 4〜5 桁の英数字です: {raw}")
    return s + "0" if len(s) == 4 else s


def issuers(db: Session, codes: list[str] | None) -> tuple[list[Issuer], list[str]]:
    stocks = db.execute(select(Stock.code, Stock.product_category, Stock.name).order_by(Stock.code)).all()
    db.rollback()
    targets = {s.code: s.code[:4] for s in stocks if is_cover_target(s.product_category, s.name)}
    notes: list[str] = []
    if codes is not None:
        known = {s.code: s for s in stocks}
        for code in codes:
            if (stock := known.get(code)) is None:
                notes.append(f"skip unknown {code}")
            elif code not in targets:
                notes.append(f"skip excluded {code} {stock.product_category or '-'} {stock.name or ''}".rstrip())
        wanted = {targets[code] for code in codes if code in targets}
        targets = {code: code4 for code, code4 in targets.items() if code4 in wanted}
    picked: dict[str, str] = {}
    for code, code4 in sorted(targets.items(), key=lambda t: (t[1], not t[0].endswith("0"), t[0])):
        picked.setdefault(code4, code)
    return [Issuer(code, code4) for code4, code in picked.items()], notes


def pending_issuers(db: Session, empty: dict[str, str] | set[str] = ()) -> list[Issuer]:
    all_issuers, _ = issuers(db, None)
    done = set(db.scalars(select(TdnetDisclosure.code).where(TdnetDisclosure.origin == "irbank").distinct()))
    db.rollback()
    return [issuer for issuer in all_issuers if issuer.code not in done and issuer.code not in empty]


@dataclass
class Counts:
    done: int = 0
    empty: int = 0
    rows: int = 0
    changed: int = 0
    requests: int = 0
    failed: int = 0
    stopped: str = "done"
    last: str = ""
    remaining: str = "?"

    def line(self, listed: int) -> str:
        left = listed - self.done - self.empty
        return (f"stopped={self.stopped} listed={listed} done={self.done} empty={self.empty} "
                f"rows={self.rows} changed={self.changed} requests={self.requests} "
                f"failed={self.failed} left={left} last={self.last or '-'} remaining={self.remaining}")


def _parse_int(raw: str | None) -> int | None:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def fetch_all(
    todo: list[Issuer],
    get: Callable[[str, dict | None], httpx.Response],
    store: Callable[[list[tdnet_disclosures.Disclosure]], int],
    since: date,
    until: date,
    empty: dict[str, str],
    *,
    limit: int = 0,
    min_remaining: int = 0,
    log: Callable[[str], None] = print,
) -> Counts:
    counts = Counts()
    remaining_int: int | None = None
    in_a_row = 0

    def tracked_get(url: str, params: dict | None = None) -> httpx.Response:
        nonlocal remaining_int
        counts.requests += 1
        r = get(url, params)
        raw = r.headers.get(irbank_api.DAILY_REMAINING)
        if raw is not None:
            counts.remaining = raw
            remaining_int = _parse_int(raw)
        return r

    for issuer in todo:
        if limit and counts.requests >= limit:
            counts.stopped = "limit"
            break
        if min_remaining and remaining_int is not None and remaining_int <= min_remaining:
            counts.stopped = "min_remaining"
            break
        try:
            raw_rows = irbank_api.disclosures(tracked_get, issuer.code4, since, until)
            rows = irbank_api.tdnet_rows(raw_rows, issuer.code)
        except irbank_api.DailyLimit:
            counts.remaining = "0"
            counts.stopped = "daily_limit"
            break
        except (httpx.HTTPError, irbank_api.Unavailable, ValueError) as exc:
            counts.failed += 1
            in_a_row += 1
            log(f"fail {issuer.code} {type(exc).__name__}: {exc}")
            if in_a_row == MAX_FAILED_IN_A_ROW:
                counts.stopped = "failed_in_a_row"
                break
            continue
        in_a_row = 0
        counts.last = issuer.code
        if not rows:
            counts.empty += 1
            empty[issuer.code] = "empty"
            log(f"empty {issuer.code}")
            continue
        changed = store(rows)
        counts.done += 1
        counts.rows += len(rows)
        counts.changed += changed
        log(f"saved {issuer.code} rows={len(rows)} changed={changed}")
    return counts
