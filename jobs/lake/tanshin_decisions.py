from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import httpx
import pandas as pd

from app import corpus, lake
from app.lake import tanshin
from app.lake.decisions import Rejected, ask, ipv4_client

FLUSH = 50


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="corpus.db の短信の添付資料を Gemini Decisions API で採点し、data/lake に追記する（KAB-711）")
    ap.add_argument("--since", type=date.fromisoformat, help="この日（YYYY-MM-DD）以降に出た短信だけ")
    ap.add_argument("--limit", type=int, default=20, help="採点する書類の数。新しい順。0 で全部")
    ap.add_argument("--dry-run", action="store_true", help="API を呼ばず、件数と推定トークンだけ出す")
    ap.add_argument("--dest", type=Path, default=None, help="既定は data/lake")
    ap.add_argument("--corpus", type=Path, default=None, help="読む corpus.db。既定は data/corpus/corpus.db")
    args = ap.parse_args(argv)
    if args.limit < 0:
        ap.error("--limit must be >= 0")
    return args


def _flush(buf: list[dict], root: Path | None) -> int:
    if not buf:
        return 0
    files = lake.write(tanshin.SOURCE, pd.DataFrame(buf), root=root)
    buf.clear()
    return len(files)


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    args = parse_args(argv)
    api_key = os.environ.get("GEMINI_API_KEY")
    if not args.dry_run and not api_key:
        print("GEMINI_API_KEY が無いので採点しない（--dry-run なら鍵なしで件数を出す）", flush=True)
        return 1
    done = tanshin.scored_keys(datetime.now(timezone.utc), args.dest)
    try:
        engine = corpus.read_engine(args.corpus)
    except FileNotFoundError as e:
        print(f"{e}（先に jobs/corpus/tanshin.py で入れる）", flush=True)
        return 1
    docs = tanshin.pending(engine, done, since=args.since, limit=args.limit)
    if args.dry_run:
        chars = sum(d.chars for d in docs)
        tokens = chars + tanshin.QUESTION_CHARS * len(docs)
        print(f"未採点 {len(docs)} 件 文字 {chars} 推定トークン {tokens}（1 文字 1 トークンで概算。質問文を含む）"
              f" 採点済み {len(done)} 件 question_set={tanshin.QUESTION_SET}", flush=True)
        return 0
    client = client or ipv4_client()
    buf: list[dict] = []
    scored = rejected = files = 0
    try:
        for doc in docs:
            body = corpus.document_text(engine, doc)
            try:
                scores = ask(client, api_key, body, tanshin.QUESTIONS)
            except Rejected as e:
                rejected += 1
                print(f"rejected key={doc.doc_id} code={doc.code} reason={e}", flush=True)
                continue
            buf += tanshin.rows(doc, body, scores, datetime.now(timezone.utc))
            scored += 1
            if scored % FLUSH == 0:
                files += _flush(buf, args.dest)
    finally:
        files += _flush(buf, args.dest)
    print(f"完了 scored={scored} rejected={rejected} files={files} question_set={tanshin.QUESTION_SET}", flush=True)
    return 1 if rejected and not scored else 0


if __name__ == "__main__":
    raise SystemExit(main())
