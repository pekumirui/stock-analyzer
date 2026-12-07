from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(sys.argv[1])
sys.path.insert(0, str(ROOT / "analyzer" / "agent_forecast"))
import pit  # noqa: E402

PL = {
    "NetSales": "net_sales", "CostOfSales": "cost_of_sales", "GrossProfit": "gross_profit",
    "SellingGeneralAndAdministrativeExpenses": "sga", "OperatingIncome": "operating_income",
    "OrdinaryIncome": "ordinary_income", "IncomeBeforeIncomeTaxes": "profit_before_tax",
    "ProfitLoss": "net_income", "ProfitLossAttributableToOwnersOfParent": "net_income",
}
BS = {
    "Assets": "total_assets", "NetAssets": "net_assets", "CurrentAssets": "current_assets",
    "Liabilities": "total_liabilities", "CurrentLiabilities": "current_liabilities", "CashAndDeposits": "cash_and_deposits",
}
FC = {"売上高": "net_sales", "営業利益": "operating_profit", "経常利益": "ordinary_profit",
      "当期純利益": "profit", "親会社株主に帰属する当期純利益": "profit", "1株当たり当期純利益(円)": "eps"}
CASES = [
    ("60360", "FY", date(2026, 6, 30), "2026-08-13T23:59:59", "6036"),
    ("27800", "Q1", date(2026, 6, 30), "2026-08-12T23:59:59", "2780"),
]
OUT = Path("/tmp/kab729/cmp")
OLD = Path("/tmp/kab729/old")


def main() -> None:
    src = pit.Sources(Path(sys.argv[2]))
    for code, pt, pe, as_of, old in CASES:
        t = pit.Target(code, pt, pe, pit.parse_as_of(as_of))
        pit.build(t, src, OUT, years=5)
        new = json.loads((OUT / t.id / "inputs/data/financials.json").read_text())
        ref = json.loads((OLD / old / "financials.json").read_text())
        same = diff = missing = 0
        print(f"== {code} {pt} {pe} as_of={as_of}")
        cum = {(c["period_start"], c["period_end"]): c for c in new["cumulative"]}
        for r in ref["cumulative"]:
            c = cum.get((r["period_start"], r["period_end"]))
            for el, item in PL.items():
                if el not in r["pl_cf"] or (el == "ProfitLoss" and "ProfitLossAttributableToOwnersOfParent" in r["pl_cf"]):
                    continue
                if c is None or item not in c["values"]:
                    missing += 1
                    print(f"  無い {r['period_end']} {el} 旧={r['pl_cf'][el]} 出どころ={r['source']}")
                    continue
                if abs(c["values"][item] - r["pl_cf"][el]) <= 0.05:
                    same += 1
                else:
                    diff += 1
                    print(f"  違う {r['period_start']}〜{r['period_end']} {el} 旧={r['pl_cf'][el]}（{r['source']}）"
                          f"新={c['values'][item]}（{[d['doc_id'] for d in c['docs']]}）")
        bs = {b["as_of"]: b for b in new["balance_sheet"]}
        for r in ref["balance_sheet"]:
            b = bs.get(r["as_of"])
            for el, item in BS.items():
                if el not in r["bs"]:
                    continue
                if b is None or item not in b["values"]:
                    missing += 1
                    print(f"  無い BS {r['as_of']} {el}")
                elif abs(b["values"][item] - r["bs"][el]) <= 0.05:
                    same += 1
                else:
                    diff += 1
                    print(f"  違う BS {r['as_of']} {el} 旧={r['bs'][el]} 新={b['values'][item]}")
        fcs = {}
        for s in new["summaries"]:
            for f in s["forecasts"]:
                if f["span"] == "FY":
                    fcs[(s["disclosed_at"][:10], f["fiscal_year_end"][:7])] = f
        for r in ref["company_forecasts"]:
            y, m = r["fiscal_year"].replace("年", "-").replace("月期", "").split("-")
            f = fcs.get((r["disclosed"], f"{y}-{int(m):02d}"))
            for label, key in FC.items():
                if label not in r:
                    continue
                if f is None or key not in f:
                    missing += 1
                    print(f"  無い 予想 {r['disclosed']} {r['fiscal_year']} {label}")
                elif abs(f[key] - r[label]) <= 0.05:
                    same += 1
                else:
                    diff += 1
                    print(f"  違う 予想 {r['disclosed']} {label} 旧={r[label]} 新={f[key]}")
        print(f"  一致 {same} / 違う {diff} / 新に無い {missing}")


if __name__ == "__main__":
    main()
