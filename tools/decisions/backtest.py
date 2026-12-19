"""質問ごとの確率と、次の決算までの対 TOPIX 超過リターンの関係を出す（KAB-877）。

    python -m tools.decisions.backtest --sample sample.jsonl --db features.db

四半期ごとに順位相関（IC）を出し、四半期をまたいで平均する。同じ四半期の銘柄は同じ地合いで動くので、
独立な標本は四半期の数とみなす。選ぶ期間（--split より前）と確かめる期間（以後）を分けて並べる。
"""

from __future__ import annotations

import argparse
import csv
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
    p.add_argument("--sectors", help="sectors.py の CSV。--neutral に要る")
    p.add_argument("--neutral", choices=("sector17", "sector33", "sector33+size"),
                   help="同じ四半期・同じ群の平均を、特徴と超過リターンの両方から引いてから比べる")
    p.add_argument("--version", choices=tuple(questions.SETS), default=questions.COMPACT_VERSION)
    p.add_argument("--only", choices=("good", "other"), help="好決算（営業利益が前年の 1.2 倍以上）だけ、またはそれ以外だけ")
    p.add_argument("--exclude", help="この JSONL にある短信を外す（質問選びに使った分を除いて確かめ直す）")
    args = p.parse_args()
    version = args.version
    excluded = set()
    if args.exclude:
        with open(args.exclude, encoding="utf-8") as f:
            excluded = {json.loads(line).get("doc_id") for line in f}

    docs = {}
    for line in Path(args.sample).open(encoding="utf-8"):
        r = json.loads(line)
        if "doc_id" not in r or r["doc_id"] in excluded:
            continue
        if args.only and r.get("good", True) != (args.only == "good"):
            continue
        if args.entry == "open":
            if not r["open_entry_ok"] or r["ret_open"] is None:
                continue
            r["excess"] = r["ret_open"] - r["topix_open"]
        else:
            r["excess"] = r["ret_close"] - r["topix_close"]
        docs[r["doc_id"]] = r
    group: dict[str, tuple] = {}
    if args.neutral:
        with open(args.sectors, encoding="utf-8") as f:
            sector = {r["code"]: r for r in csv.DictReader(f)}
        key = args.neutral.split("+")[0]
        caps: dict[str, list[float]] = defaultdict(list)
        for r in docs.values():
            caps[r["quarter"]].append(r["market_cap"] or 0)
        cut = {q: np.quantile(v, [1 / 3, 2 / 3]) for q, v in caps.items()}
        for d, r in docs.items():
            if r["code"] in sector and sector[r["code"]][key]:
                size = int(np.searchsorted(cut[r["quarter"]], r["market_cap"] or 0)) if "size" in args.neutral else 0
                group[d] = (r["quarter"], sector[r["code"]][key], size)
        members: dict[tuple, list[str]] = defaultdict(list)
        for d, g in group.items():
            members[g].append(d)
        group = {d: g for d, g in group.items() if len(members[g]) >= 3}
        docs = {d: r for d, r in docs.items() if d in group}

    def neutral(values: dict[str, float]) -> dict[str, float]:
        if not args.neutral:
            return values
        total: dict[tuple, list[float]] = defaultdict(list)
        for d, v in values.items():
            total[group[d]].append(v)
        return {d: v - float(np.mean(total[group[d]])) for d, v in values.items()}

    feats: dict[str, dict[str, float]] = defaultdict(dict)
    for doc_id, qid, prob in sqlite3.connect(args.db).execute(
            "select doc_id, qid, prob from answers where version = ?", (version,)):
        if doc_id in docs:
            feats[qid][doc_id] = prob
    docs = {d: r for d, r in docs.items() if d in next(iter(feats.values()), {})}
    scanned = set().union(*[set(v) for v in feats.values()]) if feats else set()
    ex = np.array([docs[d]["excess"] for d in scanned])
    print(f"短信 {len(scanned)} 件（{args.entry} で買う）  超過リターン 平均 {ex.mean():+.2%} 中央値 {np.median(ex):+.2%}")

    excess = neutral({d: docs[d]["excess"] for d in scanned})

    def table(feature: dict[str, float], label: str) -> None:
        out = [label]
        raw, feature = feature, neutral(feature)
        for name, keep in (("選ぶ", lambda q: q < args.split), ("確かめる", lambda q: q >= args.split)):
            rows = [(docs[d]["quarter"], x, excess[d]) for d, x in feature.items() if keep(docs[d]["quarter"])]
            ic, t, pos, n = _ic(rows)
            yes = [excess[d] for d, x in raw.items() if x >= 0.5 and keep(docs[d]["quarter"])]
            no = [excess[d] for d, x in raw.items() if x < 0.5 and keep(docs[d]["quarter"])]
            diff = np.mean(yes) - np.mean(no) if yes and no else float("nan")
            out.append(f"{name} IC {ic:+.3f} t {t:+.1f} 正 {pos}/{n} Yes {len(yes):4d} 差 {diff:+.2%}")
        print(" | ".join(out))

    table({d: docs[d]["op"] / docs[d]["op_prev"] for d in scanned
           if docs[d]["op"] and (docs[d]["op_prev"] or 0) > 0}, f"{'（数字）営業増益率':<42}")
    table({d: docs[d]["sales"] / docs[d]["sales_prev"] for d in scanned
           if docs[d]["sales"] and docs[d]["sales_prev"]}, f"{'（数字）増収率':<42}")
    for qid in questions.SETS[version]:
        if qid in feats:
            table(feats[qid], f"{qid:<42}")


if __name__ == "__main__":
    main()
