from __future__ import annotations

import argparse
import fcntl
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db import SessionLocal
from app.market import briefing_index as bi
from app.market.briefing_files import read_briefing
from app.market.homepages import ordinary_code
from app.share_paths import share_path

PROGRESS_EVERY = 500


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="決算説明資料 PDF のページ目次・全文検索索引を briefings.db に入れる（KAB-730）")
    ap.add_argument("--code", action="append", default=[], help="4 or 5 digit code (repeatable)")
    ap.add_argument("--since", type=date.fromisoformat, help="この日（YYYY-MM-DD）以降に開示された資料だけ")
    ap.add_argument("--limit", type=int, default=0, help="処理する資料の上限（新しい順。0 で全件）")
    ap.add_argument("--redo", action="store_true", help="索引済みの資料も読み直す")
    ap.add_argument("--index", type=Path, default=None, help="既定は data/corpus/briefings.db")
    ap.add_argument("--dry-run", action="store_true", help="対象件数を数えるだけで索引を書かない")
    ap.add_argument("--progress", type=int, default=PROGRESS_EVERY, help="進捗を出す間隔（資料数。0 で出さない）")
    args = ap.parse_args(argv)
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    if args.progress < 0:
        ap.error("--progress must be >= 0")
    return args


@contextmanager
def _sole_writer(index: Path) -> Iterator[bool]:
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{index}.lock", "a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def run(
    args: argparse.Namespace,
    *,
    briefing_root: Path | None = None,
    log: Callable[[str], None] = print,
    broken: frozenset[tuple[str, str]] | None = None,
) -> int:
    if args.dry_run:
        return _index(args, briefing_root=briefing_root, log=log, broken=broken)
    index = Path(args.index) if args.index is not None else bi.default_path()
    with _sole_writer(index) as sole:
        if not sole:
            log(f"skip: 別の briefing_index が {index} を書いている")
            return 0
        return _index(args, briefing_root=briefing_root, log=log, broken=broken)


def _index(
    args: argparse.Namespace,
    *,
    briefing_root: Path | None,
    log: Callable[[str], None],
    broken: frozenset[tuple[str, str]] | None,
) -> int:
    known = bi.load_broken() if broken is None else broken
    engine = bi.open_engine(args.index)
    done = bi.indexed_fingerprints(engine)
    codes = [ordinary_code(c) for c in args.code] or None
    db = SessionLocal()
    try:
        docs = bi.pending_documents(
            db,
            done,
            codes=codes,
            since=args.since,
            limit=args.limit,
            redo=args.redo,
        )
        visible = bi.visible_map(db)
    finally:
        db.close()
    known_broken = sum((d.document_id, d.sha256) in known for d in docs)
    docs = [d for d in docs if (d.document_id, d.sha256) not in known]

    if args.dry_run:
        log(f"dry-run: pending={len(docs)} known_broken={known_broken} already_indexed={len(done)} {bi.stats(engine)}")
        return 0

    root = briefing_root if briefing_root is not None else share_path("briefing")
    indexed = failed = added_pages = added_no_text = 0
    started = time.monotonic()
    for pos, doc in enumerate(docs, 1):
        try:
            pdf = read_briefing(doc.rel_path, storage=doc.storage, root=root)
            meta = bi.index_document(engine, doc, pdf)
            indexed += 1
            added_pages += meta.pages
            if meta.has_no_text:
                added_no_text += 1
        except Exception as exc:
            failed += 1
            log(f"skip {doc.document_id} ({doc.code}): {type(exc).__name__}: {exc}")
        if args.progress and pos % args.progress == 0:
            elapsed = time.monotonic() - started
            log(f"progress {pos}/{len(docs)} indexed={indexed} failed={failed} pages={added_pages} elapsed={elapsed:.1f}s")

    elapsed = time.monotonic() - started
    synced = bi.sync_visible(engine, visible)
    summary = bi.stats(engine)
    log(
        f"完了 indexed={indexed} failed={failed} known_broken={known_broken} added_pages={added_pages} "
        f"added_no_text_docs={added_no_text} visible_synced={synced} elapsed={elapsed:.1f}s {summary}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    return run(parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
