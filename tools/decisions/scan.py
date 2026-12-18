"""sample.py の JSONL の短信に小さい質問セットを流し、確率を SQLite に貯める（KAB-877）。

止めても同じ引数で続きから流せる。無料枠の毎分の上限に当たったら、応答の言う秒数だけ待つ。

    set -a && source ~/.secrets.env && set +a
    python -m tools.decisions.scan --sample sample.jsonl --db features.db
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from tools.decisions import questions

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-2"


def call(api_key: str, text: str, qs: dict) -> tuple[dict, float]:
    body = json.dumps({"model": MODEL, "input": text, "questions": qs}, ensure_ascii=False).encode()
    req = urllib.request.Request(
        ENDPOINT, data=body, method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    waits = 0
    while True:
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode()), (time.perf_counter() - t0) * 1000
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:500]
            if e.code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {e.code}: {detail}") from e
            m = re.search(r"retry in (\d+)s", detail)
            wait = int(m.group(1)) + 1 if m else min(60 * 2 ** waits, 1800)
            if not m or "per minute" not in detail:
                print(datetime.now().isoformat(timespec="seconds"), e.code, detail[:200], f"wait {wait}s", flush=True)
            waits += 1
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError) as e:
            print(datetime.now().isoformat(timespec="seconds"), repr(e), flush=True)
            time.sleep(30)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sample", required=True)
    p.add_argument("--db", required=True)
    p.add_argument("--limit", type=int)
    args = p.parse_args()
    key = os.environ["GEMINI_API_KEY"]
    qs, version = questions.compact(), questions.COMPACT_VERSION

    db = sqlite3.connect(args.db)
    db.execute("create table if not exists answers (doc_id text, version text, qid text, prob real, confidence real,"
               " primary key (doc_id, version, qid))")
    db.execute("create table if not exists calls (doc_id text, version text, input_tokens integer, ms integer, at text,"
               " primary key (doc_id, version))")
    done = {r[0] for r in db.execute("select doc_id from calls where version = ?", (version,))}

    rows = [json.loads(line) for line in Path(args.sample).read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if "doc_id" in r and r["doc_id"] not in done]
    # 途中で止めても全四半期が均等に残るよう、doc_id のハッシュ順に流す
    rows.sort(key=lambda r: hashlib.sha256(r["doc_id"].encode()).hexdigest())
    for n, row in enumerate(rows[: args.limit]):
        resp, ms = call(key, row["text"], qs)
        with db:
            db.executemany("insert or replace into answers values (?, ?, ?, ?, ?)", [
                (row["doc_id"], version, qid, a["noul"], a.get("confidence")) for qid, a in resp["answers"].items()])
            db.execute("insert or replace into calls values (?, ?, ?, ?, ?)", (
                row["doc_id"], version, resp["usage"]["total_input_tokens"], round(ms),
                datetime.now().isoformat(timespec="seconds")))
        if n % 50 == 0:
            print(datetime.now().isoformat(timespec="seconds"), len(done) + n + 1, "/", len(done) + len(rows), flush=True)


if __name__ == "__main__":
    main()
