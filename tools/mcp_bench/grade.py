import argparse
import json
import re
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
PCT_TOL = 0.2
AMOUNT_REL_TOL = 0.003
JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


def parse_answer(text: str) -> dict:
    blocks = JSON_BLOCK.findall(text or "")
    if not blocks:
        return {}
    try:
        return json.loads(blocks[-1])
    except json.JSONDecodeError:
        return {}


def to_number(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except ValueError:
        return None


def correct(key: str, want: float, got) -> bool:
    n = to_number(got)
    if n is None:
        return False
    if key.endswith("_pct"):
        return abs(n - want) <= PCT_TOL
    return abs(n - want) <= abs(want) * AMOUNT_REL_TOL


def grade(row: dict, truth: dict) -> dict:
    want = truth[row["qid"]]
    got = parse_answer(row["answer"])
    hits = {k: correct(k, v, got.get(k)) for k, v in want.items()}
    return row | {"parsed": bool(got), "hits": hits, "score": sum(hits.values()) / len(hits)}


def summarize(rows: list[dict]) -> dict:
    return {
        "runs": len(rows),
        "accuracy": round(statistics.mean(r["score"] for r in rows), 3),
        "unparsed": sum(not r["parsed"] for r in rows),
        "cost_median": round(statistics.median(r["cost_usd"] or 0 for r in rows), 4),
        "cost_total": round(sum(r["cost_usd"] or 0 for r in rows), 3),
        "input_tokens_median": int(statistics.median(r["input_tokens"] for r in rows)),
        "output_tokens_median": int(statistics.median(r["output_tokens"] for r in rows)),
        "tool_result_chars_median": int(statistics.median(r["tool_result_chars"] for r in rows)),
        "turns_median": statistics.median(r["turns"] or 0 for r in rows),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("label")
    ap.add_argument("--out", default="/tmp/kab683/runs")
    ap.add_argument("--by-question", action="store_true")
    ap.add_argument("--misses", action="store_true")
    a = ap.parse_args()
    truth = json.loads((HERE / "truth.json").read_text(encoding="utf-8"))
    rows = [grade(json.loads(p.read_text()), truth) for p in sorted((Path(a.out) / a.label).glob("*/*/result.json"))]
    report = {}
    for cond in sorted({r["cond"] for r in rows}):
        mine = [r for r in rows if r["cond"] == cond]
        report[cond] = summarize(mine)
        if a.by_question:
            report[cond]["by_question"] = {
                q: summarize([r for r in mine if r["qid"] == q]) for q in sorted({r["qid"] for r in mine})}
        if a.misses:
            report[cond]["misses"] = sorted(
                f"{r['qid']}-{r['rep']}:{k}" for r in mine for k, ok in r["hits"].items() if not ok)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
