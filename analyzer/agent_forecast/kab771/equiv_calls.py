"""KAB-771（マージしない検証）: 対象の決算ごとに、決まった MCP 呼び出しを流して結果を JSON 行で出す。
本番（prod-run の囲い）と手元の切り出しで同じものを流し、出力を突き合わせる。

  ./run.sh prod-run analyzer/agent_forecast/kab771/equiv_calls.py > prod.jsonl
  python analyzer/agent_forecast/kab771/equiv_calls.py --db <stock.db> --share <data> > local.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pit_mcp import Locked, open_production  # noqa: E402

from app.point_in_time import parse_as_of  # noqa: E402

QUERIES = ("売上", "受注", "業績予想", "セグメント")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("--share", type=Path, default=None)
    args = ap.parse_args()
    db = args.db or Path(os.environ["PROD_RO_DB"])
    share = args.share or db.parent / "data"
    m = open_production(db, share, immutable=True)
    targets = [ln.split("\t") for ln in (HERE / "targets.tsv").read_text().splitlines() if ln.strip()]
    for tid, code, _, _, as_of in targets:
        locked = Locked(m, parse_as_of(as_of))
        c4 = code[:4]
        calls = [("corpus_search", {"code": c4, "query": q}) for q in QUERIES]
        calls += [("earnings_docs", {"code": c4}), ("briefing_toc", {"code": c4}),
                  ("briefing_search", {"code": c4, "query": "売上"})]
        calls += [("financial_statements", {"code": c4, "statement": st, "periods": 8}) for st in ("PL", "BS", "CF")]
        calls += [("earnings_detail", {"code": c4, "years": 3}), ("segments", {"code": c4, "years": 3}),
                  ("share_actions", {"code": c4}), ("monthly_get", {"code": c4, "year": int(as_of[:4])}),
                  ("fx_rate", {"pair": "USD/JPY", "date": as_of[:10]})]
        results = [locked.call(n, a) for n, a in calls]
        ids: list[str] = []
        for text, _ in results[:len(QUERIES)]:
            try:
                ids += [h["doc_id"] for h in json.loads(text).get("hits", [])[:2]]
            except (ValueError, AttributeError):
                pass
        reads = [("corpus_read", {"doc_id": d}) for d in list(dict.fromkeys(ids))[:4]]
        try:
            docs = json.loads(results[len(QUERIES) + 1][0]).get("documents", [])[:2]
            reads += [("briefing_page", {"document_id": d["document_id"], "page": 1}) for d in docs]
        except (ValueError, AttributeError, KeyError):
            pass
        for (n, a), r in zip(calls + reads, results + [locked.call(n, a) for n, a in reads]):
            print(json.dumps({"target": tid, "tool": n, "args": a, "text": r[0], "is_error": r[1]}, ensure_ascii=False),
                  flush=True)


if __name__ == "__main__":
    main()
