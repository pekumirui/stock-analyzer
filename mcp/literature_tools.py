from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine

import fs_tools
from app.lake.decisions import Choice
from app.literature import jstage, related, store
from app.literature.db import IdKind, State, TextSource, read_engine, work_dir
from app.literature.fetch import image_type
from app.literature.judge import QUESTIONS
from app.literature.store import Work, WorkDetail
from app.literature.venues import venues
from app.market.briefing_index import DEFAULT_RENDER_DPI, MAX_RENDER_DPI, MIN_RENDER_DPI, render_page_png
from earnings_tools import _tsv

TOOL_NAMES = ("literature_search", "literature_read", "literature_page", "literature_add")
REQUESTS_PATH = "/api/literature/requests"
SEARCH_DEFAULT_LIMIT = 20
SEARCH_MAX_LIMIT = 50
READ_DEFAULT_CHARS = 20000
READ_MAX_CHARS = 60000
SHOWN_AUTHORS = 3
SHOWN_RELATED = 20
MAX_IMAGE_BYTES = 3_500_000
IMAGE_TIMEOUT_SEC = 30
IMAGE_SCRIPT = Path(__file__).resolve().with_name("literature_image.py")
MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
FIGURE = re.compile(r"!\[((?:(?!!\[).)*?)\]\(" + store.FIGURES + r"/(f\d{2,3}\.\w+)\)")
ABSTRACT = "要旨"

_TAGS = {q.key: q for q in QUESTIONS if isinstance(q, Choice)}
TAG_VALUES = {key: [value for value, _ in q.criteria] for key, q in _TAGS.items()}
TAG_HELP = {key: "、".join(f"{value}={meaning}" for value, meaning in q.criteria) for key, q in _TAGS.items()}
VENUE_KEYS = list(venues())
VENUE_HELP = "、".join(f"{v.key}={v.name}" for v in venues().values())

_MADE_FROM = {
    TextSource.ARXIV_HTML: "あり（公式の Web 版から作った）",
    TextSource.PDF_AI: "あり（原本 PDF から AI が書き起こした）",
}
_NO_TEXT = {
    State.FOUND: "無い。市場予想と関係があるかの判定を待っている",
    State.REJECTED: "無い。市場予想との関係が薄いと判定したので集めていない",
    State.BORDERLINE: "無い。市場予想との関係が微妙と判定したので集めていない",
    State.WANTED: "無い。これから集める",
    State.HAS_PDF: "無い。原本 PDF はあるので、literature_page の page で 1 ページずつ画像にして読む",
    State.NO_TEXT: "無い。自動では取れなかったので、公式ページで読む",
}
_AWAITS_JSTAGE = "無い。J-STAGE から PDF を取る順番を待っている"


@dataclass(frozen=True)
class Figure:
    section: int
    caption: str


def _engine() -> Engine:
    try:
        return read_engine()
    except FileNotFoundError as exc:
        raise ValueError("論文のデータがまだ無い") from exc


def _json(body: dict[str, Any]) -> str:
    return json.dumps(body, ensure_ascii=False, indent=2)


def _texts(*texts: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text} for text in texts]


def _choice(args: dict[str, Any], name: str, allowed: list[str]) -> str | None:
    value = args.get(name)
    if value is None or value == "":
        return None
    if value not in allowed:
        raise ValueError(f"{name} に無い値: {value}。使える値: {', '.join(allowed)}")
    return value


def _marks(work: Work) -> dict[str, Any]:
    marks: dict[str, Any] = {}
    if work.state is State.BORDERLINE:
        marks["borderline"] = "市場予想との関係が微妙と判定した論文"
    elif not work.abstract and work.text_source is None:
        marks["title_only"] = "要旨が無く、題名だけで関係ありと判定した論文"
    if work.withdrawn:
        marks["withdrawn"] = "著者が取り下げた論文"
    return marks


def tool_literature_search(args: dict[str, Any]) -> str:
    borderline = args.get("include_borderline", False)
    if not isinstance(borderline, bool):
        raise ValueError("include_borderline は true か false で書く")
    wider = {"states": tuple(s for s in State if s not in (State.FOUND, State.REJECTED))} if borderline else {}
    year = args.get("year")
    page = store.search(
        _engine(),
        str(args.get("query") or "").replace('"', " "),
        venue=_choice(args, "venue", VENUE_KEYS),
        year=None if year is None else fs_tools.clamp_int(year, 0, 1900, 2100, "year"),
        tags={key: value for key, allowed in TAG_VALUES.items() if (value := _choice(args, key, allowed))},
        limit=fs_tools.clamp_int(args.get("limit"), SEARCH_DEFAULT_LIMIT, 1, SEARCH_MAX_LIMIT, "limit"),
        **wider,
    )
    hits = []
    for hit in page.hits:
        work = hit.work
        more = len(work.authors) - SHOWN_AUTHORS
        hits.append({
            "id": str(work.work_id), "title": work.title,
            "authors": ", ".join(work.authors[:SHOWN_AUTHORS]) + (f" ほか {more} 名" if more > 0 else ""),
            "published": work.published, "venue": work.venue, "tags": work.tags, "has_text": work.text_source is not None,
            **_marks(work), "section": hit.seq, "section_title": hit.section if hit.seq else ABSTRACT,
            "matched_sections": hit.matches, "snippet": hit.snippet,
        })
    return json.dumps({"total": page.total, "count": len(hits), "hits": hits}, ensure_ascii=False)


def _detail(engine: Engine, args: dict[str, Any]) -> WorkDetail:
    raw = str(args.get("id") or "").strip()
    if not raw:
        raise ValueError("id is required")
    if re.fullmatch(r"\d{1,9}", raw):
        work_id = int(raw)
    else:
        doi = "doi.org/" in raw or raw.lower().startswith(("doi:", "10."))
        work_id = store.work_id_of(engine, IdKind.DOI if doi else IdKind.ARXIV, raw)
    detail = store.work(engine, work_id) if work_id is not None else None
    if detail is None:
        raise ValueError(f"id {raw} の論文は無い。literature_search の id を渡す")
    return detail


def _text_status(detail: WorkDetail) -> str:
    work = detail.work
    if work.text_source is None:
        return _AWAITS_JSTAGE if jstage.will_ask(work) else _NO_TEXT[work.state]
    status = _MADE_FROM[work.text_source]
    if work.state is not State.READY:
        status += "。ただし前の版で、新しい版の本文はこれから作る"
    return f"{status}。図 {detail.awaited_figures} 枚はこれから取る" if detail.awaited_figures else status


def _head(engine: Engine, detail: WorkDetail) -> dict[str, Any]:
    work = detail.work
    marks = _marks(work)
    if work.needs_review:
        marks["needs_review"] = "本文に、原本と合わない数字か抜けがありそう。使う所は原本で確かめる"
    if jstage.gave(engine, detail):
        marks["source"] = f"Powered by {jstage.NAME} {jstage.HOME}"
    return {"id": str(work.work_id), "title": work.title, **marks, "official_page": work.landing_url}


def tool_literature_read(args: dict[str, Any]) -> list[dict[str, Any]]:
    engine = _engine()
    detail = _detail(engine, args)
    if args.get("section") is None:
        if args.get("offset") is not None or args.get("max_chars") is not None:
            raise ValueError("offset と max_chars は section と一緒に渡す")
        return _overview(engine, detail)
    seqs = [h.seq for h in detail.toc]
    number = fs_tools.clamp_int(args["section"], 0, 0, 10**6, "section")
    found = store.section(engine, detail.work.work_id, number)
    if found is None:
        raise ValueError(f"section {number} は無い。ある章: {', '.join(map(str, seqs))}。本文: {_text_status(detail)}")
    chars = len(found.text)
    offset = fs_tools.clamp_int(args.get("offset"), 0, 0, chars, "offset")
    size = fs_tools.clamp_int(args.get("max_chars"), READ_DEFAULT_CHARS, 1, READ_MAX_CHARS, "max_chars")
    body = found.text[offset:offset + size]
    end = offset + len(body)
    head = {**_head(engine, detail), "section": number, "section_title": found.title if number else ABSTRACT, "chars": chars,
            "offset": offset, "next_offset": end if end < chars else None}
    return _texts(_json(head), body)


def _related(engine: Engine, work_id: int) -> dict[str, Any]:
    found = related.related(engine, work_id, SHOWN_RELATED)
    out: dict[str, Any] = {}
    for name, group in (("similar", found.similar), ("cites", found.cites), ("cited_by", found.cited_by)):
        if group.works:
            out[name] = [{"id": str(w.work_id), "title": w.title} for w in group.works]
        if group.total > len(group.works):
            out[f"{name}_total"] = group.total
    return out


def _overview(engine: Engine, detail: WorkDetail) -> list[dict[str, Any]]:
    work = detail.work
    head = _json({
        **_head(engine, detail), "authors": ", ".join(work.authors), "published": work.published, "venue": work.venue_name,
        "ids": {kind.value: ", ".join(values) for kind, values in detail.ids.items()}, "tags": work.tags,
        "text": _text_status(detail), "original_pdf": detail.has_original_pdf, "abstract": work.abstract or "無い",
        "related": _related(engine, work.work_id) or "無い",
    })
    toc = [[h.seq, h.chars, h.title] for h in detail.toc if h.seq]
    return _texts(head, "目次\n" + _tsv([["section", "chars", "title"], *toc]) if toc else "目次は無い（本文が無い）")


def add_body(args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("id")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("literature_add の引数 id に、arXiv の番号か DOI を文字列で渡す")
    return {"id": raw.strip()}


def _figures(engine: Engine, detail: WorkDetail) -> dict[str, Figure]:
    out: dict[str, Figure] = {}
    for heading in detail.toc:
        text = store.section(engine, detail.work.work_id, heading.seq).text
        for hit in FIGURE.finditer(text):
            out.setdefault(hit[2], Figure(heading.seq, hit[1]))
    return out


def _drawn(data: bytes, kind: str, dpi: int) -> bytes | None:
    if kind != "svg":
        image = f"data:{MIME[kind]};base64,{base64.b64encode(data).decode('ascii')}"
        data = f'<svg xmlns="http://www.w3.org/2000/svg"><image href="{image}"/></svg>'.encode()
    try:
        done = subprocess.run([sys.executable, "-I", str(IMAGE_SCRIPT), str(dpi)], input=data, capture_output=True,
                              timeout=IMAGE_TIMEOUT_SEC, check=False)
    except subprocess.TimeoutExpired:
        return None
    return done.stdout if done.returncode == 0 and len(done.stdout) <= MAX_IMAGE_BYTES else None


def _image(data: bytes, kind: str) -> dict[str, Any]:
    return {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": MIME[kind]}


def _figure(engine: Engine, detail: WorkDetail, name: str, dpi: int) -> str | list[dict[str, Any]]:
    name = name.removeprefix(f"{store.FIGURES}/")
    path = store.figure_path(engine, detail.work.work_id, name)
    figures = _figures(engine, detail)
    if path is None:
        later = f"。ほかに {detail.awaited_figures} 枚は、これから取る" if detail.awaited_figures else ""
        raise ValueError(f"図 {name} は無い。ある図: {', '.join(figures) or 'なし'}{later}")
    head = {**_head(engine, detail), "figure": name}
    if at := figures.get(name):
        head |= {"section": at.section, "caption": at.caption or "無い（章の本文の前後にある）"}
    data = path.read_bytes()
    kind = image_type(data)
    if kind == "svg" or kind is not None and len(data) > MAX_IMAGE_BYTES:
        data, kind = _drawn(data, kind, dpi), "png"
    if not data or kind is None:
        return _json({**head, "image": "この図は画像にできなかった。説明文と、公式ページの図で確かめる"})
    return [*_texts(_json(head)), _image(data, kind)]


def _pdf_page(engine: Engine, detail: WorkDetail, page: int, dpi: int) -> list[dict[str, Any]]:
    import pypdfium2 as pdfium

    official = detail.work.landing_url or "無い"
    if not detail.has_original_pdf:
        raise ValueError("この論文は原本 PDF を持っていないので、ページの画像は出せない。"
                         f"図は figure に名前を渡す。式と表は公式ページで確かめる: {official}")
    pdf = (work_dir(engine, detail.work.work_id) / store.ORIGINAL_PDF).read_bytes()
    try:
        document = pdfium.PdfDocument(pdf)
        total = len(document)
        document.close()
        if page > total:
            raise ValueError(f"page {page} は無い。この PDF は {total} ページ")
        png = render_page_png(pdf, page, dpi=dpi)
    except pdfium.PdfiumError as exc:
        raise ValueError(f"原本 PDF を画像にできない。公式ページで確かめる: {official}") from exc
    return [*_texts(_json({**_head(engine, detail), "page": page, "total_pages": total})), _image(png, "png")]


def tool_literature_page(args: dict[str, Any]) -> str | list[dict[str, Any]]:
    name, page = str(args.get("figure") or "").strip(), args.get("page")
    if bool(name) == (page is not None):
        raise ValueError("figure か page のどちらか 1 つを渡す")
    dpi = fs_tools.clamp_int(args.get("dpi"), DEFAULT_RENDER_DPI, MIN_RENDER_DPI, MAX_RENDER_DPI, "dpi")
    engine = _engine()
    detail = _detail(engine, args)
    if name:
        return _figure(engine, detail, name, dpi)
    return _pdf_page(engine, detail, fs_tools.clamp_int(page, 1, 1, 10**6, "page"), dpi)
