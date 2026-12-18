"""質問ごとの確率と、次の決算までの対 TOPIX 超過リターンの関係を出す（KAB-877）。

    python -m tools.decisions.backtest --sample sample.jsonl --db features.db

四半期ごとに順位相関（IC）を出し、四半期をまたいで平均する。同じ四半期の銘柄は同じ地合いで動くので、
独立な標本は四半期の数とみなす。選ぶ期間（--split より前）と確かめる期間（以後）を分けて並べる。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

import numpy as np

from tools.decisions import questions


def _rank(a: np.ndarray) -> np.ndarray:
    """同順位は平均の順位にする。確率は 0 付近に固まるので同順位が多い。"""
    _, inv, cnt = np.unique(a, return_inverse=True, return_counts=True)
    last = np.cumsum(cnt)
    return ((last - cnt + 1 + last) / 2)[inv]


def _spearman(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.corrcoef(_rank(x), _rank(y))[0, 1])


def _ic(rows: list[tuple[str, float, float]]) -> tuple[float, float, int, int]:
    """(四半期, 特徴, 超過リターン) → 四半期ごとの IC の平均・t 値・正の四半期数・四半期数。"""
    by_q: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for q, x, y in rows:
        by_q[q].append((x, y))
    ics = []
    for pairs in by_q.values():
        x, y = np.array(pairs).T
        if len(pairs) >= 30 and np.ptp(x) > 0:
            ics.append(_spearman(x, y))
    if len(ics) < 2:
        return float("nan"), float("nan"), 0, len(ics)
    ics = np.array(ics)
    return ics.mean(), ics.mean() / (ics.std(ddof=1) / np.sqrt(len(ics))), int((ics > 0).sum()), len(ics)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sample", required=True)
    p.add_argument("--db", required=True)
    p.add_argument("--split", default="2025Q1")
    p.add_argument("--entry", choices=("close", "open"), default="close")
    args = p.parse_args()
    version = questions.COMPACT_VERSION

    docs = {}
    for line in Path(args.sample).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if "doc_id" not in r:
            continue
        if args.entry == "open":
            if not r["open_entry_ok"] or r["ret_open"] is None:
                continue
            r["excess"] = r["ret_open"] - r["topix_open"]
        else:
            r["excess"] = r["ret_close"] - r["topix_close"]
        docs[r["doc_id"]] = r
    feats: dict[str, dict[str, float]] = defaultdict(dict)
    for doc_id, qid, prob in sqlite3.connect(args.db).execute(
            "select doc_id, qid, prob from answers where version = ?", (version,)):
        if doc_id in docs:
            feats[qid][doc_id] = prob
    scanned = set().union(*[set(v) for v in feats.values()]) if feats else set()
    ex = np.array([docs[d]["excess"] for d in scanned])
    print(f"短信 {len(scanned)} 件（{args.entry} で買う）  超過リターン 平均 {ex.mean():+.2%} 中央値 {np.median(ex):+.2%}")

    def table(feature: dict[str, float], label: str) -> None:
        out = [label]
        for name, keep in (("選ぶ", lambda q: q < args.split), ("確かめる", lambda q: q >= args.split)):
            rows = [(docs[d]["quarter"], x, docs[d]["excess"]) for d, x in feature.items() if keep(docs[d]["quarter"])]
            ic, t, pos, n = _ic(rows)
            yes = [y for _, x, y in rows if x >= 0.5]
            no = [y for _, x, y in rows if x < 0.5]
            diff = np.mean(yes) - np.mean(no) if yes and no else float("nan")
            out.append(f"{name} IC {ic:+.3f} t {t:+.1f} 正 {pos}/{n} Yes {len(yes):4d} 差 {diff:+.2%}")
        print(" | ".join(out))

    table({d: docs[d]["op"] / docs[d]["op_prev"] for d in scanned}, f"{'（数字）営業増益率':<42}")
    table({d: docs[d]["sales"] / docs[d]["sales_prev"] for d in scanned
           if docs[d]["sales"] and docs[d]["sales_prev"]}, f"{'（数字）増収率':<42}")
    for qid in questions.COMPACT:
        if qid in feats:
            table(feats[qid], f"{qid:<42}")


if __name__ == "__main__":
    main()
