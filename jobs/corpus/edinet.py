from __future__ import annotations

import argparse
import sys
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import corpus
from app.corpus import Source, edinet
from app.db import SessionLocal
from app.edinet.archive import ArchiveError
from app.models import EdinetDocument

BROKEN = (ValueError, OSError, zipfile.BadZipFile, ElementTree.ParseError)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="有報（120）・半期報（160）の文章の章を ZIP の XBRL から取り、corpus.db に入れる（KAB-714）")
    ap.add_argument("--since", type=date.fromisoformat, help="この日（YYYY-MM-DD、file_date）以降に出た有報・半期報だけ")
    ap.add_argument("--doc-id", help="EDINET の docID（S100…）。この 1 件だけ")
    ap.add_argument("--limit", type=int, default=0, help="読む書類の数。新しい順。0 で全部")
    ap.add_argument("--chunk", type=int, default=200, help="data/edinet に無い ZIP を OneDrive からまとめて取り出す数")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    args = ap.parse_args(argv)
    if args.limit < 0 or args.chunk < 1:
        ap.error("--limit must be >= 0 and --chunk >= 1")
    return args


def _read(engine: Engine, db: Session, docs: list[EdinetDocument], copy: edinet.Copy | None, out: Counter) -> None:
    with TemporaryDirectory(prefix="corpus-edinet-") as tmp:
        staged = Path(tmp)
        try:
            out["offsite"] += edinet.stage(db, docs, staged, copy=copy)
        except ArchiveError as e:
            print(f"offsite-copy error={e}", flush=True)
        for doc in docs:
            content = edinet.zip_bytes(doc, staged)
            if content is None:
                out["unavailable"] += 1
                print(f"unavailable doc_id={doc.doc_id} code={doc.code} reason=ZIP が data/edinet にも OneDrive にも無い", flush=True)
                continue
            try:
                parsed = edinet.document(doc, content)
            except BROKEN as e:
                out["failed"] += 1
                print(f"failed doc_id={doc.doc_id} code={doc.code} reason={e}", flush=True)
                continue
            out["sections"] += corpus.add(engine, parsed)
            out["docs"] += 1


def main(argv: list[str] | None = None, copy: edinet.Copy | None = None) -> int:
    args = parse_args(argv)
    engine = corpus.open_engine(args.corpus)
    done = corpus.extracted(engine, Source.EDINET, edinet.EXTRACTOR)
    out: Counter = Counter(docs=0, sections=0, offsite=0, unavailable=0, failed=0)
    db = SessionLocal()
    try:
        docs = edinet.pending(db, done, since=args.since, doc_id=args.doc_id, limit=args.limit)
        for doc in [d for d in docs if d.submit_datetime is None]:
            out["failed"] += 1
            print(f"failed doc_id={doc.doc_id} code={doc.code} reason=提出時刻が無い", flush=True)
        docs = [d for d in docs if d.submit_datetime is not None]
        for start in range(0, len(docs), args.chunk):
            _read(engine, db, docs[start:start + args.chunk], copy, out)
    finally:
        db.close()
    counts = " ".join(f"{k}={v}" for k, v in out.items())
    print(f"完了 {counts} extractor={edinet.EXTRACTOR} {corpus.sizes(engine)}", flush=True)
    return 1 if out["failed"] and not out["docs"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
