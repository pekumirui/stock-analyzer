from __future__ import annotations

import os
import tempfile
from pathlib import Path as FilePath
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.engine import Engine

from .. import cf_access
from ..literature import store
from ..literature.db import State, open_engine, work_dir
from ..literature.pdf_file import MAX_BYTES, BadPdf, first_page, names_the_paper

from .literature import WorkId, _engine, _missing
from .monthly._common import ApiError
from .shape import Shape

router = APIRouter()
UPLOAD_HEADER = "X-Literature-Upload"


class LiteratureUploaded(Shape):
    work_id: int
    state: Literal[State.HAS_PDF.value, State.READY.value]


def owner_on_our_page(request: Request) -> None:
    if not cf_access.verify(request.headers.get(cf_access.HEADER, "")):
        raise ApiError(403, "LOGIN_REQUIRED", "ログインを確かめられません。画面を開き直してください。")
    origin = urlsplit(request.headers.get("origin", ""))
    ours = origin.hostname is not None and origin.hostname == urlsplit(f"//{request.headers.get('host', '')}").hostname
    if not ours or request.headers.get("sec-fetch-site") != "same-origin" or request.headers.get(UPLOAD_HEADER) != "1":
        raise ApiError(403, "CROSS_SITE", "論文の画面からだけ付けられます。")


def _too_large() -> ApiError:
    return ApiError(413, "TOO_LARGE", f"大きすぎます。{MAX_BYTES // 1024 // 1024} MB までです。")


async def _receive(request: Request, path: FilePath) -> None:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise _too_large()
    size = 0
    with path.open("wb") as f:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BYTES:
                raise _too_large()
            f.write(chunk)


def _wanted_title(engine: Engine, work_id: int) -> str:
    detail = store.work(engine, work_id)
    if detail is None:
        raise _missing()
    if detail.work.state not in store.PDF_TAKEN:
        raise ApiError(409, "STATE_MISMATCH", "判定で外した論文と、判定を待っている論文には付けられません。")
    return detail.work.title


def _attach(work_id: int, title: str, path: FilePath, other_title: bool) -> State:
    try:
        page = first_page(path)
    except BadPdf as e:
        raise ApiError(422, e.code, str(e)) from e
    if not other_title and not names_the_paper(title, page):
        raise ApiError(409, "TITLE_MISMATCH", "1 ページ目にこの論文の題名が見つかりません。別の論文かもしれません。"
                       if page.strip() else "1 ページ目の文字を読み取れず、この論文かを確かめられません。")
    engine = open_engine()
    try:
        return store.place_pdf(engine, work_id, path)
    except ValueError as e:
        raise ApiError(409, "STATE_MISMATCH", str(e)) from e
    finally:
        engine.dispose()


@router.put("/literature/{work_id}/upload", response_model=LiteratureUploaded, response_model_exclude_unset=True,
            dependencies=[Depends(owner_on_our_page)])
async def literature_upload(request: Request, work_id: int = WorkId, other_title: bool = Query(False),
                            engine: Engine = Depends(_engine)):
    title = await run_in_threadpool(_wanted_title, engine, work_id)
    handle, name = tempfile.mkstemp(prefix=".upload-", suffix=".part", dir=work_dir(engine, work_id).parent)
    os.close(handle)
    path = FilePath(name)
    try:
        await _receive(request, path)
        state = await run_in_threadpool(_attach, work_id, title, path, other_title)
    finally:
        path.unlink(missing_ok=True)
    return {"work_id": work_id, "state": state.value}
