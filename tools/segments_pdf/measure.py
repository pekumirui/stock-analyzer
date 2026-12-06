from __future__ import annotations

import argparse
import base64
import gzip
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.segments_pdf.gate import check, label_diff
from tools.segments_pdf.parse import read_segments

EXAMPLES = 10


def _docs(path: Path, split: str):
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            if d["kind"] == "doc" and (split == "all" or d["split"] == split):
                yield d


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("export", type=Path)
    ap.add_argument("--split", default="dev")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--only")
    ap.add_argument("--log", type=Path)
    args = ap.parse_args(argv)
    outcome: Counter = Counter()
    by_stratum: dict[str, Counter] = defaultdict(Counter)
    examples: dict[str, list[str]] = defaultdict(list)
    measures: Counter = Counter()
    label_rows: list[str] = []
    label_status: Counter = Counter()
    timings: list[float] = []
    log: list[str] = []
    for d in _docs(args.export, args.split):
        if args.only and d["disclosure_no"] != args.only:
            continue
        t0 = time.perf_counter()
        html = gzip.decompress(base64.b64decode(d["html_gz"])).decode("utf-8", "replace")
        reading = read_segments(html, date.fromisoformat(d["fiscal_year_start"]), date.fromisoformat(d["period_end"]))
        verdict = check(reading, d["fin"], d["stmt"]) if reading.status == "parsed" else None
        timings.append(time.perf_counter() - t0)
        if verdict is None:
            key = f"{reading.status}:{reading.reason.split(':')[0]}"
        elif verdict.ok:
            key = "passed"
            measures[verdict.profit_measure] += 1
            extra, missing = label_diff(d["code"], reading, [m[0] for m in d["neighbour"]["members"] if m[1] == "segment"])
            status = "labels-match" if not extra and not missing else "labels-differ"
            label_status[status] += 1
            if status == "labels-differ":
                label_rows.append(f"{d['disclosure_no']} {d['code']} pdf-only={extra} xbrl-only={missing}")
        else:
            key = f"gate:{verdict.cause}"
        outcome[key] += 1
        log.append(f"{d['disclosure_no']}\t{d['code']}\t{d['std']}\t{d['stratum']}\t{key}")
        by_stratum[d["stratum"]][key == "passed"] += 1
        if key != "passed":
            detail = reading.reason if verdict is None else verdict.detail
            examples[key].append(f"{d['disclosure_no']} {d['code']} {d['std']} p{reading.page}: {detail[:160]}")
        if args.only:
            print(reading)
            print(verdict)
    total = sum(outcome.values())
    lines = [f"# split={args.split} n={total}", ""]
    lines += [f"- {k}: {v} ({100 * v / total:.1f}%)" for k, v in outcome.most_common()]
    lines += ["", "## profit measure (passed)", ""] + [f"- {k}: {v}" for k, v in measures.most_common()]
    lines += ["", "## labels vs neighbouring XBRL (passed)", ""] + [f"- {k}: {v}" for k, v in label_status.most_common()]
    lines += [f"  - {x}" for x in label_rows[:EXAMPLES * 2]]
    lines += ["", "## by stratum (passed/total)", ""]
    lines += [f"- {s}: {c[True]}/{c[True] + c[False]}" for s, c in sorted(by_stratum.items())]
    lines += ["", "## failure examples", ""]
    for key, items in sorted(examples.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"### {key} ({len(items)})")
        lines += [f"- {x}" for x in items[:EXAMPLES]]
    if timings:
        q = sorted(timings)
        summary = (
            f"- n={len(q)} mean {statistics.mean(q) * 1000:.0f} ms / median {statistics.median(q) * 1000:.0f} ms / "
            f"p95 {q[max(0, int(len(q) * 0.95) - 1)] * 1000:.0f} ms / max {q[-1] * 1000:.0f} ms"
        )
        lines += ["", "## time per document (decompress + parse + gate)", "", summary]
    text = "\n".join(lines) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    if args.log:
        args.log.write_text("\n".join(log) + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
