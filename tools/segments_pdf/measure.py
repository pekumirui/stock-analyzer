from __future__ import annotations

import argparse
import base64
import gzip
import json
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.xbrl.pdf.segment_reader import Reading, read_segments
from app.xbrl.pdf.segment_gate import check
from app.xbrl.pdf.segments import segment_values
from app.xbrl.segments import _label_fixes, segment_member_label

EXAMPLES = 10
PASSED = "passed"
OUT_OF_SCOPE = frozenset({"not_found:no-heading", "not_found:single-segment"})


def _norm(code: str, label: str) -> str:
    shown = segment_member_label(label)
    shown = _label_fixes()[0].get((code, shown), shown)
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", shown))


def label_diff(code: str, reading: Reading, neighbour: list[str]) -> tuple[list[str], list[str]]:
    mine = {_norm(code, r.label) for r in reading.rows if r.kind == "segment"}
    theirs = {_norm(code, x) for x in neighbour}
    return sorted(mine - theirs), sorted(theirs - mine)


@dataclass(frozen=True)
class Result:
    disclosure_no: str
    code: str
    std: str
    stratum: str
    key: str
    detail: str
    measure: str | None
    labels: str | None
    seconds: float


def judge(d: dict, html_gz: bytes) -> Result:
    t0 = time.perf_counter()
    html = gzip.decompress(html_gz).decode("utf-8", "replace")
    reading = read_segments(html, date.fromisoformat(d["fiscal_year_start"]), date.fromisoformat(d["period_end"]))
    verdict = check(reading, d["fin"], d["stmt"]) if reading.status == "parsed" else None
    seconds = time.perf_counter() - t0
    labels = None
    if verdict is None:
        key, detail = f"{reading.status}:{reading.reason.split(':')[0]}", reading.reason
    elif verdict.ok and segment_values(reading) is None:
        key, detail = "gate:duplicate-label", ""
    elif verdict.ok:
        key, detail = PASSED, ""
        extra, missing = label_diff(d["code"], reading, [m[0] for m in d["neighbour"]["members"] if m[1] == "segment"])
        labels = "labels-match" if not extra and not missing else f"labels-differ pdf-only={extra} xbrl-only={missing}"
    else:
        key, detail = f"gate:{verdict.cause}", verdict.detail
    return Result(d["disclosure_no"], d["code"], d["std"], d["stratum"], key, detail,
                  verdict.profit_measure if verdict else None, labels, seconds)


def report(results: list[Result], title: str) -> str:
    outcome = Counter(r.key for r in results)
    total = len(results)
    lines = [f"# {title} n={total}", ""]
    lines += [f"- {k}: {v} ({100 * v / total:.1f}%)" for k, v in outcome.most_common()]
    passed = [r for r in results if r.key == PASSED]
    lines += ["", "## profit measure (passed)", ""]
    lines += [f"- {k}: {v}" for k, v in Counter(r.measure for r in passed).most_common()]
    differ = [r for r in passed if r.labels != "labels-match"]
    lines += ["", "## labels vs neighbouring XBRL (passed)", "",
              f"- labels-match: {len(passed) - len(differ)}", f"- labels-differ: {len(differ)}"]
    lines += [f"  - {r.disclosure_no} {r.code} {r.labels}" for r in differ[:EXAMPLES * 2]]
    for name, key_of in (("standard", lambda r: r.std), ("stratum", lambda r: r.stratum)):
        groups: dict[str, list[Result]] = defaultdict(list)
        for r in results:
            groups[key_of(r)].append(r)
        lines += ["", f"## by {name} (passed/total)", ""]
        lines += [f"- {k}: {sum(r.key == PASSED for r in v)}/{len(v)}" for k, v in sorted(groups.items())]
    examples: dict[str, list[Result]] = defaultdict(list)
    for r in results:
        if r.key != PASSED:
            examples[r.key].append(r)
    lines += ["", "## failure examples", ""]
    for key, items in sorted(examples.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"### {key} ({len(items)})")
        lines += [f"- {r.disclosure_no} {r.code} {r.std}: {r.detail[:160]}" for r in items[:EXAMPLES]]
    if results:
        q = sorted(r.seconds for r in results)
        summary = (
            f"- n={len(q)} mean {statistics.mean(q) * 1000:.0f} ms / median {statistics.median(q) * 1000:.0f} ms / "
            f"p95 {q[max(0, int(len(q) * 0.95) - 1)] * 1000:.0f} ms / max {q[-1] * 1000:.0f} ms / total {sum(q):.0f} s"
        )
        lines += ["", "## time per document (decompress + parse + gate)", "", summary]
    return "\n".join(lines) + "\n"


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
    ap.add_argument("--log", type=Path)
    args = ap.parse_args(argv)
    results = [judge(d, base64.b64decode(d["html_gz"])) for d in _docs(args.export, args.split)]
    text = report(results, f"split={args.split}")
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    if args.log:
        args.log.write_text("".join(f"{r.disclosure_no}\t{r.code}\t{r.std}\t{r.stratum}\t{r.key}\n" for r in results),
                            encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
