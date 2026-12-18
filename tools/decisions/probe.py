"""質問を相乗りさせたときの課金・応答時間・確率のぶれを測る（KAB-877）。

予備検証の 10 社（dataset.json）に、予備検証の 5 問だけ・5 問＋v1 の先頭 N 問を流し、
usage と 5 問の確率を比べる。

    set -a && source ~/.secrets.env && set +a
    python -m tools.decisions.probe --dataset <dataset.json> --sizes 0,100,all --out <out.json>
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from tools.decisions import questions

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-2"

BASE = {
    "one_off_op_boost": "当期（当四半期・当中間期・当連結会計年度）の営業利益またはセグメント利益に対し、固定資産や事業の売却益、補助金・助成金収入、または費用計上時期の見直し等の特殊要因による一過性のプラス押し上げ寄与が実際に発生しているか？（※特別利益のみに計上されている場合、営業外収益で費用と相殺されている場合、前年同期の一過性要因の反動・剥落である場合、または一般的な会計方針の説明にとどまる場合はNo）",
    "demand_pull_forward": "当期において、価格改定（値上げ）や制度改正前の駆け込み需要（取り込み需要）、または顧客側による前倒しの発注・材料確保によって、当期の売上が押し上げられている旨の記載があるか？（※前年同期に駆け込み需要や特需があった反動減の話である場合、または自社による仕入の前倒しである場合はNo）",
    "own_price_hike_benefit": "当期において、自社が提供する製品・サービスの価格改定（値上げ、公定価格・委託料の改定を含む）の実施や浸透が、当期の売上高または利益にプラスに寄与している旨の記載があるか？（※原材料や仕入コストの値上がりのみが記載されている場合はNo）",
    "price_hike_volume_drop": "自社の価格改定（値上げ）の影響によって、自社製品の販売数量が減少した（または売上の下押し要因となった）旨が明記されているか？（※価格改定を実施していても、価格改定を原因とする数量減が記載されていない場合はNo）",
    "prior_year_rebound_drop": "当期の売上高または利益（営業利益・経常利益・純利益・セグメント売上を含む）の前年比減少や下押し要因として、前年同期（前期）に発生していた大型案件、駆け込み需要・特需、猛暑特需、または一過性の売却益・補助金の反動減（剥落）が明記されているか？",
}


def call(api_key: str, text: str, qs: dict) -> tuple[dict, float]:
    body = json.dumps({"model": MODEL, "input": text, "questions": qs}, ensure_ascii=False).encode()
    req = urllib.request.Request(
        ENDPOINT, data=body, method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    while True:
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                out = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:2000]
            if e.code != 429:
                raise SystemExit(f"HTTP {e.code}: {detail}") from e
            print("429", detail[:200], flush=True)
            time.sleep(61)
            continue
        return out, (time.perf_counter() - t0) * 1000


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", required=True)
    p.add_argument("--sizes", default="0,100,all")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    key = os.environ["GEMINI_API_KEY"]
    data = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    base = {k: {"type": "noul", "instructions": v} for k, v in BASE.items()}
    v1 = list(questions.build().items())
    rows = []
    for size in args.sizes.split(","):
        n = len(v1) if size == "all" else int(size)
        qs = base | dict(v1[:n])
        for item in data:
            resp, ms = call(key, item["text"], qs)
            rows.append({
                "extra": n, "questions": len(qs), "code": item["code"], "chars": len(item["text"]),
                "ms": round(ms), "usage": resp.get("usage"), "answers": resp.get("answers"),
            })
            print(n, item["code"], round(ms), resp.get("usage"), flush=True)
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
