"""KAB-771（マージしない検証）: prod-run の囲いの中で corpus.db・briefings.db を対象の銘柄だけに切り出し、
tar.gz を標準出力に流す。./run.sh prod-run analyzer/agent_forecast/kab771/slice_corpus_prod.py > corpus.tgz
"""
from __future__ import annotations

import io
import os
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from slice_corpus import FILTERS, slice_db  # noqa: E402

src = Path(os.environ["PROD_RO_DB"]).parent / "data" / "corpus"
codes = sorted({line.split("\t")[1] for line in (HERE / "targets.tsv").read_text().splitlines() if line.strip()})
with tempfile.TemporaryDirectory() as tmp:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in FILTERS:
            out = Path(tmp) / name
            print(name, slice_db(src / name, out, codes), file=sys.stderr, flush=True)
            tar.add(out, arcname=name)
            out.unlink()
    sys.stdout.buffer.write(buf.getvalue())
