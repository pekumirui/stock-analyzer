import json
import sys
from pathlib import Path

from app.market.jquants import JQuantsClient

HERE = Path(__file__).resolve().parent
MILLION = 1_000_000


def mn(v: str) -> float:
    return round(float(v) / MILLION)


def pct(a: float, b: float) -> float:
    return round((a / b - 1) * 100, 1)


def ratio(a: float, b: float) -> float:
    return round(a / b * 100, 1)


def summaries(c: JQuantsClient, code: str) -> list[dict]:
    rows = sorted(c.fins_summary(code=code), key=lambda r: (r["DiscDate"], r.get("DiscTime", "")))
    return [r for r in rows if r["DocType"].startswith(("1Q", "2Q", "3Q", "FY"))]


def period(rows: list[dict], per: str, end: str) -> dict:
    return [r for r in rows if r["CurPerType"] == per and r["CurPerEn"] == end][-1]


def first_forecast(rows: list[dict], fy_end: str, key: str) -> float:
    prev_fy = [r for r in rows if r["CurPerType"] == "FY" and r["NxtFYEn"] == fy_end]
    return mn(prev_fy[-1][f"NxF{key}"])


def build(c: JQuantsClient) -> dict:
    t = {}

    s = summaries(c, "72030")
    q2, q1 = period(s, "2Q", "2026-09-30"), period(s, "1Q", "2026-06-30")
    p2, p1 = period(s, "2Q", "2025-09-30"), period(s, "1Q", "2025-06-30")
    t["toyota_h1"] = {
        "sales_mn": mn(q2["Sales"]), "op_mn": mn(q2["OP"]),
        "sales_yoy_pct": pct(float(q2["Sales"]), float(p2["Sales"])),
        "op_yoy_pct": pct(float(q2["OP"]), float(p2["OP"])),
    }
    op_q, op_pq = float(q2["OP"]) - float(q1["OP"]), float(p2["OP"]) - float(p1["OP"])
    t["toyota_q2_standalone"] = {
        "op_jul_sep_mn": round(op_q / MILLION), "op_jul_sep_yoy_pct": pct(op_q, op_pq),
        "fy_op_forecast_mn": mn(q2["FOP"]),
    }

    s = summaries(c, "68570")
    q2, q1 = period(s, "2Q", "2026-09-30"), period(s, "1Q", "2026-06-30")
    t["advantest_forecast"] = {
        "fy_op_forecast_initial_mn": first_forecast(s, "2027-03-31", "OP"),
        "fy_op_forecast_latest_mn": mn(q2["FOP"]),
        "h1_op_mn": mn(q2["OP"]),
        "h1_op_progress_pct": ratio(float(q2["OP"]), float(q2["FOP"])),
    }
    sales_q = float(q2["Sales"]) - float(q1["Sales"])
    t["advantest_qoq"] = {
        "sales_jul_sep_mn": round(sales_q / MILLION), "sales_apr_jun_mn": mn(q1["Sales"]),
        "sales_qoq_pct": pct(sales_q, float(q1["Sales"])),
    }

    s = summaries(c, "76850")
    q3, p3 = period(s, "3Q", "2026-09-30"), period(s, "3Q", "2025-09-30")
    t["buysell_margin"] = {
        "sales_mn": mn(q3["Sales"]), "op_mn": mn(q3["OP"]),
        "op_margin_pct": ratio(float(q3["OP"]), float(q3["Sales"])),
        "op_margin_prev_pct": ratio(float(p3["OP"]), float(p3["Sales"])),
        "op_progress_pct": ratio(float(q3["OP"]), float(q3["FOP"])),
    }

    s = summaries(c, "99830")
    fy = period(s, "FY", "2026-08-31")
    t["fastretailing_fy"] = {
        "sales_mn": mn(fy["Sales"]), "op_mn": mn(fy["OP"]), "cfo_mn": mn(fy["CFO"]),
        "cash_end_mn": mn(fy["CashEq"]), "next_fy_op_forecast_mn": mn(fy["NxFOP"]),
    }

    s = summaries(c, "30480")
    fy, pfy = period(s, "FY", "2026-08-31"), period(s, "FY", "2025-08-31")
    t["biccamera_fy"] = {
        "sales_mn": mn(fy["Sales"]), "ordinary_mn": mn(fy["OdP"]),
        "ordinary_yoy_pct": pct(float(fy["OdP"]), float(pfy["OdP"])),
        "equity_ratio_pct": round(float(fy["EqAR"]) * 100, 1),
        "next_fy_ordinary_forecast_mn": mn(fy["NxFOdP"]),
    }
    return t


def main() -> int:
    manual = json.loads((HERE / "truth_manual.json").read_text(encoding="utf-8"))
    with JQuantsClient() as c:
        truth = build(c) | manual
    (HERE / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    json.dump(truth, sys.stdout, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
