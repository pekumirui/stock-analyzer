from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parents[1]) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parents[1]))

from jobs._r2common import (
    abort_if_disconnected,
    bound_filename,
    fail_if_mount_down,
    filename_reserve,
    http_get,
    is_mount_disconnect_error,
    jst_today,
    load_stock_product_map,
    sanitize_filename_part,
    yyyymmdd_from_pubdate,
)
from jobs.monthly.publication_claim import write_pdf_meta
from jobs.monthly.tdnet_monthly_r2 import display_code, download_skip_reason
from app.share_paths import share_path

DEFAULT_DEST = str(share_path("monthly"))
DEFAULT_CONFIG = SCRIPT_DIR.parents[1] / "config" / "monthly" / "ir_monthly.json"
SLEEP_SEC = 0.4
_EXT_RE = re.compile(r"\.(pdf|xlsx|xls)(?:$|[?#])", re.I)
_ALLOWED_EXT = frozenset({"pdf", "xlsx", "xls", "html"})
_XLS_MAGIC = b"\xd0\xcf\x11\xe0"
_CODE_RE = re.compile(r"^[0-9][0-9A-Z]{3}[0-9]?$")
_SKIP_HREF_RE = re.compile(r"^(?:javascript:|mailto:|#)", re.I)
_HASH_STEM_RE = re.compile(r"^[0-9a-f]{32,}$", re.I)
_YEAR_IN_NAME_RE = re.compile(r"(?:19|20)\d{2}")
EIR_URL = "https://ssl4.eir-parts.net/V4Public/eir/{code}/ja/announcement/announcement_{n}.js"
_EIR_STAMP_RE = re.compile(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?")


@dataclass(frozen=True)
class Issuer:
    code: str
    name: str
    index_url: str
    link_re: str
    title: str
    latest_year: bool = False
    source: str = "html"
    eir_n: int = 0
    eir_title_re: str = ""


@dataclass(frozen=True)
class FileLink:
    url: str
    text: str
    ext: str
    stem: str


class _AParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        href = None
        for key, val in attrs:
            if key.lower() == "href":
                href = val
                break
        self._href = href
        self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self._href is None:
            return
        self.links.append((self._href, "".join(self._text).strip()))
        self._href = None


def normalize_ext(ext: str) -> str:
    s = (ext or "").lstrip(".").lower()
    if s not in _ALLOWED_EXT:
        raise ValueError(f"unsupported ext: {ext!r}")
    return s


def url_stem(url: str) -> str:
    path = unquote(urlparse(url).path)
    name = Path(path).name
    stem = Path(name).stem
    return sanitize_filename_part(stem)


def parse_file_links(html: str, base_url: str) -> list[FileLink]:
    parser = _AParser()
    parser.feed(html or "")
    parser.close()
    pairs = list(parser.links)
    out: list[FileLink] = []
    seen: set[str] = set()
    for href, text in pairs:
        raw = (href or "").strip()
        if not raw or _SKIP_HREF_RE.match(raw):
            continue
        abs_url = urljoin(base_url, raw)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        m = _EXT_RE.search(parsed.path)
        if not m:
            m = _EXT_RE.search(abs_url)
        if not m:
            continue
        key = abs_url.split("#", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        ext = m.group(1).lower()
        stem = url_stem(key)
        if not stem:
            continue
        out.append(FileLink(url=key, text=re.sub(r"\s+", " ", text or ""), ext=ext, stem=stem))
    return out


def parse_eir_date(raw: str) -> str | None:
    s = (raw or "").strip()
    m = re.match(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def parse_eir_jsonp(body: str) -> dict:
    s = (body or "").lstrip("\ufeff").strip()
    lparen = s.find("(")
    rparen = s.rfind(")")
    if lparen >= 0 and rparen > lparen:
        payload = s[lparen + 1 : rparen]
    else:
        payload = s
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("eir jsonp is not an object")
    return data


def parse_eir_stamp(raw: str) -> str | None:
    m = _EIR_STAMP_RE.match((raw or "").strip())
    if not m:
        return None
    y, mo, d, hh, mm, ss = (int(g or 0) for g in m.groups())
    try:
        return datetime(y, mo, d, hh, mm, ss).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def eir_url(code: str, n: int) -> str:
    return EIR_URL.format(code=display_code(code), n=int(n))


def pick_eir_file(payload: dict, title_re: str) -> tuple[FileLink, str]:
    items = payload.get("item")
    if not isinstance(items, list):
        raise ValueError("eir jsonp missing item")
    rx = re.compile(title_re)
    found: list[tuple[str, FileLink]] = []
    for it in items:
        if not isinstance(it, dict) or not rx.search(str(it.get("title") or "")):
            continue
        link = str(it.get("link") or "").strip()
        m = _EXT_RE.search(urlparse(link).path)
        stamp = parse_eir_stamp(str(it.get("date") or ""))
        if not m or stamp is None:
            continue
        title = re.sub(r"\s+", " ", str(it.get("title") or "")).strip()
        found.append((stamp, FileLink(url=link, text=title, ext=m.group(1).lower(), stem=url_stem(link))))
    if not found:
        raise ValueError(f"no eir file matching {title_re!r}")
    stamp, link = max(found, key=lambda x: x[0])
    return link, stamp


def link_year(link: FileLink) -> int | None:
    found = [int(y) for y in _YEAR_IN_NAME_RE.findall(link.stem)]
    if not found:
        found = [int(y) for y in _YEAR_IN_NAME_RE.findall(link.url)]
    return max(found) if found else None


def pick_latest_year(links: list[FileLink]) -> list[FileLink]:
    years = [link_year(ln) for ln in links]
    best = max((y for y in years if y is not None), default=None)
    if best is None:
        return links
    return [ln for ln, y in zip(links, years) if y == best]


def filter_links(
    links: list[FileLink], link_re: str, *, latest_year: bool = False,
) -> list[FileLink]:
    try:
        rx = re.compile(link_re)
    except re.error as e:
        raise ValueError(f"invalid link_re: {link_re!r} ({e})") from e
    matched = [ln for ln in links if rx.search(ln.url)]
    xlsx = [ln for ln in matched if ln.ext == "xlsx"]
    if xlsx:
        out = xlsx
    else:
        xls = [ln for ln in matched if ln.ext == "xls"]
        out = xls if xls else [ln for ln in matched if ln.ext == "pdf"]
    if latest_year:
        out = pick_latest_year(out)
    return out


def dest_title(link: FileLink, issuer_title: str, text_counts: Mapping[str, int]) -> str:
    if _HASH_STEM_RE.fullmatch(link.stem):
        text = re.sub(r"\s+", " ", link.text or "").strip()
        if text and text_counts.get(text, 0) == 1:
            return text
    return link.stem or issuer_title


def dest_filename(
    pubdate: str,
    company_code: str,
    company_name: str,
    title: str,
    ext: str = "pdf",
) -> str:
    ext_name = normalize_ext(ext)
    ymd = yyyymmdd_from_pubdate(pubdate)
    code = display_code(company_code)
    name = sanitize_filename_part(company_name)
    t = sanitize_filename_part(title)
    full = f"{ymd}_{code}_{name}_{t}"
    stem = full
    if len(stem) > 180:
        stem = stem[:180].rstrip(" ._")
    return bound_filename(
        f"{stem}.{ext_name}", reserve=filename_reserve(ext_name), identity=full,
    )


def dest_path(
    dest: Path,
    pubdate: str,
    company_code: str,
    company_name: str,
    title: str,
    ext: str,
) -> Path:
    code = display_code(company_code)
    return dest / code / dest_filename(pubdate, company_code, company_name, title, ext)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def existing_hashes(code_dir: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    if not code_dir.is_dir():
        return out
    for p in code_dir.iterdir():
        if not p.is_file() or p.suffix.lower() not in (".pdf", ".xlsx", ".xls"):
            continue
        try:
            if p.stat().st_size <= 0:
                continue
            out[sha256_bytes(p.read_bytes())] = p
        except OSError as e:
            if is_mount_disconnect_error(e):
                raise
            continue
    return out


def looks_like_file(data: bytes, ext: str) -> bool:
    if not data:
        return False
    if ext == "pdf":
        return data.startswith(b"%PDF")
    if ext == "xlsx":
        return data.startswith(b"PK")
    if ext == "xls":
        return data.startswith(_XLS_MAGIC)
    if ext == "html":
        head = data.lstrip()[:200].lower()
        return head.startswith(b"<") or head.startswith(b"<!doctype")
    return False


def _parse_issuer(raw: object) -> Issuer:
    if not isinstance(raw, dict):
        raise ValueError("issuer must be an object")
    raw_code = str(raw.get("code") or "").strip().upper()
    if not _CODE_RE.fullmatch(raw_code):
        raise ValueError(f"invalid issuer code: {raw.get('code')!r}")
    code = display_code(raw_code)
    name = str(raw.get("name") or "").strip()
    index_url = str(raw.get("index_url") or "").strip()
    link_re = str(raw.get("link_re") or "").strip()
    title = str(raw.get("title") or "").strip() or "月次"
    source = str(raw.get("source") or "html").strip().lower()
    if source not in ("html", "eir"):
        raise ValueError(f"issuer {code} invalid source: {source!r}")
    eir_n = raw.get("eir_n", 0)
    if isinstance(eir_n, bool) or not isinstance(eir_n, int) or eir_n < 0:
        raise ValueError(f"issuer {code} invalid eir_n")
    eir_title_re = str(raw.get("eir_title_re") or "").strip()
    if source == "eir":
        if not eir_title_re:
            raise ValueError(f"issuer {code} missing eir_title_re")
        re.compile(eir_title_re)
    parsed = urlparse(index_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"invalid index_url for {code}: {index_url!r}")
    if not name:
        raise ValueError(f"issuer {code} missing name")
    if source == "html" and not link_re:
        raise ValueError(f"issuer {code} missing link_re")
    try:
        re.compile(link_re)
    except re.error as e:
        raise ValueError(f"issuer {code} invalid link_re: {e}") from e
    latest_year = bool(raw.get("latest_year"))
    return Issuer(
        code=code, name=name, index_url=index_url, link_re=link_re, title=title,
        latest_year=latest_year, source=source, eir_n=eir_n, eir_title_re=eir_title_re,
    )


def load_registry(path: Path) -> list[Issuer]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("issuers")
    else:
        items = raw
    if not isinstance(items, list) or not items:
        raise ValueError(f"{path} has no issuers")
    out: list[Issuer] = []
    seen: set[str] = set()
    for item in items:
        iss = _parse_issuer(item)
        if iss.code in seen:
            raise ValueError(f"duplicate issuer code: {iss.code}")
        seen.add(iss.code)
        out.append(iss)
    return out


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def fetch_issuer(
    iss: Issuer,
    dest: Path,
    stock_map: Mapping[str, tuple[str | None, str | None]],
    today: date,
    *,
    dry_run: bool,
) -> tuple[int, int, int, int]:
    reason = download_skip_reason(iss.code, iss.name, stock_map)
    if reason:
        print(f"skip {reason}", flush=True)
        return 0, 0, 1, 0
    if iss.source == "eir":
        return _fetch_eir(iss, dest, dry_run=dry_run)
    body = http_get(iss.index_url).decode("utf-8", errors="replace")
    time.sleep(SLEEP_SEC)
    links = filter_links(
        parse_file_links(body, iss.index_url),
        iss.link_re,
        latest_year=iss.latest_year,
    )
    listed = len(links)
    if dry_run:
        for ln in links:
            print(f"dry-run {iss.code} {ln.ext} {ln.stem} {ln.url}", flush=True)
        return listed, 0, listed, 0
    code_dir = dest / display_code(iss.code)
    hashes = existing_hashes(code_dir)
    saved = skipped = failed = 0
    pubdate = today.isoformat()
    text_counts: dict[str, int] = {}
    for ln in links:
        t = re.sub(r"\s+", " ", ln.text or "").strip()
        if t:
            text_counts[t] = text_counts.get(t, 0) + 1
    for ln in links:
        title = dest_title(ln, iss.title, text_counts)
        path = dest_path(dest, pubdate, iss.code, iss.name, title, ln.ext)
        rel = path.relative_to(dest)
        try:
            data = http_get(ln.url)
            time.sleep(SLEEP_SEC)
            if not looks_like_file(data, ln.ext):
                raise ValueError(f"not a {ln.ext} ({len(data)} bytes)")
            digest = sha256_bytes(data)
            prev = hashes.get(digest)
            if prev is not None:
                skipped += 1
                print(f"skip hash {rel} == {prev.relative_to(dest)}", flush=True)
                continue
            if path.is_file() and path.stat().st_size > 0:
                old = sha256_bytes(path.read_bytes())
                hashes.pop(old, None)
            atomic_write(path, data)
            hashes[digest] = path
            saved += 1
            print(f"saved {rel} ({len(data)} bytes)", flush=True)
        except Exception as e:
            if is_mount_disconnect_error(e):
                raise
            failed += 1
            print(f"fail {rel} url={ln.url}: {e}", flush=True)
    return listed, saved, skipped, failed


def _fetch_eir(iss: Issuer, dest: Path, *, dry_run: bool) -> tuple[int, int, int, int]:
    body = http_get(eir_url(iss.code, iss.eir_n))
    time.sleep(SLEEP_SEC)
    link, stamp = pick_eir_file(parse_eir_jsonp(body.decode("utf-8-sig", errors="replace")), iss.eir_title_re)
    if dry_run:
        print(f"dry-run {iss.code} {link.ext} {stamp} {link.text} {link.url}", flush=True)
        return 1, 0, 1, 0
    path = dest_path(dest, stamp[:10], iss.code, iss.name, link.text, link.ext)
    rel = path.relative_to(dest)
    data = http_get(link.url)
    time.sleep(SLEEP_SEC)
    if not looks_like_file(data, link.ext):
        print(f"fail {rel} url={link.url}: not a {link.ext} ({len(data)} bytes)", flush=True)
        return 1, 0, 0, 1
    prev = existing_hashes(path.parent).get(sha256_bytes(data))
    if prev is not None:
        print(f"skip hash {rel} == {prev.relative_to(dest)}", flush=True)
        return 1, 0, 1, 0
    atomic_write(path, data)
    write_pdf_meta(path, stamp, link.url)
    print(f"saved {rel} ({len(data)} bytes) pubdate={stamp}", flush=True)
    return 1, 1, 0, 0


def run(
    dest: Path,
    config_path: Path,
    *,
    only: list[str] | None = None,
    dry_run: bool = False,
    today: date | None = None,
) -> int:
    issuers = load_registry(config_path)
    if only:
        want = {display_code(c.strip().upper()) for c in only if c.strip()}
        issuers = [i for i in issuers if i.code in want]
        missing = want - {i.code for i in issuers}
        if missing:
            print(f"warn unknown --only {sorted(missing)}", flush=True)
    if not issuers:
        print("ir_monthly_r2 no issuers", flush=True)
        return 2
    rc = fail_if_mount_down("ir_monthly_r2", dest, require_existing=False)
    if rc is not None:
        return rc
    day = today or jst_today()
    dest.mkdir(parents=True, exist_ok=True)
    print(
        f"ir_monthly_r2 start dest={dest} issuers={len(issuers)} "
        f"day={day.isoformat()} dry_run={int(dry_run)}",
        flush=True,
    )
    stock_map = load_stock_product_map()
    if not stock_map:
        print("warn stocks map empty; unknown-stock skip disabled", flush=True)
    listed = saved = skipped = failed = 0
    for iss in issuers:
        print(f"issuer {iss.code} {iss.name}", flush=True)
        try:
            n, s, k, f = fetch_issuer(iss, dest, stock_map, day, dry_run=dry_run)
        except Exception as e:
            down = abort_if_disconnected("ir_monthly_r2", dest, e)
            if down is not None:
                return down
            failed += 1
            print(f"fail issuer {iss.code} {iss.index_url}: {e}", flush=True)
            continue
        listed += n
        saved += s
        skipped += k
        failed += f
    print(
        f"ir_monthly_r2 done listed={listed} saved={saved} skipped={skipped} failed={failed}",
        flush=True,
    )
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch IR monthly PDF/xlsx/xls into data/monthly")
    ap.add_argument("--dest", default=DEFAULT_DEST, help="destination directory")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="issuer registry JSON")
    ap.add_argument(
        "--only",
        action="append",
        default=[],
        help="limit to these codes (repeatable)",
    )
    ap.add_argument("--dry-run", action="store_true", help="list matched URLs, do not download")
    args = ap.parse_args(argv)
    return run(
        Path(args.dest),
        Path(args.config),
        only=args.only or None,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    raise SystemExit(main())
