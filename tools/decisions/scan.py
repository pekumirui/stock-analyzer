"""sample.py の JSONL の短信に質問セットを流し、確率を SQLite に貯める（KAB-877）。

止めても同じ引数で続きから流せる。有料の鍵（GEMINI_API_KEY_PAID）は --paid-tokens の入力トークンまで並べて流し、
使い切るか鍵が断られたら、残りを無料の鍵（GEMINI_API_KEY）で 1 本ずつ流す。無料枠の毎分の上限に当たったら待つ。

    set -a && source ~/.secrets.env && set +a
    python -m tools.decisions.scan --sample all.jsonl --db features_all.db --version v1f8 --paid-tokens 95000000
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from tools.decisions import questions

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-2"
WORKERS = 8
BATCH = 200


class KeyRefused(Exception):
    """鍵の残高切れ・無効など、待っても直らない断られ方。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def call(api_key: str, text: str, qs: dict, *, patient: bool) -> tuple[dict, float]:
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
            per_minute = e.code == 429 and "per minute" in detail
            if e.code == 400:
                raise RuntimeError(f"HTTP 400: {detail}") from e
            if not patient and not per_minute and (e.code < 500 or waits >= 5):
                raise KeyRefused(f"HTTP {e.code}: {detail}") from e
            m = re.search(r"retry in (\d+)s", detail)
            wait = int(m.group(1)) + 1 if m else min(60 * 2 ** waits, 1800)
            if not per_minute:
                print(_now(), e.code, detail[:200], f"wait {wait}s", flush=True)
            waits += 1
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            print(_now(), repr(e), flush=True)
            time.sleep(30)


def _rows(path: str, done: set[str]):
    """doc_id のハッシュ順。途中で止めても全四半期が均等に残る。本文は順番が来てから読む。"""
    index = []
    with Path(path).open("rb") as f:
        while True:
            pos = f.tell()
            line = f.readline()
            if not line:
                break
            m = re.match(rb'\{"doc_id": "([^"]+)"', line)
            if m and m.group(1).decode() not in done:
                index.append((hashlib.sha256(m.group(1)).hexdigest(), pos))
        index.sort()
        yield len(index)
        for _, pos in index:
            f.seek(pos)
            yield json.loads(f.readline())


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sample", required=True)
    p.add_argument("--db", required=True)
    p.add_argument("--version", choices=tuple(questions.SETS), required=True)
    p.add_argument("--paid-tokens", type=int, default=0, help="有料の鍵で使う入力トークンの上限（前回までの分を含む）")
    p.add_argument("--limit", type=int)
    args = p.parse_args()
    qs = questions.select(args.version)

    db = sqlite3.connect(args.db)
    db.execute("create table if not exists answers (doc_id text, version text, qid text, prob real, confidence real,"
               " primary key (doc_id, version, qid))")
    db.execute("create table if not exists calls (doc_id text, version text, input_tokens integer, ms integer, at text,"
               " paid integer, primary key (doc_id, version))")
    done = {r[0] for r in db.execute("select doc_id from calls where version = ?", (args.version,))}
    paid_used = db.execute("select coalesce(sum(input_tokens), 0) from calls where paid = 1").fetchone()[0]

    def save(row: dict, resp: dict, ms: float, paid: bool) -> int:
        tokens = resp["usage"]["total_input_tokens"]
        with db:
            db.executemany("insert or replace into answers values (?, ?, ?, ?, ?)", [
                (row["doc_id"], args.version, qid, a["noul"], a.get("confidence")) for qid, a in resp["answers"].items()])
            db.execute("insert or replace into calls values (?, ?, ?, ?, ?, ?)", (
                row["doc_id"], args.version, tokens, round(ms), _now(), int(paid)))
        return tokens

    rows = _rows(args.sample, done)
    total = next(rows)
    if args.limit:
        total = min(total, args.limit)
    count = 0
    leftover: list[dict] = []

    paid_key = os.environ.get("GEMINI_API_KEY_PAID")
    if paid_key and args.paid_tokens:
        refused = False
        with ThreadPoolExecutor(WORKERS) as pool:
            while not refused and paid_used < args.paid_tokens and count < total:
                batch = [r for _, r in zip(range(min(BATCH, total - count)), rows)]
                futures = {pool.submit(call, paid_key, r["text"], qs, patient=False): r for r in batch}
                for fut in as_completed(futures):
                    try:
                        resp, ms = fut.result()
                    except KeyRefused as e:
                        if not refused:
                            print(_now(), "有料の鍵が断られた:", e, flush=True)
                        refused = True
                        leftover.append(futures[fut])
                        continue
                    paid_used += save(futures[fut], resp, ms, True)
                    count += 1
                print(_now(), "paid", count, "/", total, "tokens", paid_used, flush=True)
        print(_now(), "有料の鍵を終える。入力トークン", paid_used, flush=True)

    free_key = os.environ["GEMINI_API_KEY"]
    n = 0
    for source in (leftover, rows):
        for row in source:
            if count >= total:
                break
            resp, ms = call(free_key, row["text"], qs, patient=True)
            save(row, resp, ms, False)
            count += 1
            n += 1
            if n % 200 == 0:
                print(_now(), "free", count, "/", total, flush=True)
    print(_now(), "done", count, flush=True)


if __name__ == "__main__":
    main()
