from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import run_sqlite_write, upsert
from app.edinet.client import is_not_found
from app.edinet.documents import now_jst
from app.models import EdinetArchive
from app.share_paths import share_path

if TYPE_CHECKING:
    from app.edinet_wrapper import EdinetClient
    from app.models import EdinetDocument

ARCHIVE_DIR_ENV = "EDINET_ARCHIVE_DIR"
SAVED = "saved"
GONE = "gone"
RCLONE_CAT_TIMEOUT_S = 300.0

RemoteGet = Callable[[str], bytes]


class ArchiveError(Exception):
    pass


@dataclass(frozen=True)
class Fetched:
    content: bytes
    source: str


def archive_dir(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    raw = (env.get(ARCHIVE_DIR_ENV) or "").strip()
    return Path(raw) if raw else share_path("edinet", environ=env)


def rel_path(doc_type_code: str | None, doc_id: str, file_type: int) -> str:
    return f"{doc_type_code or 'unknown'}/{doc_id}_type{int(file_type)}.zip"


def offsite_root(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    remote = (env.get("BACKUP_OFFSITE_REMOTE") or "onedrive").strip().rstrip(":")
    root = (env.get("BACKUP_OFFSITE_PATH") or "stock-analyzer-backups").strip().strip("/")
    return f"{remote}:{root}/data/edinet"


def rclone_get(rel: str, environ: Mapping[str, str] | None = None) -> bytes:
    env = os.environ if environ is None else environ
    bin_name = (env.get("BACKUP_RCLONE_BIN") or "rclone").strip() or "rclone"
    if shutil.which(bin_name) is None and not Path(bin_name).is_file():
        raise ArchiveError(f"rclone not installed ({bin_name})")
    src = f"{offsite_root(env)}/{rel}"
    try:
        proc = subprocess.run(
            [bin_name, "cat", src], capture_output=True, timeout=RCLONE_CAT_TIMEOUT_S, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError(f"rclone cat timeout {src}") from exc
    if proc.returncode != 0 or not proc.stdout:
        err = " ".join(proc.stderr.decode("utf-8", "replace").split())[:300]
        raise ArchiveError(f"rclone cat exit={proc.returncode} {src} {err}")
    return proc.stdout


def rclone_copy(rels: list[str], dest: Path, *, transfers: int = 8, timeout: float = 3600.0,
                environ: Mapping[str, str] | None = None) -> None:
    env = os.environ if environ is None else environ
    bin_name = (env.get("BACKUP_RCLONE_BIN") or "rclone").strip() or "rclone"
    if shutil.which(bin_name) is None and not Path(bin_name).is_file():
        raise ArchiveError(f"rclone not installed ({bin_name})")
    dest.mkdir(parents=True, exist_ok=True)
    listing = dest / ".files-from"
    listing.write_text("\n".join(rels) + "\n", encoding="utf-8")
    cmd = [bin_name, "copy", offsite_root(env), str(dest), "--files-from", str(listing), "--no-traverse",
           "--transfers", str(int(transfers))]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError(f"rclone copy timeout files={len(rels)}") from exc
    finally:
        listing.unlink(missing_ok=True)
    if proc.returncode != 0:
        err = " ".join(proc.stderr.decode("utf-8", "replace").split())[:300]
        raise ArchiveError(f"rclone copy exit={proc.returncode} files={len(rels)} {err}")


def is_valid_zip(content: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            return zf.testzip() is None
    except (zipfile.BadZipFile, OSError, EOFError, ValueError):
        return False


def archived(db: Session, doc_id: str, file_type: int) -> bool:
    row = db.get(EdinetArchive, (doc_id, int(file_type)))
    return row is not None and row.status == SAVED


def save(db: Session, doc: EdinetDocument, file_type: int, content: bytes,
         *, root: Path | None = None) -> Path:
    rel = rel_path(doc.doc_type_code, doc.doc_id, file_type)
    path = (root or archive_dir()) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(content)
    os.replace(tmp, path)
    _record(db, {
        "doc_id": doc.doc_id, "file_type": int(file_type), "doc_type_code": doc.doc_type_code,
        "rel_path": rel, "status": SAVED, "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(), "saved_at": now_jst(),
    })
    return path


def mark_gone(db: Session, doc: EdinetDocument, file_type: int) -> None:
    _record(db, {
        "doc_id": doc.doc_id, "file_type": int(file_type), "doc_type_code": doc.doc_type_code,
        "rel_path": rel_path(doc.doc_type_code, doc.doc_id, file_type), "status": GONE,
        "bytes": None, "sha256": None, "saved_at": now_jst(),
    })


def _record(db: Session, row: dict) -> None:
    run_sqlite_write(db, lambda: upsert(db, EdinetArchive, [row], commit=False))


def download(db: Session, client: EdinetClient, doc: EdinetDocument, file_type: int, *,
             expired: bool = False, root: Path | None = None,
             remote_get: RemoteGet | None = None) -> Fetched:
    rel = rel_path(doc.doc_type_code, doc.doc_id, file_type)
    path = (root or archive_dir()) / rel
    if path.is_file():
        return Fetched(path.read_bytes(), "local")
    get = remote_get or rclone_get
    if expired and archived(db, doc.doc_id, file_type):
        return Fetched(get(rel), "offsite")
    try:
        got = client.download(doc.doc_id, file_type)
    except Exception as exc:
        if is_not_found(exc) and archived(db, doc.doc_id, file_type):
            return Fetched(get(rel), "offsite")
        raise
    if is_valid_zip(got.content):
        save(db, doc, file_type, got.content, root=root)
    return Fetched(got.content, "edinet")


_KEEP_YEARS = {
    **dict.fromkeys(("120", "130", "140", "150", "160", "170"), 10),
    **dict.fromkeys(("220", "230"), 1),
    **dict.fromkeys(("240", "250", "270", "280", "290", "300"), 5),
    **dict.fromkeys(("350", "360"), 5),
}


@dataclass(frozen=True)
class Target:
    doc: EdinetDocument
    file_type: int
    expires: date


def _expires(doc: EdinetDocument) -> date:
    years = _KEEP_YEARS.get(doc.doc_type_code or "", 10)
    day = doc.file_date
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(month=2, day=28, year=day.year + years)


def backfill_targets(db: Session) -> list[Target]:
    from app.models import (
        EdinetBuyback,
        EdinetDocument,
        EdinetTenderOfferDoc,
        LargeHoldingReport,
        XbrlFiling,
    )

    want: dict[str, int] = {}
    for doc_id in db.scalars(select(XbrlFiling.doc_id).where(XbrlFiling.source == "edinet")):
        want[doc_id] = 1
    for doc_id in db.scalars(select(EdinetBuyback.doc_id)):
        want[doc_id] = 1
    for doc_id in db.scalars(select(EdinetTenderOfferDoc.doc_id)
                             .where(EdinetTenderOfferDoc.parse_status != "meta")):
        want[doc_id] = 1
    for doc_id in db.scalars(select(LargeHoldingReport.doc_id)):
        want[doc_id] = 5
    for doc_id, file_type in db.execute(select(EdinetArchive.doc_id, EdinetArchive.file_type)):
        if want.get(doc_id) == file_type:
            del want[doc_id]
    if not want:
        return []
    T = EdinetDocument
    docs: dict[str, EdinetDocument] = {}
    ids = list(want)
    for i in range(0, len(ids), 500):
        rows = db.scalars(select(T).where(
            T.doc_id.in_(ids[i:i + 500]), T.withdrawal_status != "1", T.doc_info_edit_status != "1",
        ).order_by(T.file_date, T.seq_number))
        for doc in rows:
            docs.setdefault(doc.doc_id, doc)
    out = [Target(doc, want[doc_id], _expires(doc)) for doc_id, doc in docs.items()]
    out.sort(key=lambda t: (t.expires, t.doc.doc_id))
    return out


def backfill(db: Session, client: EdinetClient, targets: list[Target]) -> dict[str, int]:
    from app.edinet.client import reraise

    out = {"saved": 0, "gone": 0, "errors": 0}
    for t in targets:
        try:
            got = client.download(t.doc.doc_id, t.file_type)
        except Exception as exc:
            reraise(exc)
            if is_not_found(exc):
                mark_gone(db, t.doc, t.file_type)
                out["gone"] += 1
                continue
            print(f"edinet archive download-error doc_id={t.doc.doc_id} err={exc}", flush=True)
            out["errors"] += 1
            continue
        if not is_valid_zip(got.content):
            print(f"edinet archive bad-zip doc_id={t.doc.doc_id} bytes={len(got.content)}", flush=True)
            out["errors"] += 1
            continue
        save(db, t.doc, t.file_type, got.content)
        out["saved"] += 1
    return out
