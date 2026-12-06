from __future__ import annotations

import base64
import json
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.segments_pdf.export import _h, connect, financials, html_of, scope_of
from tools.segments_pdf.measure import OUT_OF_SCOPE, PASSED, Result, judge

PASSED_SAMPLE = 20


def failing_or_sampled(d: dict, r: Result) -> bool:
    if r.key in OUT_OF_SCOPE:
        return False
    return r.key != PASSED or _h(d["disclosure_no"]) % PASSED_SAMPLE == 0


def labels_differ(d: dict, r: Result) -> bool:
    return r.key == PASSED and r.labels != "labels-match"


def dump(keep: Callable[[dict, Result], bool]) -> int:
    con = connect()
    _, scope = scope_of(con)
    for d in scope:
        d["fin"] = financials(con, d["disclosure_no"], d["period_end"])
        raw = html_of(con, d["disclosure_no"])
        try:
            r = judge(d, raw)
        except Exception:
            continue
        if keep(d, r):
            print(json.dumps({"kind": "doc", "split": "all", "key": r.key, "labels": r.labels, **d,
                              "html_gz": base64.b64encode(raw).decode()}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(dump(failing_or_sampled))
