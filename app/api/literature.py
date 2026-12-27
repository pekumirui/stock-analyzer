from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Body, Depends, Path, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy.engine import Engine

from ..literature import additions, jstage, labels, related, store
from ..literature.browse import Listing, Sort, View, browse, view_counts
from ..literature.db import IdKind, SectionRow, State, open_engine, read_engine, work_dir
from ..literature.pdf_file import MAX_BYTES
from ..literature.store import Work

from .monthly._common import ApiError, _require_object, forbid_proxied_write
from .shape import Shape, one_of

router = APIRouter()
MAX_ID = 2**53
MAX_LIMIT = 200
MAX_RELATED = 50
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "svg": "image/svg+xml"}
FIGURE_HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, max-age=3600",
}
WorkId = Path(ge=1, le=MAX_ID)
Mark = Literal[tuple(labels.MARKS)]


class NamedMark(Shape):
    key: Mark
    name: str


class NamedTag(Shape):
    key: str
    value: str
    name: str


class LiteratureOption(Shape):
    value: str
    name: str
    count: int


class LiteratureFacet(Shape):
    key: str
    name: str
    options: list[LiteratureOption]


class LiteratureMatch(Shape):
    seq: int
    section: str
    snippet: str
    sections: int


class LiteratureHead(Shape):
    work_id: int
    title: str
    authors: list[str]
    published: str
    venue: str
    venue_name: str
    tags: list[NamedTag]
    marks: list[NamedMark]


class LiteratureItem(LiteratureHead):
    match: LiteratureMatch | None


class LiteratureViews(Shape):
    listed: int
    borderline: int


class LiteratureList(Shape):
    total: int
    views: LiteratureViews
    abstract_only: bool
    facets: list[LiteratureFacet]
    items: list[LiteratureItem]


class LiteratureId(Shape):
    kind: Literal[tuple(k.value for k in IdKind)]
    value: str


class LiteratureHeading(Shape):
    seq: int
    title: str
    kind: one_of(SectionRow.kind)
    chars: int


class LiteratureRelatedGroup(Shape):
    total: int
    items: list[LiteratureHead]


class LiteratureRelated(Shape):
    similar: LiteratureRelatedGroup
    cites: LiteratureRelatedGroup
    cited_by: LiteratureRelatedGroup


class LiteratureAttach(Shape):
    again: bool
    max_mb: int


class LiteratureCredit(Shape):
    name: str
    url: str


class LiteratureWork(LiteratureHead):
    abstract: str
    landing_url: str | None
    source_pdf_url: str | None
    pdf_url: str | None
    attach: LiteratureAttach | None
    credit: LiteratureCredit | None
    ids: list[LiteratureId]
    has_text: bool
    text_note: str
    toc: list[LiteratureHeading]
    related: LiteratureRelated


class LiteratureSection(Shape):
    seq: int
    title: str
    kind: one_of(SectionRow.kind)
    text: str


class LiteratureRequested(Shape):
    outcome: Literal[tuple(o.value for o in additions.Outcome)]
    number: LiteratureId
    work_id: int | None
    note: str


REQUESTED = {
    additions.Outcome.QUEUED: "受け付けた。書誌と本文は次の回（11 時台を除く 1 時間ごと）で取り、そのあと literature_search に出る。",
    additions.Outcome.LISTED: "集めてあったが載せていなかった論文なので、載せた。本文は次の回で取る。",
    additions.Outcome.ALREADY: "もう載っている。",
}


def _engine() -> Engine:
    try:
        return read_engine()
    except FileNotFoundError as e:
        raise ApiError(404, "NOT_FOUND", "論文の DB がまだありません。") from e


def _missing() -> ApiError:
    return ApiError(404, "NOT_FOUND", "論文がありません。")


def _tags(work: Work) -> list[dict]:
    return [{"key": k, "value": work.tags[k], "name": labels.tag_name(k, work.tags[k])} for k in labels.TAGS if k in work.tags]


def _marks(work: Work) -> list[dict]:
    return [{"key": key, "name": labels.MARKS[key]} for key in labels.marks(work)]


def _head(work: Work) -> dict:
    return {"work_id": work.work_id, "title": work.title, "authors": list(work.authors), "published": work.published,
            "venue": work.venue, "venue_name": work.venue_name, "tags": _tags(work), "marks": _marks(work)}


def _attach(state: State) -> dict | None:
    if state is not State.HAS_PDF and state not in labels.ASKS_FOR_PDF:
        return None
    return {"again": state is State.HAS_PDF, "max_mb": MAX_BYTES // 1024 // 1024}


def _listed(listing: Listing, searched: bool) -> list[dict]:
    return [{**_head(h.work), "match": {"seq": h.seq, "section": h.section, "snippet": h.snippet, "sections": h.matches}
             if searched else None} for h in listing.hits]


@router.get("/literature", response_model=LiteratureList, response_model_exclude_unset=True)
def literature_list(
    q: str = Query("", max_length=200),
    view: Literal[tuple(v.value for v in View)] = View.LISTED.value,
    target: str = "",
    material: str = "",
    method: str = "",
    country: str = "",
    venue: str = "",
    year: str = Query("", pattern=r"^(\d{4})?$"),
    text: Literal["", "yes", "no"] = "",
    sort: Literal[tuple(s.value for s in Sort)] = Sort.PUBLISHED.value,
    limit: int = Query(50, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0, le=MAX_ID),
    engine: Engine = Depends(_engine),
):
    asked = {"target": target, "material": material, "method": method, "country": country, "venue": venue, "year": year, "text": text}
    picked = {k: v for k, v in asked.items() if v}
    listing = browse(engine, q, view=View(view), picked=picked, sort=Sort(sort), limit=limit, offset=offset)
    return {
        "total": listing.total,
        "views": {v.value: n for v, n in view_counts(engine).items()},
        "abstract_only": listing.abstract_only,
        "facets": [{"key": f.key, "name": f.name, "options": [{"value": o.value, "name": o.name, "count": o.count}
                                                              for o in f.options]} for f in listing.facets],
        "items": _listed(listing, bool(q.strip())),
    }


@router.post("/literature/requests", response_model=LiteratureRequested, response_model_exclude_unset=True)
def literature_request(payload: dict | None = Body(None), _: None = Depends(forbid_proxied_write), _db: Engine = Depends(_engine)):
    raw = _require_object(payload).get("id")
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 300:
        raise ApiError(400, "INVALID_PARAM", "id に arXiv の番号か DOI を渡す")
    engine = open_engine()
    try:
        asked = additions.ask(engine, additions.parse(raw))
    except additions.NotANumber as e:
        raise ApiError(400, "INVALID_PARAM", str(e)) from e
    finally:
        engine.dispose()
    failed = f"前に頼まれた回では取れなかった（{asked.last_failure}）。番号を確かめる。" if asked.last_failure else ""
    kind, value = asked.number
    return {"outcome": asked.outcome.value, "number": {"kind": kind.value, "value": value}, "work_id": asked.work_id,
            "note": failed + REQUESTED[asked.outcome]}


@router.get("/literature/{work_id}", response_model=LiteratureWork, response_model_exclude_unset=True)
def literature_work(work_id: int = WorkId, engine: Engine = Depends(_engine)):
    detail = store.work(engine, work_id)
    if detail is None:
        raise _missing()
    work = detail.work
    found = related.related(engine, work_id, MAX_RELATED)
    return {
        **_head(work),
        "abstract": work.abstract,
        "landing_url": work.landing_url,
        "source_pdf_url": work.pdf_url,
        "pdf_url": f"/api/literature/{work_id}/pdf" if detail.has_original_pdf else None,
        "attach": _attach(work.state),
        "credit": {"name": jstage.NAME, "url": jstage.HOME} if jstage.gave(engine, detail) else None,
        "ids": [{"kind": kind.value, "value": v} for kind, values in detail.ids.items() for v in values],
        "has_text": work.text_source is not None,
        "text_note": labels.text_note(detail),
        "toc": [{"seq": h.seq, "title": h.title, "kind": h.kind.value, "chars": h.chars} for h in detail.toc if h.seq > 0],
        "related": {name: {"total": group.total, "items": [_head(w) for w in group.works]}
                    for name, group in (("similar", found.similar), ("cites", found.cites), ("cited_by", found.cited_by))},
    }


@router.get("/literature/{work_id}/sections/{seq}", response_model=LiteratureSection, response_model_exclude_unset=True)
def literature_section(work_id: int = WorkId, seq: int = Path(ge=0, le=MAX_ID), engine: Engine = Depends(_engine)):
    section = store.section(engine, work_id, seq)
    if section is None:
        raise ApiError(404, "NOT_FOUND", "章がありません。")
    return {"seq": seq, "title": section.title, "kind": section.kind, "text": section.text}


@router.get("/literature/{work_id}/pdf", response_class=Response)
def literature_pdf(work_id: int = WorkId, engine: Engine = Depends(_engine)):
    path = work_dir(engine, work_id) / store.ORIGINAL_PDF
    if not path.is_file():
        raise ApiError(404, "NOT_FOUND", "PDF がありません。")
    return FileResponse(path, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="literature-{work_id}.pdf"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=3600",
    })


@router.get("/literature/{work_id}/figures/{name}", response_class=Response)
def literature_figure(name: str, work_id: int = WorkId, engine: Engine = Depends(_engine)):
    path = store.figure_path(engine, work_id, name)
    if path is None:
        raise ApiError(404, "NOT_FOUND", "図がありません。")
    return FileResponse(path, media_type=IMAGE_TYPES[path.suffix[1:]], headers=FIGURE_HEADERS)
