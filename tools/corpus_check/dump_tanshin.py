from __future__ import annotations

import base64
import gzip
import json
import os
import sqlite3
import sys
from pathlib import Path

CHUNK = 500


def main() -> int:
    path = Path(os.environ["PROD_RO_DB"]).parent / "data" / "corpus" / "corpus.db"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    rows = con.execute(
        "SELECT id, doc_id, code, doc_type, available_at, extractor, text FROM sections "
        "WHERE source = 'tdnet' AND section = 'qualitative' ORDER BY id"
    )
    keys = ("id", "doc_id", "code", "doc_type", "available_at", "extractor", "text")
    buf: list[str] = []
    n = 0
    for r in rows:
        buf.append(json.dumps(dict(zip(keys, r)), ensure_ascii=False))
        n += 1
        if len(buf) == CHUNK:
            print(base64.b64encode(gzip.compress(("\n".join(buf) + "\n").encode())).decode(), flush=True)
            buf.clear()
    if buf:
        print(base64.b64encode(gzip.compress(("\n".join(buf) + "\n").encode())).decode(), flush=True)
    print(f"END {n}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
