from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.xbrl.geo_regions import FAILED, MISMATCH, PARSED, REVENUE, read_geo


def _std(raw: str | None) -> str:
    raw = raw or ""
    if "IFRS" in raw:
        return "IFRS"
    if "US" in raw:
        return "USGAAP"
    return "JPGAAP"


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.1f}%)" if d else "0/0"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("zips", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--rows", type=Path)
    args = ap.parse_args(argv)

    paths = sorted(args.zips.rglob("*.zip"))
    timings: list[float] = []
    status: Counter = Counter()
    problems: dict[tuple[str, str], list[str]] = defaultdict(list)
    domestic_counts: Counter = Counter()
    odd_domestic: list[str] = []
    labels: Counter = Counter()
    rows_out: list[dict] = []
    for path in paths:
        doc_type = path.parent.name
        doc_id = path.name.split("_")[0]
        t0 = time.perf_counter()
        reading = read_geo(path.read_bytes())
        timings.append(time.perf_counter() - t0)
        std = _std(reading.accounting_standard)
        for t in reading.tables:
            status[(doc_type, std, t.metric, t.status)] += 1
            if t.status in (FAILED, MISMATCH):
                problems[(t.metric, t.status)].append(f"{doc_id} {doc_type} {std}: {t.reason}")
            for r in t.regions:
                rows_out.append({"doc_id": doc_id, "metric": t.metric, **asdict(r)})
            if t.metric != REVENUE or t.status != PARSED:
                continue
            dom = [r for r in t.regions if r.is_domestic]
            domestic_counts[len(dom)] += 1
            if len(dom) != 1:
                odd_domestic.append(f"{doc_id} domestic={[r.region_label for r in dom]} labels={[r.region_label for r in t.regions]}")
            labels.update((r.region_label, r.is_domestic, r.is_total, r.in_sum) for r in t.regions)

    lines = ["# KAB-687 地域ごとの情報: ルールで読めるかの計測", ""]
    lines.append(f"ZIP {len(paths)} 件（{', '.join(f'{k}={v}' for k, v in sorted(Counter(p.parent.name for p in paths).items()))}）")
    lines += ["", "## 表ごとの状態", "", "| 書類 | 基準 | 表 | 状態 | 件数 |", "|---|---|---|---|---|"]
    lines += [f"| {d} | {s} | {t} | {st} | {n} |" for (d, s, t, st), n in sorted(status.items())]
    for metric in ("revenue", "ppe"):
        parsed = sum(n for (_, _, t, st), n in status.items() if t == metric and st == PARSED)
        mismatch = sum(n for (_, _, t, st), n in status.items() if t == metric and st == MISMATCH)
        failed = sum(n for (_, _, t, st), n in status.items() if t == metric and st == FAILED)
        lines += ["", f"- {metric}: 読めた表 {parsed + mismatch}。照合が合った（parsed）{_pct(parsed, parsed + mismatch)}。failed {failed}"]
    lines += ["", "## 不一致と失敗", ""]
    for (metric, st), items in sorted(problems.items()):
        lines.append(f"- {metric} {st}: {len(items)}")
        lines += [f"  - {x}" for x in items]
    total_dom = sum(domestic_counts.values())
    lines += ["", "## 国内の判定（parsed の売上）", "", f"- 国内の行がちょうど 1 つ: {_pct(domestic_counts[1], total_dom)}。内訳 {dict(sorted(domestic_counts.items()))}", ""]
    lines += [f"- {x}" for x in odd_domestic]
    lines += ["", "ラベル上位 40（ラベル, 国内, 合計, 和に入れる）:", ""]
    lines += [f"- {k}: {n}" for k, n in labels.most_common(40)]
    if timings:
        q = sorted(timings)
        lines += [
            "",
            "## 時間（1 書類、ZIP を開くところから）",
            "",
            (
                f"- n={len(q)} 平均 {statistics.mean(q) * 1000:.0f} ms / 中央 {statistics.median(q) * 1000:.0f} ms / "
                f"p95 {q[int(len(q) * 0.95) - 1] * 1000:.0f} ms / 最大 {q[-1] * 1000:.0f} ms / 合計 {sum(q):.1f} s"
            ),
        ]
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if args.rows:
        with args.rows.open("w", encoding="utf-8") as fh:
            for r in rows_out:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
