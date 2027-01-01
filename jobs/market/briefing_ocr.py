from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import select
from sqlalchemy.engine import Engine

from app.market import briefing_index as bi
from app.market.briefing_files import open_briefing
from app.market.briefing_ocr import recognize
from app.market.briefing_store import find_saved
from app.share_paths import share_path
from jobs.market.briefing_index import _sole_writer


def _save(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(json.dumps(data, ensure_ascii=False).encode())
    os.replace(tmp.name, path)


def _pending(engine: Engine, days: int):
    d = bi.IndexedDocumentRow
    q = select(d.document_id, d.sha256).where(d.no_text_pages > 0, d.sha256.is_not(None))
    if days:
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
        q = q.where(d.indexed_at >= cutoff)
    with engine.connect() as conn:
        return conn.execute(q.order_by(d.indexed_at.desc(), d.document_id)).all()


def _source(engine: Engine, key: str, sha: str):
    d = bi.IndexedDocumentRow
    p = bi.IndexedPageRow
    with engine.connect() as conn:
        row = conn.execute(select(d).where(d.document_id == key, d.sha256 == sha)).first()
        if row is None:
            return None, []
        pages = conn.scalars(select(p.page).where(p.document_id == key, p.no_text.is_(True)).order_by(p.page)).all()
    doc = bi.SourceDocument(**{k: getattr(row, k) for k in bi.SourceDocument.__annotations__})
    return doc, pages


@dataclass
class Batch:
    limit: int
    tried: int = 0
    added: int = 0


def process(engine: Engine, key: str, sha: str, batch: Batch) -> None:
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("invalid PDF hash")
    folder = share_path("corpus") / "briefing_ocr"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sha}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "document_id": key, "sha256": sha, "pages": {}, "empty": [],
    }
    if data["document_id"] != key or data["sha256"] != sha:
        raise ValueError("OCR identity mismatch")
    doc, missing = _source(engine, key, sha)
    todo = [n for n in missing if n not in data.get("empty", [])]
    if not doc or not todo:
        return
    saved = find_saved(key)
    if not saved or saved.document_id != key or saved.source != doc.source or saved.rel_path != doc.rel_path:
        raise ValueError("source record changed")
    with open_briefing(doc.rel_path, storage=saved.storage) as pdf:
        content = pdf.read_bytes()
        if hashlib.sha256(content).hexdigest() != sha:
            raise ValueError("PDF changed")
        for number in todo:
            if str(number) in data["pages"]:
                continue
            if batch.tried >= batch.limit:
                break
            batch.tried += 1
            text = recognize(pdf, number)
            if len("".join(text.split())) > bi.NO_TEXT_MAX_CHARS:
                data["pages"][str(number)] = text
            else:
                data.setdefault("empty", []).append(number)
            _save(path, data)
    recovered = sum(str(n) in data["pages"] for n in todo)
    if recovered:
        with _sole_writer(bi.default_path()) as acquired:
            if not acquired:
                return
            current, _ = _source(engine, key, sha)
            if current is not None:
                bi.index_document(engine, current, content)
                batch.added += recovered


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="決算説明資料の文字を抽出できなかったページをOCRで補う")
    ap.add_argument("--pages", type=int, default=60, help="今回認識するページ数の上限")
    ap.add_argument("--days", type=int, default=7, help="索引作成からの日数。0で過去分も対象")
    args = ap.parse_args(argv)
    if args.pages < 1 or args.days < 0:
        ap.error("pages must be positive and days non-negative")
    index = bi.default_path()
    if not index.is_file():
        return 0
    with _sole_writer(index.with_suffix(".ocr")) as acquired:
        if not acquired:
            return 0
        engine = bi.open_engine()
        batch = Batch(args.pages)
        failed = 0
        try:
            for key, sha in _pending(engine, args.days):
                try:
                    process(engine, key, sha, batch)
                except Exception as exc:
                    print(f"fail {key}: {exc}", flush=True)
                    failed += 1
                if batch.tried >= batch.limit:
                    break
        finally:
            engine.dispose()
        print(f"briefing_ocr tried={batch.tried} added={batch.added} failed={failed}")
        return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
