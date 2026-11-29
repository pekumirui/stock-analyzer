"""ZIP → facts/contexts/labels using vendored xbrlp plus context walk."""
from __future__ import annotations

import logging
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import httpx

from app.config import XBRL_TAXONOMY_DOWNLOAD, XBRL_XSD_TIMEOUT
from app.xbrl.context import (
    ParsedContext,
    assign_relative_periods,
    classify_title,
    parse_contexts_from_xml,
    resolve_fiscal_year_end,
)
from app.xbrlp import Fact, FileLoader, Label, Parser
from app.xbrlp.parser import LabelResourceParser, resolve_url

if TYPE_CHECKING:
    from app.xbrl.presentation import PresentationRole

logger = logging.getLogger(__name__)

TAXONOMY_HOSTS = ("disclosure.edinet-fsa.go.jp", "www.xbrl.org", "www.xbrl.tdnet.info")
TAXONOMY_CONNECT_TIMEOUT = 10.0
_FAILED_TAXONOMY_DOWNLOADS: set[str] = set()
_HOSTS_WITHOUT_HTTPS: set[str] = set()


# 標準タクソノミの名前空間 URI はこの配下（KAB-81）。会社独自は
# EDINET が disclosure.edinet-fsa.go.jp/jpcrp030000/asr/…、TDnet が www.xbrl.tdnet.info/jp/tse/… で外れる
STANDARD_NS_URI_ROOTS = (
    "disclosure.edinet-fsa.go.jp/taxonomy/",
    "www.xbrl.tdnet.info/taxonomy/",
)
# URI が無いときだけ使う標準の namespace_key（完全一致。jpcrp030000-asr_E… は外れる）
STANDARD_NS_KEYS = frozenset({
    "jppfs_cor",
    "jpcrp_cor",
    "jpdei_cor",
    "jpigp_cor",
    "jpctl_cor",
    "jplvh_cor",
    "jpsps_cor",
    "tse-ed-t",
    "tse-t-ed",
})


def namespace_is_standard(key: str | None, uri: str | None = None) -> bool:
    if uri:
        tail = uri.lower().split("://", 1)[-1]
        return tail.startswith(STANDARD_NS_URI_ROOTS)
    return (key or "") in STANDARD_NS_KEYS


def namespace_key_of(fact: Fact) -> str:
    if fact.qname.prefix:
        return fact.qname.prefix
    uri = fact.qname.namespace_uri or ""
    if uri:
        tail = uri.rstrip("/").rsplit("/", 1)[-1]
        if tail:
            return tail
    return "custom"


@dataclass
class ParsedFact:
    namespace_uri: str
    namespace_key: str
    local_name: str
    context_ref: str
    unit: str | None
    scale: int | None
    value_num: Decimal | None
    value_text: str | None
    is_nil: bool
    is_numeric: bool


@dataclass
class ParsedPackage:
    contexts: list[ParsedContext]
    facts: list[ParsedFact]
    labels: dict[tuple[str, str], dict[str, str]]
    ixbrl_files: list[Path]
    fiscal_year_end: date | None = None
    presentation: list[PresentationRole] | None = field(default_factory=list)


def looks_like_ixbrl(path: Path) -> bool:
    if path.suffix.lower() not in {".htm", ".html", ".xhtml", ".ixbrl", ".xml"}:
        return False
    try:
        sample = path.read_text(encoding="utf-8", errors="ignore")[:80_000]
    except OSError:
        return False
    return "ix:nonFraction" in sample or "ix:nonNumeric" in sample or "inlineXBRL" in sample


class TaxonomyMissingError(FileNotFoundError):
    def __init__(self, url: str, cache_path: Path | None = None):
        self.url = url
        self.cache_path = cache_path
        extra = f" (looked in {cache_path})" if cache_path is not None else ""
        super().__init__(f"taxonomy not in bundle: {url}{extra}")

    def __reduce__(self):
        return (type(self), (self.url, self.cache_path))


TAXONOMY_ROOT_TAGS = ("schema", "linkbase")


def _is_taxonomy_file(content: bytes) -> bool:
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return False
    return root.tag.rsplit("}", 1)[-1] in TAXONOMY_ROOT_TAGS


def _write_atomically(dest: Path, content: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def download_taxonomy(url: str, dest: Path, *, timeout: float = XBRL_XSD_TIMEOUT) -> bool:
    host = urlparse(url).hostname or ""
    if host not in TAXONOMY_HOSTS:
        return False
    tries = [url]
    if url.startswith("http://") and host not in _HOSTS_WITHOUT_HTTPS:
        tries.insert(0, url.replace("http://", "https://", 1))
    for candidate in tries:
        try:
            res = httpx.get(
                candidate,
                follow_redirects=True,
                timeout=httpx.Timeout(timeout, connect=TAXONOMY_CONNECT_TIMEOUT),
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if candidate.startswith("https://"):
                _HOSTS_WITHOUT_HTTPS.add(host)
            continue
        except httpx.HTTPError:
            continue
        if res.status_code == 200 and _is_taxonomy_file(res.content):
            _write_atomically(dest, res.content)
            logger.info("taxonomy downloaded: %s -> %s", url, dest)
            return True
    return False


class CachedTimeoutFileLoader(FileLoader):
    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        timeout: float | None = None,
        ignore_failure: bool = False,
    ):
        super().__init__(cache_dir=cache_dir, ignore_failure=ignore_failure)
        self.timeout = timeout if timeout is not None else XBRL_XSD_TIMEOUT

    def _fetch_url(self, url: str) -> Path:
        cache_path = self._get_cache_path(url)
        if cache_path.is_file():
            return cache_path
        if XBRL_TAXONOMY_DOWNLOAD and url not in _FAILED_TAXONOMY_DOWNLOADS:
            if download_taxonomy(url, cache_path, timeout=self.timeout):
                return cache_path
            _FAILED_TAXONOMY_DOWNLOADS.add(url)
        raise TaxonomyMissingError(url, cache_path)


class RecordingFileLoader(CachedTimeoutFileLoader):

    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        timeout: float | None = None,
        ignore_failure: bool = True,
        fetched: set[str] | None = None,
        missing: set[str] | None = None,
    ):
        super().__init__(cache_dir=cache_dir, timeout=timeout, ignore_failure=ignore_failure)
        self.fetched: set[str] = fetched if fetched is not None else set()
        self.missing: set[str] = missing if missing is not None else set()
        self.scanned_label_urls: set[str] = set()

    def _fetch_url(self, url: str) -> Path:
        cache_path = self._get_cache_path(url)
        if cache_path.is_file():
            self.fetched.add(url)
            return cache_path
        self.missing.add(url)
        raise TaxonomyMissingError(url, cache_path)


def _remote_taxonomy_url(url: str) -> str | None:
    text = str(url).split("#", 1)[0].strip()
    if text.startswith(("http://", "https://")):
        return text
    return None


def _scan_label_linkbase_urls(label_url: str, loader: RecordingFileLoader, parser: Parser) -> None:
    """Record remote files load_labels() would fetch from one labelLinkbaseRef."""
    if label_url in loader.scanned_label_urls:
        return
    loader.scanned_label_urls.add(label_url)
    label_path = loader.fetch(label_url)
    if label_path is None:
        return
    loc_parser = LabelResourceParser(file_loader=loader, base_url=label_url)
    loc_tag = None
    href_attr = None
    type_attr = None
    role_attr = None
    try:
        for event, elem in ET.iterparse(str(label_path), events=["start-ns", "end"]):
            loc_parser.on_xml_event(event, elem)
            if event == "start-ns":
                prefix, uri = elem
                if prefix == "link":
                    loc_tag = f"{{{uri}}}loc"
                elif prefix == "xlink":
                    href_attr = f"{{{uri}}}href"
                    type_attr = f"{{{uri}}}type"
                    role_attr = f"{{{uri}}}role"
                continue
            if event != "end" or loc_tag is None or elem.tag != loc_tag:
                continue
            if (elem.get(type_attr) if type_attr else None) != "locator":
                continue
            if role_attr and elem.get(role_attr):
                continue
            loc_href = elem.get(href_attr) if href_attr else None
            if not loc_href:
                continue
            schema_url = _remote_taxonomy_url(resolve_url(label_url, loc_href.split("#", 1)[0]))
            if schema_url is None:
                continue
            parser._get_or_parse_xsd_schema(schema_url)
    except ET.ParseError:
        return


def collect_parser_taxonomy_urls(
    unpacked: Path,
    *,
    cache_dir: Path | None,
    shared_xsd_cache: dict | None = None,
    file_loader: RecordingFileLoader | None = None,
) -> tuple[set[str], set[str]]:
    """Remote URLs parse_package() would fetch from this unpacked filing.

    Closure is schemaRef → xsd:import (recursive) plus load_labels() label
    linkbases. Presentation / definition / generic-label linkbases are omitted.
    """
    if file_loader is None:
        cache = cache_dir if cache_dir is not None else unpacked / ".taxonomy-bundle-empty"
        file_loader = RecordingFileLoader(cache_dir=cache, ignore_failure=True)
    parser = Parser(
        file_loader=file_loader,
        shared_xsd_cache=shared_xsd_cache if shared_xsd_cache is not None else {},
    )
    discovered = find_ixbrl_files(unpacked)
    manifest = find_manifest(unpacked)
    manifest_files: list[Path] = []
    if manifest is not None:
        try:
            parser.prepare_ixbrl(manifest)
            manifest_files = list(parser.ixbrl_files)
        except (FileNotFoundError, ValueError):
            manifest_files = []
    parser.ixbrl_files = union_ixbrl_files(discovered, manifest_files)
    if not parser.ixbrl_files:
        needed = set(file_loader.fetched) | set(file_loader.missing)
        return needed, set(file_loader.missing) if cache_dir is not None else set()

    try:
        parser.find_xsd_files()
    except ValueError:
        needed = set(file_loader.fetched) | set(file_loader.missing)
        return needed, set(file_loader.missing) if cache_dir is not None else set()

    parser._ensure_linkbase_refs()
    needed: set[str] = set()
    for url in parser._collect_all_schemas_with_imports([str(path) for path in parser.root_xsd_files]):
        remote = _remote_taxonomy_url(url)
        if remote:
            needed.add(remote)
    needed |= file_loader.fetched | file_loader.missing

    for href, _ in parser.linkbase_refs.get("labelLinkbaseRef", []):
        label_url = _remote_taxonomy_url(str(href)) or str(href).split("#", 1)[0]
        remote = _remote_taxonomy_url(label_url)
        if remote:
            needed.add(remote)
        _scan_label_linkbase_urls(label_url, file_loader, parser)

    needed |= file_loader.fetched | file_loader.missing
    for url in parser.xsd_schemas_by_url:
        remote = _remote_taxonomy_url(url)
        if remote:
            needed.add(remote)
    if cache_dir is None:
        return needed, set()
    missing = {url for url in needed if not file_loader._get_cache_path(url).is_file()}
    return needed, missing


# Process-level caches reused across parse_package() calls (one Parser per filing).
_SHARED_XSD_CACHE: dict = {}
LabelSlots = dict[tuple[str, str], dict[str, str]]
_SHARED_LABEL_CACHE: dict[str, tuple[LabelSlots, LabelSlots]] = {}
STANDARD_LABEL_ROLE = "http://www.xbrl.org/2003/role/label"


def reset_taxonomy_caches() -> None:
    _SHARED_XSD_CACHE.clear()
    _SHARED_LABEL_CACHE.clear()
    _FAILED_TAXONOMY_DOWNLOADS.clear()
    _HOSTS_WITHOUT_HTTPS.clear()


def _label_slots(labels: Iterable[Label]) -> tuple[LabelSlots, LabelSlots]:
    """(prefix, local) → first ja / first en label, in linkbase order: standard-role labels, then the rest."""
    standard: LabelSlots = {}
    other: LabelSlots = {}
    for lab in labels:
        slots = standard if lab.label_role == STANDARD_LABEL_ROLE else other
        slot = slots.setdefault((lab.qname.prefix or "", lab.qname.local_name), {})
        if lab.lang.startswith("ja"):
            slot.setdefault("label_ja", lab.text)
        elif lab.lang.startswith("en"):
            slot.setdefault("label_en", lab.text)
    return standard, other


def _collect_labels(parser: Parser, wanted: set[tuple[str, str]]) -> LabelSlots:
    """Labels for ``wanted`` keys only. Remote label linkbases are reduced once per process.

    Same result as walking every label of every linkbase with first-wins per slot, standard-role labels first.
    A non-missing-taxonomy error keeps the labels found before it.
    """
    standard: LabelSlots = {}
    other: LabelSlots = {}
    saved = None
    try:
        parser._ensure_linkbase_refs()
        saved = parser.linkbase_refs
        for ref in list(saved.get("labelLinkbaseRef", [])):
            href = ref[0]
            remote = str(href).startswith(("http://", "https://"))
            found = _SHARED_LABEL_CACHE.get(href) if remote else None
            if found is None:
                parser.linkbase_refs = {"labelLinkbaseRef": [ref]}
                found = _label_slots(parser.load_labels())
                if remote:
                    _SHARED_LABEL_CACHE[href] = found
            for into, slots in zip((standard, other), found):
                for key in wanted:
                    src = slots.get(key)
                    if src is None:
                        continue
                    slot = into.setdefault(key, {})
                    for name, text in src.items():
                        slot.setdefault(name, text)
    except (TaxonomyMissingError, FileNotFoundError):
        raise
    except Exception:
        pass
    finally:
        if saved is not None:
            parser.linkbase_refs = saved
    labels: LabelSlots = {}
    for key in standard.keys() | other.keys():
        labels[key] = {**other.get(key, {}), **standard.get(key, {})}
    return labels


def find_manifest(root: Path) -> Path | None:
    hits = list(root.rglob("*manifest*.xml")) + list(root.rglob("*Manifest*.xml"))
    return hits[0] if hits else None


def union_ixbrl_files(*groups: list[Path]) -> list[Path]:
    """Preserve first-seen order (Summary first from find_ixbrl_files)."""
    seen: set[Path] = set()
    out: list[Path] = []
    for group in groups:
        for path in group:
            key = path.resolve()
            if key in seen:
                continue
            seen.add(key)
            out.append(path)
    return out


def find_ixbrl_files(root: Path) -> list[Path]:
    skipped_parts = {"auditdoc", "audit"}
    found: list[Path] = []
    summary_first: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        parts = {p.lower() for p in path.parts}
        if parts & skipped_parts:
            continue
        if not looks_like_ixbrl(path):
            continue
        if "summary" in parts:
            summary_first.append(path)
        else:
            found.append(path)
    return summary_first + found


def extract_zip(zip_path: Path, dest: Path, *, doc_id: str | None = None) -> Path:
    from app.xbrl.zip_scope import drop_foreign_files

    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)
    drop_foreign_files(dest, doc_id)
    return dest


def _scale_int(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _fact_to_row(fact: Fact, text_max: int) -> ParsedFact | None:
    key = namespace_key_of(fact)
    uri = fact.qname.namespace_uri or f"urn:unknown/{key}"
    local = fact.qname.local_name
    unit = fact.unit_ref
    if fact.is_nil:
        return ParsedFact(
            namespace_uri=uri,
            namespace_key=key,
            local_name=local,
            context_ref=fact.context_ref,
            unit=unit,
            scale=_scale_int(fact.scale),
            value_num=None,
            value_text=None,
            is_nil=True,
            is_numeric=fact.is_numeric,
        )
    value = fact.value
    if fact.is_numeric:
        if not isinstance(value, Decimal):
            return None
        return ParsedFact(
            namespace_uri=uri,
            namespace_key=key,
            local_name=local,
            context_ref=fact.context_ref,
            unit=unit,
            scale=_scale_int(fact.scale),
            value_num=value,
            value_text=None,
            is_nil=False,
            is_numeric=True,
        )
    text = "" if value is None else str(value)
    if len(text) > text_max:
        return None
    return ParsedFact(
        namespace_uri=uri,
        namespace_key=key,
        local_name=local,
        context_ref=fact.context_ref,
        unit=unit,
        scale=None,
        value_num=None,
        value_text=text or None,
        is_nil=False,
        is_numeric=False,
    )


def parse_package(
    unpacked: Path,
    *,
    cache_dir: Path,
    text_max: int,
    fiscal_year_end: date | None = None,
    title: str | None = None,
    exclude_dates: set[date] | None = None,
) -> ParsedPackage:
    discovered = find_ixbrl_files(unpacked)
    manifest = find_manifest(unpacked)
    parser = Parser(
        file_loader=CachedTimeoutFileLoader(cache_dir=cache_dir, ignore_failure=False),
        shared_xsd_cache=_SHARED_XSD_CACHE,
    )
    manifest_files: list[Path] = []
    if manifest is not None:
        try:
            parser.prepare_ixbrl(manifest)
            manifest_files = list(parser.ixbrl_files)
        except (FileNotFoundError, ValueError):
            manifest_files = []
    # Attachment/manifest.xml は本表だけ列挙する。短信サマリー（tse-ed-t）は必ず足す。
    parser.ixbrl_files = union_ixbrl_files(discovered, manifest_files)
    if not parser.ixbrl_files:
        raise ValueError("no-ixbrl")

    facts: list[ParsedFact] = []
    seen_facts: set[tuple[str, str, str, str]] = set()
    for fact in parser.load_facts():
        row = _fact_to_row(fact, text_max)
        if row is None:
            continue
        key = (row.namespace_uri, row.local_name, row.context_ref, row.unit or "")
        if key in seen_facts:
            continue
        seen_facts.add(key)
        facts.append(row)

    contexts: list[ParsedContext] = []
    seen_ctx: set[str] = set()
    for path in parser.ixbrl_files:
        for ctx in parse_contexts_from_xml(path):
            if ctx.context_ref in seen_ctx:
                continue
            seen_ctx.add(ctx.context_ref)
            contexts.append(ctx)

    wanted_labels = {(f.namespace_key, f.local_name) for f in facts}
    # セグメント等の次元メンバー。会社独自のメンバーは名前をここでしか取れない（KAB-77）
    wanted_labels |= {tuple(m.split(":", 1)) for c in contexts for m in c.dimensions.values() if ":" in m}
    labels = _collect_labels(parser, wanted_labels)
    fy_end = fiscal_year_end
    if fy_end is None:
        fy_end = resolve_fiscal_year_end(
            contexts,
            facts,
            title=title,
            exclude_dates=exclude_dates,
        )
    assign_relative_periods(contexts, fy_end)
    return ParsedPackage(
        contexts=contexts,
        facts=facts,
        labels=labels,
        ixbrl_files=list(parser.ixbrl_files),
        fiscal_year_end=fy_end,
        presentation=_read_presentation(unpacked, cache_dir),
    )


def _read_presentation(unpacked: Path, cache_dir: Path | None = None) -> list[PresentationRole] | None:
    from app.xbrl.presentation import read_presentation

    try:
        return read_presentation(unpacked, cache_dir)
    except Exception:
        return None


def package_meta(title: str) -> dict:
    return classify_title(title)
