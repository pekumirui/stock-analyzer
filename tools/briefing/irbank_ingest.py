#!/usr/bin/env python3
"""IR BANK が保管する過去の決算説明資料 PDF を data/briefing へ一度だけ取る（KAB-330）。

TDnet は約 30 日で開示を消す。毎日の分は jobs/market/tdnet_briefing_r2.py（cron 22:10）が取る。
このツールは cron に入れない。止め方は jobs/xbrl/tdnet_pdf_ingest.py と同じ。

会社ごとの開示一覧 GET /v1/securities/{4桁}/disclosures を読む。読み終えた社は次回飛ばす（--rescan のときは読み直す）。表題は
app.market.briefing_title.is_material_title。PDF は GET /v1/disclosures/{14桁}/pdf。鍵は環境変数 IRBANK_API_KEY（KAB-900）。
API の番号は 14 桁なので、TDnet の PDF 名と同じ 18 桁（1401 + 14 桁）にして索引に入れる。
保存先とファイル名は TDnet のジョブと同じ。索引は briefing_documents（source=irbank）。
開示番号（18 桁、またはその末尾 14 桁）が索引にあれば取り直さない。TDnet 済みも同じ。

API の 1 日の上限を使い切るか 5xx が続いたら stopped=rate_limited で止める（終了コード 0）。
その銘柄は briefing_irbank_scans に書かないので、次の実行が続きから。
PDF の取得に失敗した銘柄も書かない（404 だけなら書く）。成功した PDF は索引にあるので取り直さない。
PDF を書く直前に shutil.disk_usage(--dest).free を見る。空きが MIN_FREE_BYTES 未満なら、
その社は scans に書かず stopped=disk_low、終了コード 0。一時ファイルの直前も同じ。
同じ code の既存索引と今回の一覧を合わせた最新の日付から 1 年以上前の PDF は data/briefing に置かない。
一時ファイルへ書き、その会社の分だけ jobs/market/briefing_offsite.py と同じバッチで OneDrive へ送る。
一致したものだけ索引を最初から onedrive で書く。最新そのものは手元に残す。
--limit はこの実行の社数。--dry-run は一覧だけ見て、PDF も索引も進捗も書かない。
--rescan は briefing_irbank_scans を無視して一覧を読み直す。--code とも --all とも併用できる。
索引にある PDF は取り直さないが、一覧は毎回先頭の社から読むので、--all --rescan は 1 日の上限で止まると先へ進まない。

  python tools/briefing/irbank_ingest.py --code 7203 --rescan --dry-run
  python tools/briefing/irbank_ingest.py --all --limit 80
  deploy/cron-run.sh tools/briefing/irbank_ingest.py --all --limit 80

最後の 1 行: irbank_briefing stopped=<done|limit|rate_limited|disk_low> companies=… listed=…
saved=… skipped=… reindexed=… missing=… failed=… remaining=…
remaining は実行後にまだ scans が無い対象社数。--rescan で読み直した社は数えない。
--dry-run は進捗を書かないので、見た社も残る。
表は jobs/migrate.py（init_db）が作る。
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
from sqlalchemy.orm import Session

from app import config, irbank_api
from app.db import SessionLocal, init_db, run_sqlite_write, upsert
from app.market.briefing_store import (
    SOURCE_IRBANK,
    STATUS_SAVED,
    STORAGE_LOCAL,
    STORAGE_ONEDRIVE,
    record_briefing,
    saved_document_ids,
)
from app.market.briefing_title import is_material_title
from app.models import BriefingDocument, BriefingIrbankScan, Stock
from jobs._r2common import (
    abort_if_disconnected,
    fail_if_mount_down,
    is_mount_disconnect_error,
    jst_today,
)
from jobs.market import briefing_offsite
from jobs.monthly.tdnet_monthly_r2 import dest_path
from app.offsite_settings import offsite_settings_from_env
from jobs.ops.backup_db import (
    RcloneRunFn,
    make_rclone_runner,
)
from app.share_paths import share_path
from jobs.xbrl.tdnet_pdf_ingest import Missing, RateLimited, fetch_pdf

SINCE = date(2000, 1, 1)
PDF_NAME_HEAD = "1401"
MIN_FREE_BYTES = 25 * 1024 * 1024 * 1024
DEFAULT_DEST = str(share_path("briefing"))
JST = ZoneInfo("Asia/Tokyo")
_ORDINARY = frozenset({"011", "021"})
_REIT = "013"
_ETF = frozenset({"014", "023"})
_FUND_WORD = ("ファンド", "投資信託", "ＥＴＦ", "ＥＴＮ", "ETF", "ETN")
_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}[0-9]?$")


@dataclass(frozen=True)
class Issuer:
    code: str
    code4: str
    name: str


@dataclass(frozen=True)
class Disclosure:
    document_id: str
    pdf_id: str
    code4: str
    title: str
    pubdate: str


@dataclass
class CompanyCounts:
    listed: int = 0
    saved: int = 0
    skipped: int = 0
    reindexed: int = 0
    missing: int = 0
    failed: int = 0


@dataclass
class CompanyOutcome:
    counts: CompanyCounts = field(default_factory=CompanyCounts)
    status: str = "ok"
    detail: str = ""


@dataclass
class RunStats:
    stopped: str = "done"
    companies: int = 0
    listed: int = 0
    saved: int = 0
    skipped: int = 0
    reindexed: int = 0
    missing: int = 0
    failed: int = 0
    remaining: int = 0
    exit_code: int = 0
    lines: list[str] = field(default_factory=list)

    def add(self, counts: CompanyCounts) -> None:
        self.companies += 1
        self.listed += counts.listed
        self.saved += counts.saved
        self.skipped += counts.skipped
        self.reindexed += counts.reindexed
        self.missing += counts.missing
        self.failed += counts.failed

    def line(self, *, dry_run: bool) -> str:
        head = "irbank_briefing dry_run" if dry_run else "irbank_briefing"
        return (
            f"{head} stopped={self.stopped} companies={self.companies} listed={self.listed} "
            f"saved={self.saved} skipped={self.skipped} reindexed={self.reindexed} "
            f"missing={self.missing} failed={self.failed} remaining={self.remaining}"
        )


def code5(raw: str) -> str:
    s = raw.strip().upper()
    if not _CODE_RE.fullmatch(s):
        raise ValueError(f"code は 4〜5 桁の英数字です: {raw}")
    return s + "0" if len(s) == 4 else s


def code4_of(code: str) -> str:
    text = code.strip().upper()
    return text[:4] if len(text) >= 5 else text


def _fundish(name: str | None) -> bool:
    text = unicodedata.normalize("NFKC", name or "")
    return any(word in text for word in _FUND_WORD)


def is_briefing_issuer(category: str | None, name: str | None) -> bool:
    cat = (category or "").strip()
    if cat in _ETF:
        return False
    if cat == _REIT:
        folded = unicodedata.normalize("NFKC", name or "")
        return "ファンド" not in folded and "インフラ" not in folded
    if cat in _ORDINARY:
        return True
    if cat:
        return False
    return not _fundish(name)


def exclusion_reason(category: str | None, name: str | None) -> str | None:
    if is_briefing_issuer(category, name):
        return None
    cat = (category or "").strip()
    if cat in _ETF:
        return "etf"
    if cat == _REIT:
        folded = unicodedata.normalize("NFKC", name or "")
        if "ファンド" in folded:
            return "fund"
        if "インフラ" in folded:
            return "infra"
        return "reit"
    if not cat:
        return "fund-name"
    return "category"


def _pick(group: list[Stock]) -> Stock:
    return min(group, key=lambda s: (not str(s.code).endswith("0"), str(s.code)))


def issuers(
    db: Session, codes: list[str] | None, *, rescan: bool = False,
) -> tuple[list[Issuer], list[str]]:
    db.rollback()
    try:
        return _issuers(db, codes, rescan=rescan)
    finally:
        db.rollback()


def _issuers(
    db: Session, codes: list[str] | None, *, rescan: bool = False,
) -> tuple[list[Issuer], list[str]]:
    stocks = db.query(Stock).order_by(Stock.code).all()
    by_code = {str(s.code): s for s in stocks}
    scanned4 = {code4_of(str(code)) for (code,) in db.query(BriefingIrbankScan.code)}
    notes: list[str] = []
    grouped: dict[str, list[Stock]] = {}

    def take(stock: Stock) -> None:
        key = code4_of(str(stock.code))
        grouped.setdefault(key, []).append(stock)

    if codes is None:
        for stock in stocks:
            if is_briefing_issuer(stock.product_category, stock.name):
                take(stock)
    else:
        seen4: set[str] = set()
        for code in codes:
            stock = by_code.get(code)
            if stock is None:
                notes.append(f"skip unknown {code}")
                continue
            reason = exclusion_reason(stock.product_category, stock.name)
            if reason:
                notes.append(f"skip excluded {code} {reason} {stock.name or ''}".rstrip())
                continue
            key = code4_of(code)
            if key in seen4:
                continue
            seen4.add(key)
            group = [
                s for s in stocks
                if code4_of(str(s.code)) == key and is_briefing_issuer(s.product_category, s.name)
            ]
            for item in group:
                take(item)

    out: list[Issuer] = []
    for key in sorted(grouped):
        stock = _pick(grouped[key])
        if key in scanned4 and not rescan:
            if codes is not None:
                notes.append(f"skip scanned {stock.code}")
            continue
        out.append(Issuer(code=str(stock.code), code4=key, name=str(stock.name or "")))
    return out, notes


def listed(rows: list[dict], issuer: Issuer) -> list[Disclosure]:
    return [
        Disclosure(PDF_NAME_HEAD + d.disclosure_no, d.disclosure_no, issuer.code4, d.title or "", f"{d.disclosed_at:%Y-%m-%d %H:%M:%S}")
        for d in irbank_api.tdnet_rows(rows, issuer.code)
    ]


def select_materials(items: list[Disclosure]) -> list[Disclosure]:
    picked = [item for item in items if is_material_title(item.title)]
    picked.sort(key=lambda item: (item.pubdate, item.document_id), reverse=True)
    return picked


def fetch_list(client: httpx.Client, code4: str, pause: Callable[[], None]) -> list[dict]:
    def fetch(url: str, params: dict) -> httpx.Response:
        pause()
        return irbank_api.get(client, url, params)

    try:
        return irbank_api.disclosures(fetch, code4, SINCE, jst_today())
    except (irbank_api.DailyLimit, irbank_api.Unavailable) as exc:
        raise RateLimited(str(exc)) from exc


def read_pdf(path: Path) -> bytes | None:
    try:
        if not path.is_file():
            return None
        data = path.read_bytes()
    except OSError as exc:
        if is_mount_disconnect_error(exc):
            raise
        return None
    if data.startswith(b"%PDF"):
        return data
    return None


def write_pdf(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def _index(
    issuer: Issuer,
    item: Disclosure,
    rel_path: str,
    data: bytes,
    *,
    storage: str = STORAGE_LOCAL,
) -> None:
    record_briefing(
        source=SOURCE_IRBANK,
        document_id=item.document_id,
        code=issuer.code,
        company_name=issuer.name or None,
        pubdate=item.pubdate,
        title=item.title,
        rel_path=rel_path,
        url=irbank_api.pdf_url(item.pdf_id),
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        storage=storage,
    )


def _already_indexed(items: list[Disclosure]) -> set[str]:
    keys: list[str] = []
    for item in items:
        keys.append(item.document_id)
        keys.append(item.pdf_id)
    found = saved_document_ids(keys)
    return {item.document_id for item in items if item.document_id in found or item.pdf_id in found}


def mark_scanned(issuer: Issuer, counts: CompanyCounts) -> None:
    row = {
        "code": issuer.code,
        "scanned_at": datetime.now(JST).replace(tzinfo=None),
        "listed": counts.listed,
        "saved": counts.saved,
        "skipped": counts.skipped,
        "reindexed": counts.reindexed,
        "missing": counts.missing,
        "failed": counts.failed,
    }
    db = SessionLocal()
    try:
        run_sqlite_write(db, lambda: upsert(db, BriefingIrbankScan, [row], commit=False))
    finally:
        db.close()


def _pause(sleep: float, state: dict[str, int]) -> None:
    if state["n"] and sleep:
        time.sleep(sleep)
    state["n"] += 1


@dataclass
class _Staged:
    item: Disclosure
    rel_path: str
    data: bytes


def _indexed_days(code: str) -> list[date]:
    db = SessionLocal()
    try:
        rows = (
            db.query(BriefingDocument.rel_path, BriefingDocument.pubdate)
            .filter(BriefingDocument.code == code, BriefingDocument.status == STATUS_SAVED)
            .all()
        )
    finally:
        db.close()
    days: list[date] = []
    for rel, pub in rows:
        day = briefing_offsite.document_day(rel or "", pub or "")
        if day is not None:
            days.append(day)
    return days


def _cutoff(issuer: Issuer, materials: list[Disclosure]) -> date | None:
    days = _indexed_days(issuer.code)
    for item in materials:
        day = briefing_offsite.document_day("", item.pubdate)
        if day is not None:
            days.append(day)
    if not days:
        return None
    return briefing_offsite.year_before(max(days))


def _is_old(item: Disclosure, cutoff: date | None) -> bool:
    if cutoff is None:
        return False
    day = briefing_offsite.document_day("", item.pubdate)
    return day is not None and day <= cutoff


def disk_is_low(dest: Path, disk_usage: Callable[[Path], object]) -> bool:
    try:
        target = dest if dest.exists() else dest.parent
        free = getattr(disk_usage(target), "free", None)
    except OSError:
        return True
    if isinstance(free, bool) or not isinstance(free, int):
        return True
    return free < MIN_FREE_BYTES


def _ship_old(
    staged: list[_Staged],
    temp_root: Path,
    issuer: Issuer,
    *,
    run: RcloneRunFn,
    environ: Mapping[str, str] | None,
    log: Callable[[str], None],
) -> tuple[int, int]:
    saved = failed = 0
    offset = 0
    while offset < len(staged):
        chunk = staged[offset:offset + briefing_offsite.BATCH_SIZE]
        offset += len(chunk)
        by_rel = {item.rel_path: item for item in chunk}

        def commit(pdf: briefing_offsite.LocalPdf, _by: dict[str, _Staged] = by_rel) -> None:
            item = _by[pdf.rel_path]
            _index(issuer, item.item, item.rel_path, item.data, storage=STORAGE_ONEDRIVE)

        result = briefing_offsite.deliver_matches(
            temp_root,
            [briefing_offsite.LocalPdf(item.rel_path, temp_root / item.rel_path) for item in chunk],
            run=run,
            commit=commit,
            environ=environ,
        )
        saved += len(result.ok)
        failed += len(result.failed) + len(result.missing)
        for rel in result.ok:
            log(f"offsite {rel}")
        for rel in result.missing:
            log(f"fail {rel}: missing")
        for rel, reason in result.failed:
            log(f"fail {rel}: {reason}")
    return saved, failed


def process_company(
    client: httpx.Client,
    issuer: Issuer,
    dest: Path,
    *,
    sleep: float,
    dry_run: bool,
    pause_state: dict[str, int],
    log: Callable[[str], None],
    disk_usage: Callable[[Path], object] = shutil.disk_usage,
    rclone: RcloneRunFn | None = None,
    environ: Mapping[str, str] | None = None,
) -> CompanyOutcome:
    outcome = CompanyOutcome()
    counts = outcome.counts
    try:
        rows = fetch_list(client, issuer.code4, lambda: _pause(sleep, pause_state))
    except RateLimited as exc:
        outcome.status = "rate_limited"
        outcome.detail = str(exc)
        return outcome
    materials = select_materials(listed(rows, issuer))
    counts.listed = len(materials)
    indexed = _already_indexed(materials)
    cutoff = None if dry_run else _cutoff(issuer, materials)
    staged: list[_Staged] = []
    temp_dir: tempfile.TemporaryDirectory | None = None
    temp_root: Path | None = None
    try:
        for item in materials:
            if item.document_id in indexed:
                counts.skipped += 1
                log(f"skip indexed {issuer.code} {item.document_id} {item.pubdate} {item.title}")
                continue
            if dry_run:
                log(f"todo {issuer.code} {item.document_id} {item.pubdate} {item.title}")
                continue
            path = dest_path(dest, item.pubdate, issuer.code4, issuer.name, item.title)
            try:
                existing = read_pdf(path)
                if existing is not None:
                    _index(issuer, item, path.relative_to(dest).as_posix(), existing)
                    counts.reindexed += 1
                    log(f"reindexed {path.relative_to(dest).as_posix()}")
                    continue
                _pause(sleep, pause_state)
                data = fetch_pdf(client, item.pdf_id)
                if disk_is_low(dest, disk_usage):
                    outcome.status = "disk_low"
                    break
                if _is_old(item, cutoff):
                    if temp_dir is None:
                        temp_dir = tempfile.TemporaryDirectory(prefix="irbank-briefing-")
                        temp_root = Path(temp_dir.name)
                    staged_path = dest_path(temp_root, item.pubdate, issuer.code4, issuer.name, item.title)
                    write_pdf(staged_path, data)
                    staged.append(_Staged(
                        item=item,
                        rel_path=staged_path.relative_to(temp_root).as_posix(),
                        data=data,
                    ))
                    continue
                write_pdf(path, data)
                _index(issuer, item, path.relative_to(dest).as_posix(), data)
                counts.saved += 1
                log(f"saved {path.relative_to(dest).as_posix()} ({len(data)} bytes)")
            except RateLimited as exc:
                outcome.status = "rate_limited"
                outcome.detail = str(exc)
                break
            except Missing as exc:
                counts.missing += 1
                log(f"missing {item.document_id} {exc}")
            except Exception as exc:
                down = abort_if_disconnected("irbank_briefing", dest, exc)
                if down is not None:
                    raise
                counts.failed += 1
                log(f"fail {item.document_id} {type(exc).__name__}: {exc}")
        if staged and temp_root is not None and not dry_run:
            runner = rclone
            if runner is None:
                runner = make_rclone_runner(offsite_settings_from_env(environ).rclone_bin)
            shipped, broken = _ship_old(
                staged, temp_root, issuer, run=runner, environ=environ, log=log,
            )
            counts.saved += shipped
            counts.failed += broken
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()
    if not dry_run and outcome.status == "ok" and counts.failed == 0:
        mark_scanned(issuer, counts)
    return outcome


def run(
    db: Session,
    dest: Path,
    *,
    codes: list[str] | None,
    limit: int | None = None,
    sleep: float = 1.0,
    dry_run: bool = False,
    rescan: bool = False,
    client: httpx.Client | None = None,
    log: Callable[[str], None] | None = None,
    disk_usage: Callable[[Path], object] = shutil.disk_usage,
    rclone: RcloneRunFn | None = None,
    environ: Mapping[str, str] | None = None,
) -> RunStats:
    write = print if log is None else log
    stats = RunStats()
    todo, notes = issuers(db, codes, rescan=rescan)
    for note in notes:
        write(note)
    own = client is None
    client = client or irbank_api.client()
    pause_state = {"n": 0}
    try:
        for index, issuer in enumerate(todo):
            if limit is not None and index >= limit:
                stats.stopped = "limit"
                break
            try:
                outcome = process_company(
                    client, issuer, dest, sleep=sleep, dry_run=dry_run,
                    pause_state=pause_state, log=write, disk_usage=disk_usage,
                    rclone=rclone, environ=environ,
                )
            except Exception as exc:
                down = abort_if_disconnected("irbank_briefing", dest, exc)
                if down is not None:
                    stats.exit_code = down
                    stats.stopped = "mount"
                    break
                outcome = CompanyOutcome(counts=CompanyCounts(failed=1), status="list_failed")
                write(f"fail list {issuer.code} {type(exc).__name__}: {exc}")
            if outcome.status in ("rate_limited", "disk_low"):
                stats.stopped = outcome.status
                stats.listed += outcome.counts.listed
                stats.saved += outcome.counts.saved
                stats.skipped += outcome.counts.skipped
                stats.reindexed += outcome.counts.reindexed
                stats.missing += outcome.counts.missing
                stats.failed += outcome.counts.failed
                write(f"{outcome.status} {issuer.code} {outcome.detail}".rstrip())
                break
            stats.add(outcome.counts)
    finally:
        if own:
            client.close()
    stats.remaining = len(issuers(db, codes)[0])
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--code", action="append", default=[], help="銘柄コード（4 桁か 5 桁）。複数可")
    ap.add_argument("--all", action="store_true", help="対象の全銘柄（普通株と REIT。読み終えた社は飛ばす）")
    ap.add_argument(
        "--rescan", action="store_true",
        help="briefing_irbank_scans を無視して一覧を読み直す。索引済みの PDF は取り直さない",
    )
    ap.add_argument("--limit", type=int, help="この実行で見る最大社数")
    ap.add_argument("--sleep", type=float, default=1.1, help="請求の間隔（秒）。API は 1 分 60 回まで。既定 1.1")
    ap.add_argument("--dest", default=DEFAULT_DEST, help="PDF の保存先。既定は data/briefing")
    ap.add_argument("--dry-run", action="store_true", help="一覧だけ見る。PDF も索引も進捗も書かない")
    args = ap.parse_args(argv)
    if bool(args.code) == args.all:
        ap.error("--code か --all のどちらか一方を指定してください")
    if args.limit is not None and args.limit < 1:
        print("limit must be a positive integer", file=sys.stderr)
        return 2
    if args.sleep < 0:
        print("sleep must be >= 0", file=sys.stderr)
        return 2
    try:
        codes = None if args.all else sorted({code5(c) for c in args.code})
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not config.IRBANK_API_KEY:
        print("IRBANK_API_KEY が無いので IRBANK の API は使えない。何もしない", flush=True)
        return 2
    dest = Path(args.dest)
    if not args.dry_run:
        rc = fail_if_mount_down("irbank_briefing", dest, require_existing=False)
        if rc is not None:
            return rc
        dest.mkdir(parents=True, exist_ok=True)
    init_db()
    db = SessionLocal()
    try:
        stats = run(
            db, dest, codes=codes, limit=args.limit, sleep=args.sleep, dry_run=args.dry_run,
            rescan=args.rescan,
        )
    finally:
        db.close()
    print(stats.line(dry_run=args.dry_run), flush=True)
    return stats.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
