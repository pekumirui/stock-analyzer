from __future__ import annotations

import calendar
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, time as dtime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import JmtbaRelease, JmtbaValue
from .point_in_time import END_OF_DAY, JST

STAGES = {"sokuhou": "速報", "kakuhou": "確報"}
PUBLISH_TIME = dtime(15, 0)
PDF_SLEEP_SEC = 2.0
RETRY_BACKOFF_SEC = (5, 10, 20, 40)
SOKUHOU_LOOKBACK_MONTHS = 24
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36 stock-analyzer"
)
LINK_RE = re.compile(r'href="(https?://[^"]+/(sokuhou|kakuhou)(\d{2})(\d{2})\.pdf)"')
NUM_RE = re.compile(r"△?-?[\d,]*\d(?:\.\d+)?|-")
HEAD_RE = re.compile(r"(\d{4})年(\d{1,2})月分受注(速報|確報)")
NEXT_RE = re.compile(r"次回の掲示は(?:(\d{4})年)?(\d{1,2})月(?:(\d{1,2})日(?:\(.\))?|(下旬))(15時以降)?")


class JmtbaError(RuntimeError):
    pass


@dataclass(frozen=True)
class Cell:
    value: float
    mom: float | None
    yoy: float | None


@dataclass(frozen=True)
class Layout:
    name: str
    stage: str
    page: int
    first: str
    last: str | None
    stray: frozenset[str]
    rows: tuple[tuple[str, str], ...]
    sums: tuple[tuple[str, tuple[str, ...]], ...]

    def covers(self, stage: str, page: int, month: str) -> bool:
        return self.stage == stage and self.page == page and self.first <= month <= (self.last or "9999-12")


@dataclass(frozen=True)
class Fix:
    month: str
    stage: str
    page: int
    series: str
    field: str
    printed: float
    value: float


@dataclass(frozen=True)
class Registry:
    series: tuple[dict[str, Any], ...]
    layouts: tuple[Layout, ...]
    fixes: tuple[Fix, ...]

    def pages(self, stage: str) -> list[int]:
        return sorted({lay.page for lay in self.layouts if lay.stage == stage})


@dataclass(frozen=True)
class Report:
    stage: str
    month: str
    next_scheduled_at: datetime | None
    cells: dict[str, Cell]


@dataclass(frozen=True)
class Row:
    own: str
    before: str
    after: str
    nums: tuple[str, ...]


@dataclass(frozen=True)
class Link:
    url: str
    stage: str
    yymm: str

    @property
    def name(self) -> str:
        return f"{self.stage}{self.yymm}.pdf"


@dataclass(frozen=True)
class Pdf:
    text: str
    created_at: datetime | None


def load_registry(path: Path | None = None) -> Registry:
    if path is None:
        from . import config as _config
        path = _config.JMTBA_SERIES_PATH
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = [s["id"] for s in raw["series"]]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: series id が重なっている")
    known = set(ids)
    layouts = []
    for lay in raw["layouts"]:
        used = {sid for _, sid in lay["rows"]} | {t for t, _ in lay["sums"]} | {p for _, ps in lay["sums"] for p in ps}
        if used - known:
            raise ValueError(f"{path}: {lay['name']} に登録の無い series: {sorted(used - known)}")
        layouts.append(Layout(
            lay["name"], lay["stage"], lay["page"], lay["from"], lay["to"], frozenset(lay["stray"]),
            tuple((label, sid) for label, sid in lay["rows"]),
            tuple((total, tuple(parts)) for total, parts in lay["sums"]),
        ))
    fixes = tuple(Fix(f["month"], f["stage"], f["page"], f["series"], f["field"], f["printed"], f["value"])
                  for f in raw.get("fixes", []))
    return Registry(tuple(raw["series"]), tuple(layouts), fixes)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def _number(token: str) -> float | None:
    if token == "-":
        return None
    return -float(token[1:].replace(",", "")) if token.startswith("△") else float(token.replace(",", ""))


def _rows(page: str) -> list[Row]:
    found: list[tuple[str, str, tuple[str, ...]]] = []
    pending = ""
    for raw in page.splitlines():
        line = unicodedata.normalize("NFKC", raw)
        line = re.sub(r"△\s+(?=\d)", "△", re.sub(r"(?<=\d)-(?=\s|$)", " -", line))
        label, nums = [], []
        for tok in line.split():
            if NUM_RE.fullmatch(tok):
                nums.append(tok)
            elif len(nums) < 3:
                label.append(tok)
        if len(nums) >= 3:
            found.append((pending if found else "", "".join(label), tuple(nums)))
            pending = ""
        else:
            pending += "".join(label)
    return [
        Row(own, before, found[i + 1][0] if i + 1 < len(found) else "", nums)
        for i, (before, own, nums) in enumerate(found)
    ]


def _fits(text: str, label: str, stray: frozenset[str]) -> bool:
    if [c for c in text if c not in stray] != [c for c in label if c not in stray]:
        return False
    rest = iter(text)
    return all(c in rest for c in label)


def _row_fits(row: Row, label: str, stray: frozenset[str]) -> bool:
    return any(_fits(t, label, stray) for t in (row.own, row.before + row.own, row.own + row.after))


def _mismatch(layout: Layout, found: list[Row]) -> str | None:
    if len(found) != len(layout.rows):
        return f"{layout.name}: 行数 {len(found)}（表は {len(layout.rows)}）"
    for i, (row, (label, _)) in enumerate(zip(found, layout.rows)):
        if not _row_fits(row, label, layout.stray):
            return f"{layout.name}: {i + 1} 行目は「{label}」のはずが「{row.before}|{row.own}|{row.after}」"
    return None


def _cells(layout: Layout, found: list[Row]) -> dict[str, Cell]:
    out: dict[str, Cell] = {}
    for row, (label, sid) in zip(found, layout.rows):
        value, mom, yoy = (_number(t) for t in row.nums[:3])
        if value is None:
            raise JmtbaError(f"{layout.name}: 「{label}」の値が無い")
        cell = Cell(value, mom, yoy)
        if out.setdefault(sid, cell) != cell:
            raise JmtbaError(f"{layout.name}: {sid} が同じ表に 2 回あり値が違う")
    return out


def _check_sums(sums: Iterable[tuple[str, tuple[str, ...]]], cells: dict[str, Cell]) -> None:
    for total, parts in sums:
        got = sum(cells[p].value for p in parts)
        if cells[total].value != got:
            raise JmtbaError(f"{total} {cells[total].value:,.0f} が内訳の和 {got:,.0f} と合わない")


def _scheduled(match: re.Match[str], month: str) -> datetime:
    year_text, mon_text, day_text, late, at_three = match.groups()
    y, m = int(month[:4]), int(mon_text)
    if year_text:
        y = int(year_text)
    elif (y, m) <= (int(month[:4]), int(month[5:7])):
        y += 1
    day = calendar.monthrange(y, m)[1] if late else int(day_text)
    return datetime.combine(date(y, m, day), PUBLISH_TIME if at_three else END_OF_DAY)


def parse(text: str, stage: str, registry: Registry) -> Report:
    pages = text.split("\f")
    head = HEAD_RE.search(_norm(pages[0]))
    if head is None or head.group(3) != STAGES[stage]:
        raise JmtbaError(f"{STAGES[stage]}の見出し（YYYY年M月分受注{STAGES[stage]}）が無い")
    month = f"{int(head.group(1)):04d}-{int(head.group(2)):02d}"
    nxt = NEXT_RE.search(_norm(pages[0]))
    cells: dict[str, Cell] = {}
    for page in registry.pages(stage):
        found = _rows(pages[page]) if page < len(pages) else []
        checked = [(lay, _mismatch(lay, found)) for lay in registry.layouts if lay.covers(stage, page, month)]
        fitting = [lay for lay, miss in checked if miss is None]
        if len(fitting) != 1:
            misses = [miss for _, miss in checked if miss] or ["候補の表が無い"]
            raise JmtbaError(f"{month} {STAGES[stage]} {page + 1} ページ目が登録の表と合わない: " + " / ".join(misses))
        layout = fitting[0]
        page_cells = _cells(layout, found)
        for fix in registry.fixes:
            if (fix.month, fix.stage, fix.page) == (month, stage, page) and getattr(page_cells[fix.series], fix.field) == fix.printed:
                page_cells[fix.series] = replace(page_cells[fix.series], **{fix.field: fix.value})
        _check_sums(layout.sums, page_cells)
        for sid, cell in page_cells.items():
            if cells.setdefault(sid, cell) != cell:
                raise JmtbaError(f"{month} {sid} がページによって違う")
    return Report(stage, month, _scheduled(nxt, month) if nxt else None, cells)


def readable_from(first_seen_at: datetime, pdf_created_at: datetime | None, scheduled_at: datetime | None,
                  uploaded_at: datetime | None) -> datetime:
    if scheduled_at is None:
        if uploaded_at is None:
            return first_seen_at
        shown = max(uploaded_at, pdf_created_at or uploaded_at)
        return min(datetime.combine(shown.date(), END_OF_DAY), first_seen_at)
    late = pdf_created_at is not None and pdf_created_at > scheduled_at
    return min(datetime.combine(pdf_created_at.date(), END_OF_DAY) if late else scheduled_at, first_seen_at)


def _previous_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def published_on(readable: datetime, pdf_created_at: datetime | None, scheduled_at: datetime | None,
                 uploaded_at: datetime | None) -> date:
    return (pdf_created_at or readable).date() if scheduled_at is None and uploaded_at is None else readable.date()


def release_times(db) -> dict[tuple[str, str], tuple[datetime, date]]:
    rows = db.execute(select(
        JmtbaRelease.stage, JmtbaRelease.month, JmtbaRelease.first_seen_at,
        JmtbaRelease.pdf_created_at, JmtbaRelease.next_scheduled_at, JmtbaRelease.uploaded_at,
    )).all()
    announced = {(r.stage, r.month): r.next_scheduled_at for r in rows}
    out = {}
    for r in rows:
        scheduled = announced.get((r.stage, _previous_month(r.month)))
        readable = readable_from(r.first_seen_at, r.pdf_created_at, scheduled, r.uploaded_at)
        out[(r.stage, r.month)] = (readable, published_on(readable, r.pdf_created_at, scheduled, r.uploaded_at))
    return out


def announced(db, registry: Registry, after: datetime) -> list[tuple[str, str, datetime, frozenset[str]]]:
    latest = {}
    for stage, month, at in db.execute(select(JmtbaRelease.stage, JmtbaRelease.month, JmtbaRelease.next_scheduled_at)
                                       .order_by(JmtbaRelease.month)):
        latest[stage] = (month, at)
    out = []
    for stage, (month, at) in latest.items():
        if at is None or at <= after:
            continue
        y, m = int(month[:4]), int(month[5:7])
        due = f"{y + 1:04d}-01" if m == 12 else f"{y:04d}-{m + 1:02d}"
        ids = frozenset(sid for lay in registry.layouts if lay.stage == stage and lay.first <= due <= (lay.last or "9999-12")
                        for _, sid in lay.rows)
        out.append((stage, due, at, ids))
    return out


def _links(index_html: str) -> list[Link]:
    seen: dict[str, Link] = {}
    for url, stage, yy, mm in LINK_RE.findall(index_html):
        seen.setdefault(url, Link(url, stage, yy + mm))
    return list(seen.values())


def _recent_sokuhou(base: str, today: date, months: int = SOKUHOU_LOOKBACK_MONTHS) -> list[Link]:
    out = []
    y, m = today.year, today.month
    for _ in range(months):
        out.append(Link(f"{base.rstrip('/')}/{y:04d}/{m:02d}/sokuhou{y % 100:02d}{m:02d}.pdf", "sokuhou", f"{y % 100:02d}{m:02d}"))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out


def pdf_created_at(info: str) -> datetime | None:
    m = re.search(r"^CreationDate:\s*(\S+)", info, re.M)
    if not m:
        return None
    raw = m.group(1).replace("Z", "+00:00")
    raw = re.sub(r"([+-]\d{2})$", r"\1:00", raw)
    try:
        at = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return at.astimezone(JST).replace(tzinfo=None) if at.tzinfo else at


def last_modified(r: httpx.Response) -> datetime | None:
    raw = r.headers.get("Last-Modified")
    try:
        at = parsedate_to_datetime(raw) if raw else None
    except (TypeError, ValueError):
        return None
    return at.astimezone(JST).replace(tzinfo=None) if at is not None and at.tzinfo else None


def read_pdf(data: bytes) -> Pdf:
    if shutil.which("pdftotext") is None or shutil.which("pdfinfo") is None:
        raise OSError("pdftotext / pdfinfo が無い（apt install poppler-utils）")
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        text = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", f.name, "-"],
                              capture_output=True, check=True, timeout=60).stdout.decode("utf-8", "replace")
        info = subprocess.run(["pdfinfo", "-isodates", f.name],
                              capture_output=True, check=True, timeout=60).stdout.decode("utf-8", "replace")
    return Pdf(text, pdf_created_at(info))


class JmtbaClient:
    def __init__(self, index_url: str | None = None, timeout: float = 60.0,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        if index_url is None:
            from . import config as _config
            index_url = _config.JMTBA_INDEX_URL
        self.index_url = index_url
        self._sleep = sleep
        self._client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout,
                                    follow_redirects=True, transport=transport)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> JmtbaClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def index(self) -> str:
        return self._get(self.index_url).text

    def pdf(self, url: str, missing_ok: bool = False) -> tuple[bytes, datetime | None] | None:
        r = self._get(url, missing_ok=missing_ok)
        return None if r is None else (r.content, last_modified(r))

    def uploaded_at(self, url: str) -> datetime | None:
        r = self._get(url, missing_ok=True, method="HEAD")
        return None if r is None else last_modified(r)

    def pause(self) -> None:
        self._sleep(PDF_SLEEP_SEC)

    def _get(self, url: str, missing_ok: bool = False, method: str = "GET") -> httpx.Response | None:
        for wait in RETRY_BACKOFF_SEC:
            try:
                r = self._client.request(method, url)
            except httpx.TransportError as exc:
                print(f"  {type(exc).__name__} → {wait}秒待って再試行 ({url})")
                self._sleep(wait)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                print(f"  HTTP {r.status_code} → {wait}秒待って再試行 ({url})")
                self._sleep(wait)
                continue
            if r.status_code == 404 and missing_ok:
                return None
            if r.status_code != 200:
                raise JmtbaError(f"HTTP {r.status_code} {url}")
            return r
        raise JmtbaError(f"リトライ上限に達した: {url}")


def _archive(root: Path | None, name: str, data: bytes, today: date) -> None:
    if root is None:
        return
    digest = hashlib.sha256(data).hexdigest()
    stem = name.removesuffix(".pdf")
    try:
        same_name = [p for p in root.glob(f"{stem}*.pdf") if re.fullmatch(rf"{stem}(_\d{{8}})?\.pdf", p.name)]
        if any(hashlib.sha256(p.read_bytes()).hexdigest() == digest for p in same_name):
            return
        path = root / (f"{stem}_{today:%Y%m%d}.pdf" if same_name else name)
        root.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError as exc:
        print(f"  warn jmtba archive {name}: {exc}")


def _stored_cells(db: Session, month: str, stage: str) -> dict[str, Cell]:
    return {
        r.series_id: Cell(r.value, r.mom, r.yoy)
        for r in db.execute(select(JmtbaValue).where(JmtbaValue.month == month, JmtbaValue.stage == stage)).scalars()
    }


def _write(db: Session, link: Link, report: Report, data: bytes, created_at: datetime | None,
           uploaded_at: datetime | None, now: datetime, *, backfill: bool) -> str:
    sha = hashlib.sha256(data).hexdigest()
    prev = db.get(JmtbaRelease, (report.month, report.stage))
    if prev is not None and prev.sha256 != sha and not backfill and _stored_cells(db, report.month, report.stage) != report.cells:
        raise JmtbaError(f"{report.month} {STAGES[report.stage]} は持っている版と値が違う（{prev.source_url} → {link.url}）。訂正なら手で確かめてから --backfill")
    from .db import upsert

    upsert(db, JmtbaRelease, [{
        "month": report.month, "stage": report.stage, "source_url": link.url, "sha256": sha,
        "pdf_created_at": created_at, "next_scheduled_at": report.next_scheduled_at,
        "first_seen_at": prev.first_seen_at if prev is not None else now,
        "uploaded_at": (prev.uploaded_at if prev is not None else None) or uploaded_at,
    }], commit=False)
    db.execute(delete(JmtbaValue).where(JmtbaValue.month == report.month, JmtbaValue.stage == report.stage))
    upsert(db, JmtbaValue, [
        {"series_id": sid, "month": report.month, "stage": report.stage, "value": c.value, "mom": c.mom, "yoy": c.yoy}
        for sid, c in sorted(report.cells.items())
    ], commit=False)
    db.commit()
    return "new" if prev is None else ("same" if prev.sha256 == sha else "replaced")


def ingest(db: Session, client: JmtbaClient, registry: Registry, *, backfill: bool = False,
           archive_root: Path | None = None, now: datetime | None = None,
           read: Callable[[bytes], Pdf] = read_pdf) -> list[str]:
    now = now or datetime.now(JST).replace(tzinfo=None)
    listed = _links(client.index())
    if not listed:
        raise JmtbaError(f"一覧に速報・確報の PDF が無い: {client.index_url}")
    probed: list[Link] = []
    if backfill:
        base = listed[0].url.split("/uploads/")[0] + "/uploads"
        probed = [lk for lk in _recent_sokuhou(base, now.date()) if lk.url not in {x.url for x in listed}]
        todo = listed + probed
    else:
        known = set(db.execute(select(JmtbaRelease.source_url)).scalars())
        todo = [lk for lk in listed if lk.url not in known]
    counts = {"new": 0, "same": 0, "replaced": 0, "missing": 0}
    failed: list[str] = []
    for link in sorted(todo, key=lambda lk: (lk.stage, lk.yymm)):
        try:
            got = client.pdf(link.url, missing_ok=link in probed)
            client.pause()
            if got is None:
                counts["missing"] += 1
                continue
            data, uploaded_at = got
            _archive(archive_root, link.name, data, now.date())
            pdf = read(data)
            report = parse(pdf.text, link.stage, registry)
            if link.stage == "kakuhou" and report.month[2:4] + report.month[5:7] != link.yymm:
                raise JmtbaError(f"見出しの月 {report.month} がファイル名と違う")
            outcome = _write(db, link, report, data, pdf.created_at, uploaded_at, now, backfill=backfill)
            counts[outcome] += 1
            if outcome != "same":
                print(f"  jmtba {link.name} {report.month} {STAGES[report.stage]} {outcome} {len(report.cells)} 系列")
        except (JmtbaError, httpx.HTTPError, OSError, subprocess.SubprocessError) as exc:
            db.rollback()
            print(f"  jmtba {link.name} 失敗: {exc}")
            failed.append(link.name)
    counts["uploaded"] = _fill_uploaded(db, client)
    print(f"jmtba done listed={len(listed)} todo={len(todo)} " + " ".join(f"{k}={v}" for k, v in counts.items())
          + f" failed={len(failed)}")
    return failed


def _fill_uploaded(db: Session, client: JmtbaClient) -> int:
    filled = 0
    for row in db.execute(select(JmtbaRelease).where(JmtbaRelease.uploaded_at.is_(None))).scalars().all():
        try:
            at = client.uploaded_at(row.source_url)
        except (JmtbaError, httpx.HTTPError) as exc:
            print(f"  warn jmtba Last-Modified {row.source_url}: {exc}")
            at = None
        client.pause()
        if at is not None:
            row.uploaded_at = at
            db.commit()
            filled += 1
    return filled

