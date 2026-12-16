from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app import config, corpus
from app.db import SessionLocal
from app.share_paths import share_path
from app.transcripts import logmi
from jobs._r2common import fail_if_mount_down

PAGES = 10


def crawl(label: str, walk: Callable[[logmi.Run], None], *, corpus_path: Path | None, dest: Path | None,
          interval: float = logmi.INTERVAL_SEC) -> int:
    if not (config.LOGMI_EMAIL and config.LOGMI_PASSWORD):
        print(f"{label} LOGMI_EMAIL と LOGMI_PASSWORD が無いので何もしない", flush=True)
        return 0
    dest = dest or share_path("logmi")
    rc = fail_if_mount_down(label, dest, require_existing=False)
    if rc is not None:
        return rc
    engine = corpus.open_engine(corpus_path)
    db = SessionLocal()
    try:
        with logmi.client() as client:
            site = logmi.Site(client, interval)
            try:
                site.login(config.LOGMI_EMAIL, config.LOGMI_PASSWORD)
            except logmi.LoginFailed as exc:
                print(f"{label} login failed: {exc}", flush=True)
                return 1
            run = logmi.Run(site, db, engine, dest, lambda s: print(s, flush=True))
            walk(run)
            run.retry_truncated()
    finally:
        db.close()
    print(f"{label} done {run.counts.line()} {corpus.sizes(engine)}", flush=True)
    return 1 if run.counts.failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ログミーファイナンスの説明会の書き起こし（タグ 決算説明会・個人投資家向け説明会）の新しい記事を、会員でログインして取り、stock.db の transcripts と corpus.db の logmi に入れる（KAB-846）。タグごとに検索の 1 ページ目から読み、記事がすべて台帳にあるページで止める。本文が切れた記事（truncated）は毎回取り直す。過去分は tools/logmi/backfill.py")
    ap.add_argument("--pages", type=int, default=PAGES, help=f"タグごとに読む検索ページの上限。既定 {PAGES}（30 件/ページ）")
    ap.add_argument("--corpus", type=Path, default=None, help="既定は data/corpus/corpus.db")
    ap.add_argument("--dest", type=Path, default=None, help="原本の置き場。既定は data/logmi")
    args = ap.parse_args(argv)
    if args.pages < 1:
        ap.error("--pages must be a positive integer")

    def walk(run: logmi.Run) -> None:
        for tag in logmi.TAGS:
            run.walk(tag, stop_when_known=True, max_pages=args.pages)

    return crawl("logmi", walk, corpus_path=args.corpus, dest=args.dest)


if __name__ == "__main__":
    raise SystemExit(main())
