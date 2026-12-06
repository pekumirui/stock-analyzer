from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.segments_pdf.export import connect, financials, html_of, scope_of
from tools.segments_pdf.measure import judge, report


def main() -> int:
    con = connect()
    counts, scope = scope_of(con)
    print(json.dumps({"kind": "scope", "counts": dict(sorted(counts.items()))}, ensure_ascii=False), flush=True)
    results = []
    for d in scope:
        d["fin"] = financials(con, d["disclosure_no"], d["period_end"])
        try:
            r = judge(d, html_of(con, d["disclosure_no"]))
        except Exception as exc:
            print(json.dumps({"kind": "error", "disclosure_no": d["disclosure_no"], "error": repr(exc)[:200]}), flush=True)
            continue
        results.append(r)
        print(json.dumps({"kind": "doc", "no": r.disclosure_no, "code": r.code, "stratum": r.stratum, "key": r.key,
                          "labels": r.labels, "ms": round(r.seconds * 1000)}, ensure_ascii=False), flush=True)
    print(json.dumps({"kind": "report", "text": report(results, "full run")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
