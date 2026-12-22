from __future__ import annotations

import base64
import errno
import hashlib
import os
import random
import re
import socket
import ssl
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TypeVar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
REPO_ROOT = Path(__file__).resolve().parent.parent
HTTP_TIMEOUT = 30.0
USER_AGENT = "stock-analyzer-ir-monthly/1.0"
HTTP_RETRY_ATTEMPTS = 6
HTTP_RETRY_BASE_SEC = 5.0
HTTP_RETRY_CAP_SEC = 60.0
HTTP_RETRYABLE = frozenset({408, 429})
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
_AIA_OID = bytes((0x2B, 0x06, 0x01, 0x05, 0x05, 0x07, 0x01, 0x01))
_CA_ISSUERS_OID = bytes((0x2B, 0x06, 0x01, 0x05, 0x05, 0x07, 0x30, 0x02))
_AIA_MAX_CERT = 64 * 1024
_AIA_CTX: dict[str, ssl.SSLContext | None] = {}
_BAD_FILENAME_RE = re.compile(r'[\x00-\x1f\\/:*?"<>|]')
FILENAME_MAX_BYTES = 255
_PART_EXTRA = len(".part")
PDF_SIDECAR_EXTRA = len(".pdf-ingest.json") + _PART_EXTRA - len(".pdf")
PDF_COLLISION_EXTRA = len("_") + 6
PDF_FILENAME_RESERVE = PDF_SIDECAR_EXTRA + PDF_COLLISION_EXTRA
HTML_FILENAME_RESERVE = len(".ingest.json") + _PART_EXTRA - len(".html")
_NON_SQLITE_SKIP = "warn stocks db not sqlite; infra skip uses company_name only"
MOUNT_RETRY_WAIT_SEC = 5.0
MOUNT_RETRIES = 2
_DISCONNECT_ERRNOS = frozenset(
    n
    for n in (
        errno.ECONNABORTED,
        errno.ENOTCONN,
        getattr(errno, "ESTALE", None),
    )
    if isinstance(n, int)
)
T = TypeVar("T")


class MountDisconnected(Exception):
    def __init__(self, detail: str = "") -> None:
        self.detail = (detail or "").strip()
        super().__init__(f"マウント切断: {self.detail}" if self.detail else "マウント切断")


def is_mount_disconnect_error(exc: BaseException) -> bool:
    if isinstance(exc, MountDisconnected):
        return True
    err = getattr(exc, "errno", None)
    return isinstance(err, int) and err in _DISCONNECT_ERRNOS


def check_mount(
    path: Path | str,
    *,
    require_existing: bool = True,
    retries: int = MOUNT_RETRIES,
    wait_sec: float = MOUNT_RETRY_WAIT_SEC,
    sleep: Callable[[float], None] = time.sleep,
    listdir: Callable[[str], list[str]] | None = None,
) -> None:
    list_fn = os.listdir if listdir is None else listdir
    attempts = max(0, retries) + 1
    for i in range(attempts):
        try:
            list_fn(os.fspath(path))
            return
        except OSError as e:
            missing = e.errno in (errno.ENOENT, errno.ENOTDIR)
            if missing and not require_existing and not is_mount_disconnect_error(e):
                return
            if not is_mount_disconnect_error(e):
                raise
            if i < attempts - 1:
                sleep(wait_sec)
                continue
            raise MountDisconnected(str(e)) from e


def with_mount_retry(
    fn: Callable[[], T],
    dest: Path | str,
    *,
    require_existing: bool = True,
    retries: int = MOUNT_RETRIES,
    wait_sec: float = MOUNT_RETRY_WAIT_SEC,
    sleep: Callable[[float], None] = time.sleep,
    listdir: Callable[[str], list[str]] | None = None,
) -> T:
    try:
        return fn()
    except OSError as e:
        if not (is_mount_disconnect_error(e) or e.errno == errno.ENOENT):
            raise
        try:
            check_mount(dest, require_existing=require_existing, retries=retries, wait_sec=wait_sec,
                        sleep=sleep, listdir=listdir)
        except OSError as probe:
            raise MountDisconnected(str(probe)) from e
        return fn()


def fail_if_mount_down(
    label: str,
    dest: Path | str,
    *,
    require_existing: bool = True,
    retries: int = MOUNT_RETRIES,
    wait_sec: float = MOUNT_RETRY_WAIT_SEC,
    sleep: Callable[[float], None] = time.sleep,
    listdir: Callable[[str], list[str]] | None = None,
) -> int | None:
    try:
        check_mount(dest, require_existing=require_existing, retries=retries, wait_sec=wait_sec,
                    sleep=sleep, listdir=listdir)
    except MountDisconnected as e:
        print(f"{label} {e}", flush=True)
        return 1
    except OSError:
        return None
    return None


def abort_if_disconnected(
    label: str,
    dest: Path | str,
    exc: BaseException,
    *,
    require_existing: bool = False,
    retries: int = MOUNT_RETRIES,
    wait_sec: float = MOUNT_RETRY_WAIT_SEC,
    sleep: Callable[[float], None] = time.sleep,
    listdir: Callable[[str], list[str]] | None = None,
) -> int | None:
    if isinstance(exc, MountDisconnected):
        print(f"{label} {exc}", flush=True)
        return 1
    if not is_mount_disconnect_error(exc):
        return None
    return fail_if_mount_down(label, dest, require_existing=require_existing, retries=retries,
                              wait_sec=wait_sec, sleep=sleep, listdir=listdir)


def jst_today(now: datetime | None = None) -> date:
    if now is None:
        now = datetime.now(JST)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)
    else:
        now = now.astimezone(JST)
    return now.date()


def date_window(days: int, today: date | None = None) -> tuple[date, date]:
    if days < 1:
        raise ValueError("days must be a positive integer")
    end = today or jst_today()
    start = end - timedelta(days=days - 1)
    return start, end


def resolve_database_url(
    environ: Mapping[str, str] | None = None,
    dotenv_path: Path | None = None,
    repo_root: Path | None = None,
) -> str:
    env = os.environ if environ is None else environ
    root = REPO_ROOT if repo_root is None else repo_root
    url = (env.get("DATABASE_URL") or "").strip()
    if url:
        return url
    from app.config import load_dotenv

    merged = dict(env)
    load_dotenv(root / ".env" if dotenv_path is None else dotenv_path, merged)
    url = (merged.get("DATABASE_URL") or "").strip()
    if url:
        return url
    return f"sqlite:///{root / 'stock.db'}"


def sqlite_path_from_url(url: str, repo_root: Path | None = None) -> Path | None:
    raw = (url or "").strip()
    if not raw.startswith("sqlite:///"):
        return None
    rest = raw[len("sqlite:///") :].split("?", 1)[0]
    if not rest or rest == ":memory:":
        return None
    pth = Path(rest)
    if not pth.is_absolute():
        pth = (repo_root or REPO_ROOT) / pth
    return pth


def load_stock_product_map(
    environ: Mapping[str, str] | None = None,
    dotenv_path: Path | None = None,
    repo_root: Path | None = None,
    db_path: Path | None = None,
    non_sqlite_warn: str = _NON_SQLITE_SKIP,
) -> dict[str, tuple[str | None, str | None]]:
    try:
        root = REPO_ROOT if repo_root is None else repo_root
        if db_path is None:
            url = resolve_database_url(
                environ=environ, dotenv_path=dotenv_path, repo_root=root
            )
            db_path = sqlite_path_from_url(url, repo_root=root)
            if db_path is None:
                print(non_sqlite_warn, flush=True)
                return {}
        if not db_path.is_file():
            print(f"warn stocks db missing {db_path}", flush=True)
            return {}
        from sqlalchemy import select

        from app.db import sqlite_readonly_engine
        from app.models import Stock

        engine = sqlite_readonly_engine(db_path)
        try:
            with engine.connect() as conn:
                rows = conn.execute(select(Stock.code, Stock.product_category, Stock.name)).all()
        finally:
            engine.dispose()
        out: dict[str, tuple[str | None, str | None]] = {}
        for code, cat, name in rows:
            if not code:
                continue
            out[str(code)] = (
                None if cat is None else str(cat),
                None if name is None else str(name),
            )
        return out
    except Exception as e:
        print(f"warn stocks db unreadable: {e}", flush=True)
        return {}


def load_fy_end_months(codes: Iterable[str], today: date) -> dict[str, int]:
    try:
        from sqlalchemy import select

        from app.db import sqlite_readonly_engine
        from app.models import Statement
        from app.monthly.ingest import resolve_fy_end_month

        db_path = sqlite_path_from_url(resolve_database_url())
        if db_path is None or not db_path.is_file():
            print(f"warn fiscal year end db missing {db_path}", flush=True)
            return {}
        engine = sqlite_readonly_engine(db_path)
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    select(Statement.code, Statement.disclosed_date, Statement.fiscal_year_end)
                    .where(Statement.code.in_([f"{c}0" for c in codes]), Statement.fiscal_year_end.is_not(None),
                           Statement.disclosed_date <= today)
                ).all()
        finally:
            engine.dispose()
        by_code: dict[str, list[tuple[date | None, date | None]]] = {}
        for code, disclosed, fy_end in rows:
            by_code.setdefault(str(code)[:4], []).append((disclosed, fy_end))
        return {code: resolve_fy_end_month(items, today) for code, items in by_code.items()}
    except Exception as e:
        print(f"warn fiscal year end unreadable: {e}", flush=True)
        return {}


def sanitize_filename_part(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = _BAD_FILENAME_RE.sub("_", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s or "unknown"


def filename_reserve(ext: str) -> int:
    kind = (ext or "").lstrip(".").lower()
    if kind == "pdf":
        return PDF_FILENAME_RESERVE
    if kind == "html":
        return HTML_FILENAME_RESERVE
    return _PART_EXTRA


def _utf8_prefix(text: str, max_bytes: int) -> str:
    if max_bytes <= 0 or not text:
        return ""
    out: list[str] = []
    used = 0
    for ch in text:
        width = len(ch.encode("utf-8"))
        if used + width > max_bytes:
            break
        out.append(ch)
        used += width
    return "".join(out)


def _fits_saved_name(name: str) -> bool:
    return len(name.encode("utf-8")) + _PART_EXTRA <= FILENAME_MAX_BYTES


def bound_filename(name: str, *, reserve: int, identity: str) -> str:
    if _fits_saved_name(name):
        return name
    budget = FILENAME_MAX_BYTES - max(reserve, _PART_EXTRA)
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    marker = "_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
    room = budget - len(ext.encode("utf-8")) - len(marker.encode("utf-8"))
    kept = _utf8_prefix(stem, max(room, 0)).rstrip(" ._")
    body = f"{kept}{marker}" if kept else marker
    fitted = f"{body}{ext}"
    if len(fitted.encode("utf-8")) <= budget:
        return fitted
    ext_bytes = len(ext.encode("utf-8"))
    body = _utf8_prefix(body, max(budget - ext_bytes, 0))
    return f"{body}{ext}" if body else _utf8_prefix(ext, budget)


def bound_filename_keep_tail(
    prefix: str, middle: str, tail: str, ext: str, *, reserve: int,
) -> str:
    if not ext.startswith("."):
        ext = f".{ext}"
    name = f"{prefix}{middle}{tail}{ext}"
    if _fits_saved_name(name):
        return name
    budget = FILENAME_MAX_BYTES - max(reserve, _PART_EXTRA)
    room = budget - len((prefix + tail + ext).encode("utf-8"))
    kept = _utf8_prefix(middle, max(room, 0)).rstrip(" ._") or "x"
    fitted = f"{prefix}{kept}{tail}{ext}"
    if len(fitted.encode("utf-8")) <= budget:
        return fitted
    return bound_filename(name, reserve=reserve, identity=name)


def yyyymmdd_from_pubdate(pubdate: str) -> str:
    s = (pubdate or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return f"{s[0:4]}{s[5:7]}{s[8:10]}"
    digits = re.sub(r"\D", "", s)[:8]
    if len(digits) == 8:
        return digits
    raise ValueError(f"unusable pubdate: {pubdate!r}")


def _der_len(buf: bytes, i: int) -> tuple[int, int]:
    if i >= len(buf):
        raise ValueError("der truncated")
    b = buf[i]
    if b < 0x80:
        return b, i + 1
    n = b & 0x7F
    if n == 0 or n > 4 or i + 1 + n > len(buf):
        raise ValueError("der length")
    return int.from_bytes(buf[i + 1 : i + 1 + n], "big"), i + 1 + n


def _der_children(buf: bytes, start: int, end: int):
    i = start
    while i < end:
        if i + 1 >= len(buf):
            break
        tag = buf[i]
        try:
            length, v = _der_len(buf, i + 1)
        except ValueError:
            break
        e = v + length
        if e > end or e > len(buf):
            break
        yield tag, v, e
        i = e


def aia_ca_issuer_uris(der: bytes) -> list[str]:
    needle = bytes((0x06, len(_AIA_OID))) + _AIA_OID
    idx = der.find(needle)
    if idx < 0:
        return []
    i = idx + len(needle)
    if i >= len(der):
        return []
    try:
        if der[i] == 0x01:
            length, v = _der_len(der, i + 1)
            i = v + length
        if i >= len(der) or der[i] != 0x04:
            return []
        length, v = _der_len(der, i + 1)
        octet = der[v : v + length]
        if not octet or octet[0] != 0x30:
            return []
        seq_len, seq_v = _der_len(octet, 1)
        out: list[str] = []
        for tag, vs, es in _der_children(octet, seq_v, seq_v + seq_len):
            if tag != 0x30:
                continue
            kids = list(_der_children(octet, vs, es))
            if len(kids) < 2:
                continue
            t0, a, b = kids[0]
            t1, c, d = kids[1]
            if t0 != 0x06 or octet[a:b] != _CA_ISSUERS_OID:
                continue
            if (t1 & 0x1F) != 6:
                continue
            try:
                uri = octet[c:d].decode("ascii")
            except UnicodeDecodeError:
                continue
            if uri.startswith(("http://", "https://")):
                out.append(uri)
        return out
    except ValueError:
        return []


_INCOMPLETE_CHAIN_MARKERS = (
    "unable to get local issuer",
    "unable to get issuer certificate",
    "incomplete certificate chain",
)
_INCOMPLETE_VERIFY_CODES = frozenset({2, 20})


def _is_incomplete_chain(exc: BaseException) -> bool:
    cur: BaseException | None = exc
    for _ in range(6):
        if cur is None:
            return False
        code = getattr(cur, "verify_code", None)
        if isinstance(code, int) and code in _INCOMPLETE_VERIFY_CODES:
            return True
        msg = str(cur).lower()
        if any(marker in msg for marker in _INCOMPLETE_CHAIN_MARKERS):
            return True
        nxt = cur.__cause__ or getattr(cur, "reason", None)
        if not isinstance(nxt, BaseException):
            nxt = cur.__context__
        cur = nxt if isinstance(nxt, BaseException) else None
    return False


def _peer_leaf_der(host: str, timeout: float) -> bytes:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, 443), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as ssock:
            der = ssock.getpeercert(binary_form=True)
    if not der:
        raise OSError(f"no peer cert for {host}")
    return der


def _aia_cadata(blob: bytes) -> bytes | str:
    if blob.lstrip().startswith(b"-----BEGIN"):
        return blob.decode("ascii")
    return blob


def _aia_as_pem(cadata: bytes | str) -> bytes:
    if isinstance(cadata, str):
        text = cadata.strip()
        if not text.startswith("-----BEGIN"):
            raise ValueError("cadata str is not pem")
        return text.encode("ascii")
    blob = cadata
    if blob.lstrip().startswith(b"-----BEGIN"):
        return blob
    wrapped = base64.encodebytes(blob).decode("ascii")
    return ("-----BEGIN CERTIFICATE-----\n" + wrapped + "-----END CERTIFICATE-----\n").encode("ascii")


def _default_cafile() -> str | None:
    paths = ssl.get_default_verify_paths()
    if paths.cafile and os.path.isfile(paths.cafile):
        return paths.cafile
    try:
        import certifi

        where = certifi.where()
    except ImportError:
        return None
    if where and os.path.isfile(where):
        return where
    return None


def _aia_chains_to_default_trust(cadata: bytes | str) -> bool:
    cafile = _default_cafile()
    if not cafile:
        return False
    try:
        pem = _aia_as_pem(cadata)
    except (UnicodeDecodeError, ValueError):
        return False
    fd, path = tempfile.mkstemp(prefix="stock-aia-", suffix=".pem")
    try:
        os.write(fd, pem)
        os.close(fd)
        fd = -1
        proc = subprocess.run(
            ["openssl", "verify", "-CAfile", cafile, path],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(path)
        except OSError:
            pass


def ssl_context_with_aia(
    url: str,
    timeout: float = HTTP_TIMEOUT,
    user_agent: str | None = None,
) -> ssl.SSLContext | None:
    from urllib.request import Request, urlopen

    ua = USER_AGENT if user_agent is None else user_agent
    host = urlparse(url).hostname
    if not host:
        return None
    if host in _AIA_CTX:
        return _AIA_CTX[host]
    ctx: ssl.SSLContext | None = None
    try:
        der = _peer_leaf_der(host, timeout)
        extras: list[bytes | str] = []
        for uri in aia_ca_issuer_uris(der)[:3]:
            if urlparse(uri).scheme.lower() not in ("http", "https"):
                continue
            try:
                req = Request(ascii_request_url(uri), headers={"User-Agent": ua, "Accept": "*/*"})
                with urlopen(req, timeout=timeout) as resp:  # nosec B310
                    blob = resp.read(_AIA_MAX_CERT + 1)
                if not blob or len(blob) > _AIA_MAX_CERT:
                    continue
                extras.append(_aia_cadata(blob))
            except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, ssl.SSLError):
                continue
        if extras:
            ctx = ssl.create_default_context()
            loaded = False
            for cadata in extras:
                if not _aia_chains_to_default_trust(cadata):
                    continue
                try:
                    ctx.load_verify_locations(cadata=cadata)
                    loaded = True
                except ssl.SSLError:
                    continue
            if not loaded:
                ctx = None
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, ssl.SSLError):
        ctx = None
    _AIA_CTX[host] = ctx
    return ctx


def is_retryable_http(code: int) -> bool:
    return code >= 500 or code in HTTP_RETRYABLE


def retry_after_seconds(err: BaseException, now: float | None = None) -> float | None:
    headers = getattr(err, "headers", None) or getattr(err, "hdrs", None)
    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After")
    except Exception:
        return None
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return max(0.0, float(int(text)))
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    base = time.time() if now is None else now
    return max(0.0, dt.timestamp() - base)


def backoff_delay(
    attempt: int,
    retry_after: float | None = None,
    *,
    rng: random.Random | None = None,
) -> float:
    if retry_after is not None:
        return min(HTTP_RETRY_CAP_SEC, max(0.0, retry_after))
    n = max(0, attempt)
    base = min(HTTP_RETRY_CAP_SEC, HTTP_RETRY_BASE_SEC * (2 ** n))
    roll = rng.random() if rng is not None else random.random()  # nosec B311
    return base * (0.75 + 0.5 * roll)


_HEX = frozenset("0123456789ABCDEFabcdef")


def _needs_iri_encoding(text: str) -> bool:
    return any(ord(ch) > 127 or ord(ch) <= 32 or ord(ch) == 127 for ch in text)


def _pct_encode_iri(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if (
            text[i] == "%"
            and i + 2 < n
            and text[i + 1] in _HEX
            and text[i + 2] in _HEX
        ):
            out.append(text[i:i + 3])
            i += 3
            continue
        if 32 < ord(text[i]) < 127:
            out.append(text[i])
            i += 1
            continue
        j = i + 1
        while j < n and text[j] != "%" and not 32 < ord(text[j]) < 127:
            j += 1
        out.append(quote(text[i:j], safe=""))
        i = j
    return "".join(out)


def _idna_host(host: str) -> str:
    if not host or not _needs_iri_encoding(host):
        return host
    if host.isascii():
        return _pct_encode_iri(host)
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return _pct_encode_iri(host)


def _ascii_hostport(hostport: str) -> str:
    if hostport.startswith("["):
        end = hostport.find("]")
        if end != -1:
            rest = hostport[end + 1:]
            if rest == "" or (rest.startswith(":") and rest[1:].isdigit()):
                return _pct_encode_iri(hostport[: end + 1]) + rest
    host, sep, port = hostport.rpartition(":")
    if sep and port.isdigit():
        return _idna_host(host) + ":" + port
    return _idna_host(hostport)


def _ascii_netloc(netloc: str) -> str:
    userinfo, sep, hostport = netloc.rpartition("@")
    if not sep:
        return _ascii_hostport(netloc)
    return _pct_encode_iri(userinfo) + "@" + _ascii_hostport(hostport)


def ascii_request_url(url: str) -> str:
    if not _needs_iri_encoding(url):
        return url
    url = url.replace("\t", "%09").replace("\r", "%0D").replace("\n", "%0A")
    if not _needs_iri_encoding(url):
        return url
    parts = urlsplit(url)
    return urlunsplit((
        parts.scheme,
        _ascii_netloc(parts.netloc),
        _pct_encode_iri(parts.path),
        _pct_encode_iri(parts.query),
        _pct_encode_iri(parts.fragment),
    ))


def _landed_url(original: str, wire: str, final: str) -> str:
    if final == wire:
        return original
    return final


def _http_final_url(resp: object, requested: str) -> str:
    geturl = getattr(resp, "geturl", None)
    if not callable(geturl):
        return requested
    try:
        final = geturl()
    except Exception:
        return requested
    if not isinstance(final, str):
        return requested
    final = final.strip()
    if urlparse(final).scheme not in ("http", "https"):
        return requested
    return final


def http_get_result(
    url: str,
    timeout: float = HTTP_TIMEOUT,
    *,
    user_agent: str | None = None,
) -> tuple[bytes, str]:
    from urllib.request import Request, urlopen

    primary = USER_AGENT if user_agent is None else user_agent
    scheme = urlparse(url).scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme: {scheme or 'missing'}")
    wire = ascii_request_url(url)
    last: Exception | None = None
    aia_tried = False
    for ua in (primary, BROWSER_UA):
        req = Request(wire, headers={"User-Agent": ua, "Accept": "*/*"})
        http_tries = 0
        net_tries = 0
        while True:
            try:
                with urlopen(req, timeout=timeout) as resp:  # nosec B310
                    return resp.read(), _landed_url(url, wire, _http_final_url(resp, wire))
            except HTTPError as e:
                last = e
                if e.code == 403 and ua == primary:
                    break
                if not is_retryable_http(e.code):
                    raise
                http_tries += 1
                if http_tries >= HTTP_RETRY_ATTEMPTS:
                    raise
                wait = backoff_delay(http_tries - 1, retry_after_seconds(e))
                print(f"retry {e.code} wait={wait:.1f}s {url}", flush=True)
                time.sleep(wait)
            except (URLError, TimeoutError, OSError) as e:
                last = e
                if not aia_tried and _is_incomplete_chain(e):
                    aia_tried = True
                    ctx = ssl_context_with_aia(url, timeout, user_agent=primary)
                    if ctx is not None:
                        try:
                            with urlopen(req, timeout=timeout, context=ctx) as resp:  # nosec B310
                                return resp.read(), _landed_url(url, wire, _http_final_url(resp, wire))
                        except (HTTPError, URLError, TimeoutError, OSError) as e2:
                            last = e2
                    raise last
                net_tries += 1
                if net_tries >= 2:
                    break
                time.sleep(1.5)
    assert last is not None
    raise last


def http_get(
    url: str,
    timeout: float = HTTP_TIMEOUT,
    *,
    user_agent: str | None = None,
) -> bytes:
    body, _final = http_get_result(url, timeout, user_agent=user_agent)
    return body
