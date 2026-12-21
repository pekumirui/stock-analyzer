from __future__ import annotations

import calendar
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
from openpyxl import Workbook, load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.jmtba import USER_AGENT, last_modified
from app.market.briefing_visible import tanshin_times
from app.models import CompanyExcelUrl, CompanyExcelVersion
from app.point_in_time import END_OF_DAY, JST, SQL_STAMP, readable_on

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
RECENT_ONLY_GRACE = timedelta(days=7)
OLE_MAGIC = b"\xd0\xcf\x11\xe0"
TEXT_DATE_RE = re.compile(r"(20\d{2})\s*[./年]\s*(\d{1,2})\s*[./月]\s*(\d{1,2})(?!\d)(?![日\s]*(?:現在|時点|末))")
URL_MONTH_RE = re.compile(r"/(20\d{2})[/-](0[1-9]|1[0-2])/")
NAME_DATE_RE = re.compile(r"(?<!\d)(?:20)?(\d{2})(\d{2})(\d{2})(?!\d)")
BAD_TITLE_RE = re.compile(r"[\[\]:*?/\\]")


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
    recent_only: bool = False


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
        recent_only = item.get("recent_only", False)
        if not isinstance(recent_only, bool):
            raise ValueError(f"{where}: recent_only must be true or false")
        out.append(Issuer(code, str(item.get("name") or ""), index_url, re.compile(link_re) if link_re else None,
                          re.compile(text_re) if text_re else None, published, recent_only))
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


def links(index_html: str, base_url: str, issuer: Issuer) -> dict[str, str]:
    parser = _Anchors()
    parser.feed(index_html)
    out: dict[str, str] = {}
    for href, parts in parser.found:
        url, label = urljoin(base_url, href), SPACE_RE.sub(" ", "".join(parts)).strip()
        if issuer.link_re is not None and not issuer.link_re.search(url):
            continue
        if issuer.text_re is not None and not issuer.text_re.search(label):
            continue
        if len(label) >= len(out.get(url, "")):
            out[url] = label
    return dict(sorted(out.items()))


def _name_dates(url: str) -> list[date]:
    name = Path(urlparse(url).path).name
    out = []
    for m in NAME_DATE_RE.finditer(name):
        try:
            out.append(date(2000 + int(m[1]), int(m[2]), int(m[3])))
        except ValueError:
            continue
    return out


def posted_by(url: str, text: str) -> tuple[datetime, str] | None:
    uppers: list[tuple[datetime, str]] = []
    lowers: list[date] = _name_dates(url)
    for m in TEXT_DATE_RE.finditer(text or ""):
        try:
            uppers.append((datetime.combine(date(int(m[1]), int(m[2]), int(m[3])), END_OF_DAY), "text"))
        except ValueError:
            continue
    for m in URL_MONTH_RE.finditer(urlparse(url).path):
        year, month = int(m[1]), int(m[2])
        lowers.append(date(year, month, 1))
        uppers.append((datetime.combine(date(year, month, calendar.monthrange(year, month)[1]), END_OF_DAY), "url"))
    floor = max(lowers, default=date.min)
    fits = [u for u in uppers if u[0].date() >= floor]
    return min(fits) if fits else None


def visible(published: str | None, first_seen_at: datetime, url: str, text: str) -> tuple[datetime, str]:
    if published:
        return readable_on(published), "file"
    bound = posted_by(url, text)
    if bound is not None and bound[0] < first_seen_at:
        return bound
    return first_seen_at, "seen"


def as_xlsx(data: bytes) -> bytes:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as exc:
        raise CompanyExcelError(f".xls として読めない: {type(exc).__name__}: {exc}") from exc
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for sh in book.sheets():
        title = BAD_TITLE_RE.sub("_", sh.name)[:31] or "Sheet"
        while title in used:
            title = title[:28] + f"_{len(used)}"
        used.add(title)
        ws = wb.create_sheet(title)
        for r in range(sh.nrows):
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    continue
                value = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    value = xlrd.xldate_as_datetime(value, book.datemode)
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = bool(value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    continue
                ws.cell(r + 1, c + 1, value)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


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


def _store(folder: Path, name: str, data: bytes) -> None:
    path = folder / name
    if not path.exists():
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        part.replace(path)


def _archive(root: Path, code: str, url: str, data: bytes, sha: str, now: datetime) -> str:
    folder = root / code
    folder.mkdir(parents=True, exist_ok=True)
    base = Path(urlparse(url).path).name or "book.xlsx"
    name = f"{now:%Y%m%d}_{base}"
    if (folder / name).exists() and hashlib.sha256((folder / name).read_bytes()).hexdigest() != sha:
        name = f"{now:%Y%m%d}_{sha[:8]}_{base}"
    _store(folder, name, data)
    if data[:4] != OLE_MAGIC:
        return name
    _store(folder, name + ".xlsx", as_xlsx(data))
    return name + ".xlsx"


def _fetch(db: Session, client: CompanyExcelClient, issuer: Issuer, url: str, text: str,
           seen: CompanyExcelUrl | None, archive_root: Path, now: datetime) -> str:
    data, uploaded_at = client.file(url)
    sha = hashlib.sha256(data).hexdigest()
    known = db.execute(
        select(CompanyExcelVersion.id).where(CompanyExcelVersion.code == issuer.code, CompanyExcelVersion.sha256 == sha)
    ).first()
    outcome = "same"
    if known is None:
        file_name = _archive(archive_root, issuer.code, url, data, sha, now)
        infos = sheet_infos(archive_root / issuer.code / file_name)
        published = issuer.published.get(url)
        at, rule = visible(published, now, url, text)
        db.add(CompanyExcelVersion(
            code=issuer.code, source_url=url, file_name=file_name, sha256=sha, first_seen_at=now,
            uploaded_at=uploaded_at, published=published, visible_at=at, visible_rule=rule,
        ))
        outcome = "saved"
        print(f"  company_excel {issuer.code} {file_name} 新しい版 シート {len(infos)} 枚 "
              f"visible_at={at:%Y-%m-%d %H:%M:%S}（{rule}）")
    if seen is None:
        db.add(CompanyExcelUrl(code=issuer.code, url=url, first_seen_at=now, checked_at=now, sha256=sha, link_text=text))
    else:
        seen.checked_at, seen.sha256, seen.link_text = now, sha, text
    db.commit()
    return outcome


def ingest_issuer(db: Session, client: CompanyExcelClient, issuer: Issuer, archive_root: Path,
                  now: datetime, recheck: timedelta, counts: dict[str, int]) -> list[str]:
    try:
        urls = links(client.page(issuer.index_url), issuer.index_url, issuer)
    except (CompanyExcelError, httpx.HTTPError) as exc:
        print(f"  company_excel {issuer.code} 一覧の取得に失敗: {exc}")
        return [issuer.index_url]
    if not urls and not issuer.recent_only:
        print(f"  company_excel {issuer.code} 一覧に link_re・text_re に合うリンクが無い: {issuer.index_url}")
        return [issuer.index_url]
    if not urls:
        print(f"  company_excel {issuer.code} 新着だけの一覧に合うリンクが無い（失敗にしない）: {issuer.index_url}")
    counts["listed"] += len(urls)
    seen = {u.url: u for u in db.execute(
        select(CompanyExcelUrl).where(CompanyExcelUrl.code == issuer.code)
    ).scalars()}
    failed: list[str] = []
    for url, label in urls.items():
        row = seen.get(url)
        if row is not None and now - row.checked_at < recheck:
            counts["fresh"] += 1
            continue
        try:
            client.pause()
            counts[_fetch(db, client, issuer, url, label, row, archive_root, now)] += 1
        except (CompanyExcelError, httpx.HTTPError, OSError) as exc:
            db.rollback()
            print(f"  company_excel {issuer.code} {url} 失敗: {exc}")
            failed.append(url)
    last = overdue_tanshin(db, issuer, now) if issuer.recent_only else None
    if last is not None:
        print(f"  company_excel {issuer.code} 短信（{last:%Y-%m-%d %H:%M}）から "
              f"{RECENT_ONLY_GRACE.days} 日たっても新しい版が無い: {issuer.index_url}")
        failed.append(issuer.index_url)
    return failed


def overdue_tanshin(db: Session, issuer: Issuer, now: datetime) -> datetime | None:
    last = max((t for t in tanshin_times(db, issuer.code) if t <= now), default=None)
    if last is None or now - last < RECENT_ONLY_GRACE:
        return None
    newer = db.execute(select(CompanyExcelVersion.id).where(
        CompanyExcelVersion.code == issuer.code, CompanyExcelVersion.first_seen_at >= last,
    ).limit(1)).first()
    return None if newer else last


def pending(db: Session, issuers: Iterable[Issuer], now: datetime, days: int) -> list[Issuer]:
    since = now - timedelta(days=days)
    return [i for i in issuers if any(since <= t <= now for t in tanshin_times(db, i.code))]


def ingest(db: Session, client: CompanyExcelClient, issuers: Iterable[Issuer], archive_root: Path,
           *, pending_days: int | None = None, now: datetime | None = None) -> list[str]:
    now = (now or datetime.now(JST).replace(tzinfo=None)).replace(microsecond=0)
    issuers = list(issuers)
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


def revisit_visible(db: Session, client: CompanyExcelClient, issuers: Iterable[Issuer], *, apply: bool) -> list[str]:
    counts = {"versions": 0, "earlier": 0, "kept": 0, "unlisted": 0}
    failed: list[str] = []
    for issuer in issuers:
        try:
            texts = links(client.page(issuer.index_url), issuer.index_url, issuer)
        except (CompanyExcelError, httpx.HTTPError) as exc:
            print(f"  company_excel {issuer.code} 一覧の取得に失敗: {exc}")
            failed.append(issuer.index_url)
            continue
        client.pause()
        for row in db.execute(select(CompanyExcelUrl).where(CompanyExcelUrl.code == issuer.code)).scalars():
            if row.url in texts:
                row.link_text = texts[row.url]
        rows = db.execute(select(CompanyExcelVersion).where(
            CompanyExcelVersion.code == issuer.code, CompanyExcelVersion.visible_rule == "seen",
        )).scalars().all()
        for v in rows:
            counts["versions"] += 1
            if v.source_url not in texts:
                counts["unlisted"] += 1
            at, rule = visible(None, v.first_seen_at, v.source_url, texts.get(v.source_url, ""))
            if rule == "seen":
                counts["kept"] += 1
                continue
            counts["earlier"] += 1
            print(f"  company_excel {issuer.code} {v.file_name} visible_at {v.visible_at:%Y-%m-%d %H:%M} → "
                  f"{at:%Y-%m-%d %H:%M}（{rule}）")
            if apply:
                v.visible_at, v.visible_rule = at, rule
        if apply:
            db.commit()
        else:
            db.rollback()
    print("company_excel revisit " + ("apply " if apply else "dry-run ")
          + " ".join(f"{k}={v}" for k, v in counts.items()) + f" failed={len(failed)}")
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
