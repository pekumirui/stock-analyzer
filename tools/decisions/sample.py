"""数字の上で好決算の短信を四半期ごとに均等に抜き、本文と次の決算までの成績を JSONL で出す（KAB-877）。

本番の囲いで流す。

    ./run.sh prod-run tools/decisions/sample.py > sample.jsonl

- 対象: 訂正でない短信で、累計の営業利益が前年同期の 1.2 倍以上（両方とも黒字）
- 買い: 開示後の最初の終値（`first_trading_day` の日）。売り: 次の短信の `first_trading_day` の前営業日の終値
- 分割・併合は期間内の `adj_factor` の積で割って直す。配当は入れない（TOPIX も配当なし）
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from app.market.trading_days import first_trading_day

PER_QUARTER_TOTAL = 4000
MIN_GROWTH = 1.2
SEED = 877
PERIODS = {"Q1": "1Q", "Q2": "2Q", "Q3": "3Q", "FY": "FY"}


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _prev_year(d: str) -> str:
    return f"{int(d[:4]) - 1}{d[4:7]}"


def main() -> None:
    db_path = Path(os.environ["PROD_RO_DB"])
    stock = _ro(db_path)
    corpus = _ro(db_path.parent / "data" / "corpus" / "corpus.db")

    days = tuple(date.fromisoformat(r[0]) for r in stock.execute("select date from topix order by date"))
    topix = {
        date.fromisoformat(d): (o, c)
        for d, o, c in stock.execute("select date, open, close from topix")
    }

    # (code, 期の種類, 期末の年月) → (売上, 営業利益, 通期の営業利益予想)。同じ期は最初の開示を使う
    fin: dict[tuple[str, str, str], tuple] = {}
    for code, tp, end, sales, op, fy_op in stock.execute(
        "select code, type_of_period, period_end, net_sales, operating_profit, fy_operating_profit"
        " from statements where type_of_document like '%FinancialStatements%'"
        " and operating_profit is not null and period_end is not null"
        " order by disclosed_date, disclosed_time"
    ):
        fin.setdefault((code, tp, end[:7]), (sales, op, fy_op))

    docs_by_code: dict[str, list[tuple]] = defaultdict(list)
    seen: set[tuple[str, str, str]] = set()
    for doc_id, code, ptype, end, avail in corpus.execute(
        "select doc_id, code, period_type, period_end, available_at from documents"
        " where source = 'tdnet' and is_amendment = 0 and period_type is not null and period_end is not null"
        " order by available_at"
    ):
        key = (code, ptype, end)
        if key in seen:
            continue
        seen.add(key)
        docs_by_code[code].append((doc_id, ptype, end, datetime.fromisoformat(avail)))

    pool: dict[str, list[dict]] = defaultdict(list)
    counts = defaultdict(int)
    for code, docs in docs_by_code.items():
        for i, (doc_id, ptype, end, avail) in enumerate(docs):
            counts["docs"] += 1
            cur = fin.get((code, PERIODS[ptype], end[:7]))
            prev = fin.get((code, PERIODS[ptype], _prev_year(end)))
            if not cur or not prev:
                counts["no_numbers"] += 1
                continue
            if not (prev[1] > 0 and cur[1] >= prev[1] * MIN_GROWTH):
                continue
            counts["good"] += 1
            if i + 1 >= len(docs):
                counts["no_next"] += 1
                continue
            d0 = first_trading_day(avail, days)
            d_next = first_trading_day(docs[i + 1][3], days)
            if d0 is None or d_next is None:
                counts["no_day"] += 1
                continue
            exit_day = days[bisect_left(days, d_next) - 1]
            if exit_day <= d0:
                counts["no_span"] += 1
                continue
            quarter = f"{avail.year}Q{(avail.month - 1) // 3 + 1}"
            pool[quarter].append({
                "doc_id": doc_id, "code": code, "period_type": ptype, "period_end": end,
                "available_at": avail.isoformat(sep=" ", timespec="minutes"),
                "quarter": quarter, "d0": d0.isoformat(), "exit": exit_day.isoformat(),
                "open_entry_ok": avail.date() < d0 or avail.hour < 9,
                "sales": cur[0], "sales_prev": prev[0], "op": cur[1], "op_prev": prev[1], "fy_op_forecast": cur[2],
            })

    rng = random.Random(SEED)
    quota = PER_QUARTER_TOTAL // max(len(pool), 1)
    print(json.dumps({"meta": dict(counts), "pool": {q: len(v) for q, v in sorted(pool.items())}, "quota": quota}))

    for quarter in sorted(pool):
        rows = pool[quarter]
        rng.shuffle(rows)
        taken = 0
        for row in rows:
            if taken >= quota:
                break
            texts = dict(corpus.execute(
                "select section, text from latest_sections where source = 'tdnet' and doc_id = ?"
                " and section in ('results', 'outlook')", (row["doc_id"],)))
            if not texts.get("results"):
                continue
            px = stock.execute(
                "select date, open, close, adj_factor, market_cap from daily_prices"
                " where code = ? and date between ? and ? order by date", (row["code"], row["d0"], row["exit"])).fetchall()
            if not px or px[0][0] != row["d0"] or px[-1][0] != row["exit"] or not px[0][2] or not px[-1][2]:
                continue
            factor = 1.0
            for _, _, _, adj, _ in px[1:]:
                factor *= adj or 1.0
            d0, ex = date.fromisoformat(row["d0"]), date.fromisoformat(row["exit"])
            row["ret_close"] = px[-1][2] / px[0][2] / factor - 1
            row["ret_open"] = px[-1][2] / px[0][1] / factor - 1 if px[0][1] else None
            row["topix_close"] = topix[ex][1] / topix[d0][1] - 1
            row["topix_open"] = topix[ex][1] / topix[d0][0] - 1
            row["market_cap"] = px[0][4]
            row["days"] = len(px) - 1
            row["text"] = "【経営成績】\n" + texts["results"] + (
                "\n\n【今後の見通し】\n" + texts["outlook"] if texts.get("outlook") else "")
            sys.stdout.write(json.dumps(row, ensure_ascii=False) + "\n")
            taken += 1


if __name__ == "__main__":
    main()
