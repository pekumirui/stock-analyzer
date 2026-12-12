from __future__ import annotations

import hashlib
import io
import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.jmtba import USER_AGENT, last_modified
from app.market.briefing_visible import choose, tanshin_times
from app.models import CompanyExcelUrl, CompanyExcelVersion
from app.point_in_time import JST, SQL_STAMP

RETRY_BACKOFF_SEC = (5, 15, 45)
FETCH_SLEEP_SEC = 1.0
SPACE_RE = re.compile(r"\s+")
PUBLISHED_RE = re.compile(r"\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?")
RANGE_RE = re.compile(r"^\s*([A-Za-z]+|\d+)\s*(?:[-:]\s*([A-Za-z]+|\d+))?\s*$")
MAX_ROWS = 200
MAX_CELLS = 6000
MAX_TEXT = 80
MAX_HEADER_ROWS = 10
RECHECK_PENDING = timedelta(hours=20)
RECHECK = timedelta(days=6)


class CompanyExcelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Issuer:
    code: str
    name: str
    index_url: str
    link_re: re.Pattern[str] | None
    text_re: re.Pattern[str] | None = None
    published: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SheetInfo:
    name: str
    rows: int
    cols: int


def code5(code: str) -> str:
    s = str(code).strip().upper()
    return s + "0" if len(s) == 4 else s


def load_issuers(path: Path | None = None) -> list[Issuer]:
    if path is None:
        from app import config as _config

        path = _config.COMPANY_EXCEL_PATH
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out: list[Issuer] = []
    seen: set[str] = set()
    for item in raw.get("issuers") or []:
        code = code5(item.get("code") or "")
        where = f"{path}: {code}"
        if len(code) != 5 or code in seen:
            raise ValueError(f"{where}: code must be a unique 4-5 character stock code")
        seen.add(code)
        index_url = str(item.get("index_url") or "")
        link_re, text_re = str(item.get("link_re") or ""), str(item.get("text_re") or "")
        if not index_url.startswith("https://") or not (link_re or text_re):
            raise ValueError(f"{where}: index_url (https) and link_re or text_re are required")
        published = {str(k): str(v) for k, v in (item.get("published") or {}).items()}
        for url, at in published.items():
            if not PUBLISHED_RE.fullmatch(at):
                raise ValueError(f"{where}: published[{url}] must be YYYY-MM-DD or YYYY-MM-DD HH:MM[:SS]")
        out.append(Issuer(code, str(item.get("name") or ""), index_url, re.compile(link_re) if link_re else None,
                          re.compile(text_re) if text_re else None, published))
    return out


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, list[str]]] = []
        self._open: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = (dict(attrs).get("href") or "").strip()
            self._open = [] if href else None
            if href:
                self.found.append((href, self._open))

    def handle_data(self, data: str) -> None:
        if self._open is not None:
            self._open.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._open = None


def links(index_html: str, base_url: str, issuer: Issuer) -> list[str]:
    parser = _Anchors()
    parser.feed(index_html)
    out = set()
    for href, parts in parser.found:
        url, label = urljoin(base_url, href), SPACE_RE.sub(" ", "".join(parts)).strip()
        if issuer.link_re is not None and not issuer.link_re.search(url):
            continue
        if issuer.text_re is not None and not issuer.text_re.search(label):
            continue
        out.add(url)
    return sorted(out)


def _open(source: bytes | Path):
    try:
        return load_workbook(io.BytesIO(source) if isinstance(source, bytes) else source, data_only=True, read_only=True)
    except Exception as exc:
        raise CompanyExcelError(f"xlsx として読めない（旧形式の .xls は未対応）: {type(exc).__name__}: {exc}") from exc


def sheet_infos(source: bytes | Path) -> list[SheetInfo]:
    wb = _open(source)
    try:
        out = []
        for ws in wb.worksheets:
            ws.reset_dimensions()
            last_row = last_col = 0
            for r, row in enumerate(ws.iter_rows(values_only=True), 1):
                cols = [c for c, v in enumerate(row, 1) if v not in (None, "")]
                if cols:
                    last_row, last_col = r, max(last_col, cols[-1])
            out.append(SheetInfo(ws.title, last_row, last_col))
    finally:
        wb.close()
    if not any(s.rows for s in out):
        raise CompanyExcelError("値の入ったシートが無い")
    return out


def visible(published: str | None, first_seen_at: datetime, tanshin: Iterable[datetime]) -> tuple[datetime, str]:
    return choose(published or first_seen_at.strftime(SQL_STAMP), first_seen_at, tanshin)


class CompanyExcelClient:
    def __init__(self, timeout: float = 60.0, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self._sleep = sleep
        self._client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout,
                                    follow_redirects=True, transport=transport)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> CompanyExcelClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def page(self, url: str) -> str:
        return self._get(url).text

    def file(self, url: str) -> tuple[bytes, datetime | None]:
        r = self._get(url)
        return r.content, last_modified(r)

    def pause(self) -> None:
        self._sleep(FETCH_SLEEP_SEC)

    def _get(self, url: str) -> httpx.Response:
        for wait in RETRY_BACKOFF_SEC:
            try:
                r = self._client.get(url)
            except httpx.TransportError as exc:
                print(f"  {type(exc).__name__} → {wait}秒待って再試行 ({url})")
                self._sleep(wait)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                print(f"  HTTP {r.status_code} → {wait}秒待って再試行 ({url})")
                self._sleep(wait)
                continue
            if r.status_code != 200:
                raise CompanyExcelError(f"HTTP {r.status_code} {url}")
            return r
        raise CompanyExcelError(f"リトライ上限に達した: {url}")


def _archive(root: Path, code: str, url: str, data: bytes, sha: str, now: datetime) -> str:
    folder = root / code
    folder.mkdir(parents=True, exist_ok=True)
    base = Path(urlparse(url).path).name or "book.xlsx"
    name = f"{now:%Y%m%d}_{base}"
    if (folder / name).exists() and hashlib.sha256((folder / name).read_bytes()).hexdigest() != sha:
        name = f"{now:%Y%m%d}_{sha[:8]}_{base}"
    path = folder / name
    if not path.exists():
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        part.replace(path)
    return name


def _fetch(db: Session, client: CompanyExcelClient, issuer: Issuer, url: str, seen: CompanyExcelUrl | None,
           archive_root: Path, now: datetime) -> str:
    data, uploaded_at = client.file(url)
    sha = hashlib.sha256(data).hexdigest()
    known = db.execute(
        select(CompanyExcelVersion.id).where(CompanyExcelVersion.code == issuer.code, CompanyExcelVersion.sha256 == sha)
    ).first()
    outcome = "same"
    if known is None:
        file_name = _archive(archive_root, issuer.code, url, data, sha, now)
        infos = sheet_infos(data)
        published = issuer.published.get(url)
        at, rule = visible(published, now, tanshin_times(db, issuer.code))
        db.add(CompanyExcelVersion(
            code=issuer.code, source_url=url, file_name=file_name, sha256=sha, first_seen_at=now,
            uploaded_at=uploaded_at, published=published, visible_at=at, visible_rule=rule,
        ))
        outcome = "saved"
        print(f"  company_excel {issuer.code} {file_name} 新しい版 シート {len(infos)} 枚 "
              f"visible_at={at:%Y-%m-%d %H:%M:%S}（{rule}）")
    if seen is None:
        db.add(CompanyExcelUrl(code=issuer.code, url=url, first_seen_at=now, checked_at=now, sha256=sha))
    else:
        seen.checked_at, seen.sha256 = now, sha
    db.commit()
    return outcome


def ingest_issuer(db: Session, client: CompanyExcelClient, issuer: Issuer, archive_root: Path,
                  now: datetime, recheck: timedelta, counts: dict[str, int]) -> list[str]:
    try:
        urls = links(client.page(issuer.index_url), issuer.index_url, issuer)
    except (CompanyExcelError, httpx.HTTPError) as exc:
        print(f"  company_excel {issuer.code} 一覧の取得に失敗: {exc}")
        return [issuer.index_url]
    if not urls:
        print(f"  company_excel {issuer.code} 一覧に link_re・text_re に合うリンクが無い: {issuer.index_url}")
        return [issuer.index_url]
    counts["listed"] += len(urls)
    seen = {u.url: u for u in db.execute(
        select(CompanyExcelUrl).where(CompanyExcelUrl.code == issuer.code)
    ).scalars()}
    failed: list[str] = []
    for url in urls:
        row = seen.get(url)
        if row is not None and now - row.checked_at < recheck:
            counts["fresh"] += 1
            continue
        try:
            client.pause()
            counts[_fetch(db, client, issuer, url, row, archive_root, now)] += 1
        except (CompanyExcelError, httpx.HTTPError, OSError) as exc:
            db.rollback()
            print(f"  company_excel {issuer.code} {url} 失敗: {exc}")
            failed.append(url)
    return failed


def pending(db: Session, issuers: Iterable[Issuer], now: datetime, days: int) -> list[Issuer]:
    since = now - timedelta(days=days)
    return [i for i in issuers if any(since <= t <= now for t in tanshin_times(db, i.code))]


def ingest(db: Session, client: CompanyExcelClient, issuers: Iterable[Issuer], archive_root: Path,
           *, only: str | None = None, pending_days: int | None = None, now: datetime | None = None) -> list[str]:
    now = (now or datetime.now(JST).replace(tzinfo=None)).replace(microsecond=0)
    issuers = [i for i in issuers if not only or i.code == code5(only)]
    recheck = RECHECK
    if pending_days is not None:
        issuers = pending(db, issuers, now, pending_days)
        recheck = RECHECK_PENDING
        print(f"company_excel pending={len(issuers)} {' '.join(i.code for i in issuers)}".rstrip(), flush=True)
    counts = {"issuers": len(issuers), "listed": 0, "fresh": 0, "saved": 0, "same": 0}
    failed: list[str] = []
    for issuer in issuers:
        failed += ingest_issuer(db, client, issuer, archive_root, now, recheck, counts)
    print("company_excel done " + " ".join(f"{k}={v}" for k, v in counts.items()) + f" failed={len(failed)}")
    return failed


VERSIONS_SQL = (
    "SELECT id, source_url, file_name, first_seen_at, visible_at, visible_rule, published FROM company_excel_versions "
    "WHERE code = :code {cut} ORDER BY visible_at DESC, id DESC"
)


def versions(conn, code: str, as_of: datetime | None = None) -> list[dict]:
    cut = "AND visible_at <= :as_of" if as_of is not None else ""
    params = {"code": code5(code), **({"as_of": as_of.strftime(SQL_STAMP)} if as_of is not None else {})}
    return [dict(r._mapping) for r in conn.execute(text(VERSIONS_SQL.format(cut=cut)), params)]


def parse_span(raw: object, *, letters: bool) -> tuple[int, int] | None:
    s = str(raw or "").strip()
    if not s:
        return None
    m = RANGE_RE.match(s)
    what = "cols は A-Z の形" if letters else "rows は 1-60 の形"
    if not m:
        raise ValueError(what)
    ends = [m.group(1), m.group(2) or m.group(1)]
    if letters:
        if not all(e.isalpha() for e in ends):
            raise ValueError(what)
        lo, hi = (column_index_from_string(e.upper()) for e in ends)
    else:
        if not all(e.isdigit() for e in ends):
            raise ValueError(what)
        lo, hi = (int(e) for e in ends)
    if lo < 1 or hi < lo:
        raise ValueError(what)
    return lo, hi


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _show(v: object, fmt: str) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        if "%" in (fmt or ""):
            return format(v * 100, ".10g") + "%"
        return format(v, ".10g") if isinstance(v, float) else str(v)
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    s = SPACE_RE.sub(" ", str(v)).strip()
    return s if len(s) <= MAX_TEXT else s[:MAX_TEXT] + "…"


def render(path: Path, sheet: str, *, rows: tuple[int, int] | None = None, cols: tuple[int, int] | None = None,
           words: Iterable[str] = ()) -> str:
    words = [w.lower() for w in words]
    wb = _open(path)
    try:
        name = sheet if sheet in wb.sheetnames else next((n for n in wb.sheetnames if n.strip() == sheet.strip()), None)
        if name is None:
            raise ValueError(f"sheet {sheet!r} が無い。ある: {', '.join(wb.sheetnames)}")
        grid: list[tuple[int, list[tuple[int, str, bool]]]] = []
        header: list[int] = []
        numbers_seen = False
        ws = wb[name]
        ws.reset_dimensions()
        for r, row in enumerate(ws.iter_rows(), 1):
            filled = [(c, cell) for c, cell in enumerate(row, 1) if cell.value not in (None, "")]
            if not filled:
                continue
            numbers_seen = numbers_seen or any(_is_number(cell.value) for _, cell in filled)
            if not numbers_seen and len(header) < MAX_HEADER_ROWS:
                header.append(r)
            grid.append((r, [(c, _show(cell.value, getattr(cell, "number_format", "") or ""), _is_number(cell.value))
                             for c, cell in filled]))
    finally:
        wb.close()
    if words:
        picked = [g for g in grid if all(any(w in v.lower() for _, v, _ in g[1]) for w in words)]
        if not picked:
            raise ValueError(f"{sheet} に query {' '.join(words)!r} を含む行が無い")
        keep = set(header) | {r for r, _ in picked}
        if rows:
            keep = {r for r in keep if rows[0] <= r <= rows[1] or r in header}
        grid = [g for g in grid if g[0] in keep]
    else:
        lo, hi = rows or (1, MAX_ROWS)
        grid = [g for g in grid if lo <= g[0] <= hi]
    if cols:
        body = [cells for r, cells in grid if r not in header]
        numeric = {c for cells in body for c, _, num in cells if num}
        labels = {c for cells in body for c, _, _ in cells} - numeric
        grid = [(r, [x for x in cells if cols[0] <= x[0] <= cols[1] or x[0] in labels]) for r, cells in grid]
        grid = [g for g in grid if any(cols[0] <= c <= cols[1] for c, _, _ in g[1])]
    if len(grid) > MAX_ROWS:
        raise ValueError(f"{len(grid)} 行ある。rows か query で {MAX_ROWS} 行以下に絞る")
    used = sorted({c for _, cells in grid for c, _, _ in cells})
    if len(grid) * len(used) > MAX_CELLS:
        raise ValueError(f"{len(grid)} 行 × {len(used)} 列で多すぎる。rows・cols・query で {MAX_CELLS} セル以下に絞る")
    lines = ["row\t" + "\t".join(get_column_letter(c) for c in used)]
    for r, cells in grid:
        by = {c: v for c, v, _ in cells}
        lines.append(f"{r}\t" + "\t".join(by.get(c, "") for c in used))
    return "\n".join(lines)
