from __future__ import annotations

import os
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "analyzer" / "agent_forecast"))
import pit  # noqa: E402

DB = Path(os.environ.get("PROD_RO_DB", "stock.db"))
DATA = DB.parent / "data"
FROM, UNTIL = sys.argv[1] if len(sys.argv) > 1 else "2026-11-01", sys.argv[2] if len(sys.argv) > 2 else "2026-11-30T23:59"
STEP = timedelta(minutes=1)


def tanshin(corp, code: str, as_of) -> set[str]:
    return {r["doc_id"][-14:] for r in pit._corpus_docs(corp, code, as_of, None, pit.Counts()) if r["source"] == "tdnet"}


def main() -> None:
    con = pit.connect(DB)
    corp = pit.connect(DATA / "corpus" / "corpus.db", immutable=True)
    targets = pit.find_targets(con, pit.parse_as_of(FROM), until=pit.parse_as_of(UNTIL))
    totals = Counter()
    shapes = Counter()
    by_hour = Counter()
    for t in targets:
        ann = pit.announcement(con, t.code, t.period_type, t.period_end)
        announced = pit.readable_on(ann["submitted_at"])
        before, after = tanshin(corp, t.code, announced - STEP), tanshin(corp, t.code, announced + STEP)
        own = ann["doc_id"][-14:]
        totals["targets"] += 1
        totals["tanshin_before"] += len(before)
        totals["tanshin_after"] += len(after)
        totals["own_in_before"] += own in before
        totals["own_in_after"] += own in after
        shapes[(len(after) - len(before), own in after)] += 1
        fin_b = pit.financials(con, t.code, announced - STEP, None, pit.Counts())
        fin_a = pit.financials(con, t.code, announced + STEP, None, pit.Counts())
        end = t.period_end.isoformat()
        totals["fin_target_before"] += any(c["period_end"] == end for c in fin_b["cumulative"])
        totals["fin_target_after"] += any(c["period_end"] == end for c in fin_a["cumulative"])
        sb = pit.summaries(con, t.code, announced - STEP, None, pit.Counts())
        sa = pit.summaries(con, t.code, announced + STEP, None, pit.Counts())
        totals["summary_own_before"] += any(s["disclosure_no"] == own for s in sb)
        totals["summary_own_after"] += any(s["disclosure_no"] == own for s in sa)
        by_hour[f"{announced:%H}時台 後に入る={own in after}"] += 1
    print(f"期間 {FROM}〜{UNTIL} に最初の短信が出た決算")
    for k, v in totals.items():
        print(f"{k}\t{v}")
    print("短信の件数の差（後−前）と、その決算の短信が後に入ったか")
    for (d, own), n in sorted(shapes.items()):
        print(f"差={d}\t後に入る={own}\t{n}")
    print("発表の時刻（時台）")
    for k, n in sorted(by_hour.items()):
        print(f"{k}\t{n}")


if __name__ == "__main__":
    main()
