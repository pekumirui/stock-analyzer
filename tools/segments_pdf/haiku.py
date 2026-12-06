from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import XBRL_PDF_SEGMENT_READINGS_PATH
from app.xbrl.pdf._layout import read_pages
from app.xbrl.pdf._segments import _blocks
from app.xbrl.pdf._tanshin import drop_pre_correction
from app.xbrl.pdf.segments import FROM_READINGS, evaluate, reading_from_json
from tools.segments_pdf.measure import OUT_OF_SCOPE, PASSED, judge

SECTION_MAX = 12000
GAP_PER_SPACE = 6.0
MAX_SPACES = 8
TIMEOUT = 240
UNITS = ["YEN", "YEN_THOUSANDS", "YEN_MILLIONS", "YEN_HUNDRED_MILLIONS"]
KINDS = ["segment", "subtotal", "other", "total", "reconciling", "consolidated"]
NUMBERS = {"type": "array", "items": {"type": ["number", "null"]}}
BRIDGE = {"type": "array", "items": {
    "type": "object",
    "properties": {"label": {"type": "string"}, "kind": {"type": "string", "enum": KINDS}, "value": {"type": "number"}},
    "required": ["label", "kind", "value"]}}
SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "unit": {"type": "string", "enum": UNITS},
        "columns": {"type": "array", "items": {
            "type": "object", "properties": {"label": {"type": "string"}, "kind": {"type": "string", "enum": KINDS}},
            "required": ["label", "kind"]}},
        "rows": {"type": "object", "properties": {"sales": NUMBERS, "external": NUMBERS, "profit": NUMBERS},
                 "required": ["profit"]},
        "bridge": BRIDGE,
        "sales_bridge": BRIDGE,
    },
    "required": ["found"],
}
PROMPT = """以下は日本の決算短信（PDF）から、セグメント情報の部分だけを文字で抜き出したものです。列は空白で区切られ、表の罫線は失われています。

対象: {start} から {end} までの累計期間（{period}）の「報告セグメントごとの売上高及び利益（又は損失）の金額に関する情報」の表。前年同期の表は使わない。

次の JSON だけを返す:
- found: 対象期間の表があれば true。無ければ false にして他は省く
- unit: 表の金額の単位（YEN=円, YEN_THOUSANDS=千円, YEN_MILLIONS=百万円, YEN_HUNDRED_MILLIONS=億円）
- columns: 表の列を左から順に。label は列見出しを書かれたとおり（注の番号は外す）。kind は segment=各報告セグメント, subtotal=報告セグメントの計, other=その他, total=合計, reconciling=調整額・消去・全社, consolidated=四半期連結損益計算書計上額・連結
- rows: 列と同じ順・同じ数の配列。表の数字を単位を変えずにそのまま。△ や ▲ や（）はマイナス、空欄や－は null
  - sales: 売上高（営業収益・売上収益・経常収益）の計の行。外部顧客への売上とセグメント間の内部売上の合計
  - external: 外部顧客への売上高の行（無ければ省く）
  - profit: セグメント利益（又は損失）の行
- bridge: 表のセグメント利益の合計が連結の利益（営業利益・経常利益・税引前利益など）と同じ表で突き合わない時だけ、すぐ後の差異調整の表（対象期間の列）を上から順に。最初の行（報告セグメント計など）は kind=subtotal、最後の連結損益計算書の利益の行は kind=consolidated、間は reconciling（その他の区分の利益は other）。value は表の数字そのまま

- sales_bridge: 表の売上高の合計（計上額）が連結の売上高（経常収益など）と一致しない時だけ、差異調整の表の売上高（収益）側を bridge と同じ形で

読み取れない数字を推測で埋めない。

----
{text}
"""


def section_text(html: str) -> str:
    pages = drop_pre_correction(read_pages(html))
    lines = [(p.index, line) for p in pages for line in p.lines]
    out: list[str] = []
    for body in _blocks(lines):
        for _, line in body:
            words = sorted(line.words, key=lambda w: w.x0)
            text = words[0].text if words else ""
            for left, right in zip(words, words[1:]):
                spaces = max(1, min(MAX_SPACES, round((right.x0 - left.x1) / GAP_PER_SPACE)))
                text += " " * spaces + right.text
            out.append(text)
        out.append("----")
    return "\n".join(out)[:SECTION_MAX]


def _config_dir(base: Path) -> Path:
    home = base / "claude-config"
    home.mkdir(parents=True, exist_ok=True)
    link = home / ".credentials.json"
    if not link.is_symlink():
        link.unlink(missing_ok=True)
        link.symlink_to(Path.home() / ".claude" / ".credentials.json")
    return home


def ask(prompt: str, base: Path) -> tuple[dict | None, str, float]:
    work = base / "cwd"
    work.mkdir(parents=True, exist_ok=True)
    env = os.environ | {"CLAUDE_CONFIG_DIR": str(_config_dir(base)), "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    cmd = ["claude", "-p", "--model", "haiku", "--output-format", "json", "--tools", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--no-session-persistence",
           "--json-schema", json.dumps(SCHEMA, ensure_ascii=False)]
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, input=prompt, cwd=work, env=env, capture_output=True, text=True,
                              timeout=TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return None, "timeout", time.perf_counter() - t0
    seconds = time.perf_counter() - t0
    try:
        envelope = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, f"no-json rc={proc.returncode} {proc.stderr[:200]}", seconds
    answer = envelope.get("structured_output")
    if answer is None:
        text = (envelope.get("result") or "").strip().removeprefix("```json").removesuffix("```")
        try:
            answer = json.loads(text)
        except json.JSONDecodeError:
            return None, f"unparsed {text[:200]}", seconds
    return answer, "", seconds


def _reading_json(no: str, code: str, answer: dict) -> dict | None:
    columns = answer.get("columns") or []
    rows = {k: v for k, v in (answer.get("rows") or {}).items() if k in ("sales", "external", "profit") and v}
    if not answer.get("found") or answer.get("unit") not in UNITS or not columns:
        return None
    if any(len(v) != len(columns) for v in rows.values()):
        return None
    out = {"disclosure_no": no, "code": code, "unit": answer["unit"], "columns": columns, "rows": rows}
    for key in ("bridge", "sales_bridge"):
        if answer.get(key):
            out[key] = answer[key]
    return out


def targets(path: Path) -> list[dict]:
    out = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            key = judge(d, base64.b64decode(d["html_gz"])).key
            if key != PASSED and key not in OUT_OF_SCOPE:
                d["rules_key"] = key
                out.append(d)
    return out


def one(d: dict, base: Path) -> dict:
    cache = base / "raw" / f"{d['disclosure_no']}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    html = gzip.decompress(base64.b64decode(d["html_gz"])).decode("utf-8", "replace")
    period = "第1四半期" if d["period"] == "1Q" else "第3四半期"
    prompt = PROMPT.format(start=d["fiscal_year_start"], end=d["period_end"], period=period, text=section_text(html))
    answer, error, seconds = ask(prompt, base)
    reading = _reading_json(d["disclosure_no"], d["code"], answer) if answer else None
    verdict = "no-reading" if reading is None else evaluate(reading_from_json(reading), d["fin"], d["stmt"],
                                                            FROM_READINGS).cause
    result = {"disclosure_no": d["disclosure_no"], "code": d["code"], "rules_key": d["rules_key"],
              "verdict": verdict, "error": error, "seconds": round(seconds, 1), "reading": reading, "answer": answer}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def write_config(results: list[dict], path: Path) -> int:
    raw = json.loads(path.read_text(encoding="utf-8"))
    kept = {r["disclosure_no"]: r for r in raw.get("readings") or []}
    for r in results:
        if r["verdict"] == FROM_READINGS:
            kept[r["disclosure_no"]] = r["reading"]
    raw["readings"] = [kept[k] for k in sorted(kept)]
    lines = ['{', f'  "_meta": {json.dumps(raw["_meta"], ensure_ascii=False)},', '  "readings": [']
    lines += [f"    {json.dumps(r, ensure_ascii=False)}," for r in raw["readings"]]
    if raw["readings"]:
        lines[-1] = lines[-1].rstrip(",")
    lines += ["  ]", "}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(raw["readings"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ルールで通らない短信 PDF のセグメント表を Haiku で一度だけ読み、同じ照合にかける")
    ap.add_argument("docs", type=Path, help="tools/segments_pdf/dump.py の出力（html_gz・fin・stmt 付き）")
    ap.add_argument("--out", type=Path, default=Path("/tmp/kab688/haiku"))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--write-config", action="store_true", help="照合を通った読みを config に足す")
    args = ap.parse_args(argv)
    todo = targets(args.docs)[: args.limit]
    print(f"targets={len(todo)}", flush=True)
    with ThreadPoolExecutor(max_workers=min(args.jobs, 4)) as pool:
        results = list(pool.map(lambda d: one(d, args.out), todo))
    counts = Counter(r["verdict"] for r in results)
    asked = [r["seconds"] for r in results if r["seconds"]]
    (args.out / "readings.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"counts": dict(counts.most_common()), "mean_seconds": round(sum(asked) / len(asked), 1) if asked
                      else None, "out": str(args.out / "readings.json")}, ensure_ascii=False), flush=True)
    if args.write_config:
        print(f"config readings={write_config(results, XBRL_PDF_SEGMENT_READINGS_PATH)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
