from __future__ import annotations

import copy
from typing import Any

PERIODS = ["FY25", "FY26", "FY27E", "FY28E", "FY29E"]
FORECAST = ["FY27E", "FY28E", "FY29E"]


def _row(row_id: str, section: str, kind: str, unit: str = "jpy_m", **extra: Any) -> dict[str, Any]:
    return {"id": row_id, "label": row_id, "sectionId": section, "kind": kind, "unit": unit, **extra}


def _scalar(row_id: str, section: str, value: float, unit: str = "pct", **extra: Any) -> dict[str, Any]:
    return _row(row_id, section, "input", unit, isScalar=True, scalarValue=value, **extra)


_SAMPLE: dict[str, Any] = {
    "schemaVersion": "1.0",
    "meta": {
        "code": "9999",
        "companyName": "見本株式会社",
        "market": "東証プライム",
        "fiscalYearEndMonth": 3,
        "asOfDate": "2026-12-11",
        "currentPrice": 200,
        "sharesIssued": 10_000_000,
        "treasuryShares": 0,
        "currency": "JPY",
        "amountUnit": "million",
        "sources": [{"title": "見本の決算短信", "date": "2026-05-10"}],
    },
    "periods": [
        {"id": "FY25", "label": "FY25.3", "type": "actual"},
        {"id": "FY26", "label": "FY26.3", "type": "actual"},
        {"id": "FY27E", "label": "FY27.3E", "type": "forecast", "isGuidance": True},
        {"id": "FY28E", "label": "FY28.3E", "type": "forecast"},
        {"id": "FY29E", "label": "FY29.3E", "type": "forecast"},
    ],
    "sections": [
        {"id": "drivers", "label": "前提", "tab": "drivers", "order": 1},
        {"id": "pl", "label": "PL", "tab": "statements", "order": 2},
        {"id": "cf", "label": "CF", "tab": "statements", "order": 3},
        {"id": "bs", "label": "BS", "tab": "statements", "order": 4},
        {"id": "dcf", "label": "DCF", "tab": "dcf", "order": 5},
    ],
    "rows": [
        _row("rev_growth", "drivers", "input", "pct", values={"FY27E": 0.10, "FY28E": 0.08, "FY29E": 0.05},
             slider={"min": -0.2, "max": 0.5, "step": 0.01, "featured": True}, note="会社計画に合わせた"),
        _row("op_margin", "drivers", "input", "pct", values={"FY27E": 0.20, "FY28E": 0.21, "FY29E": 0.22}),
        _scalar("tax_rate", "drivers", 0.30),
        _scalar("da_rate", "drivers", 0.10),
        _scalar("capex_ratio", "drivers", 0.06),
        _scalar("nwc_ratio", "drivers", 0.15),
        _scalar("payout", "drivers", 0.30),
        _row("revenue", "pl", "formula", values={"FY25": 900, "FY26": 1000}, formula="prev(revenue) * (1 + rev_growth)"),
        _row("revenue_yoy", "pl", "formula", "pct", parentId="revenue", formula="revenue / prev(revenue) - 1",
             applyFormulaToActuals=True),
        _row("op_income", "pl", "subtotal", values={"FY25": 170, "FY26": 190}, formula="revenue * op_margin"),
        _row("tax", "pl", "formula", values={"FY25": 51, "FY26": 57}, formula="if(op_income > 0, op_income * tax_rate, 0)"),
        _row("net_income", "pl", "total", values={"FY25": 119, "FY26": 133}, formula="op_income - tax"),
        _row("da", "cf", "formula", values={"FY26": 38}, formula="prev(ppe) * da_rate"),
        _row("capex", "cf", "formula", values={"FY26": 58}, formula="revenue * capex_ratio"),
        _row("nwc_change", "cf", "formula", values={"FY26": 15}, formula="nwc - prev(nwc)"),
        _row("dividends", "cf", "formula", values={"FY26": 40}, formula="net_income * payout"),
        _row("cfo", "cf", "subtotal", formula="net_income + da - nwc_change", applyFormulaToActuals=True),
        _row("cfi", "cf", "subtotal", formula="-capex", applyFormulaToActuals=True),
        _row("cff", "cf", "subtotal", formula="-dividends", applyFormulaToActuals=True),
        _row("net_cash_change", "cf", "total", formula="sum(cfo, cfi, cff)", applyFormulaToActuals=True),
        _row("cash", "bs", "formula", values={"FY25": 100, "FY26": 158}, formula="prev(cash) + net_cash_change"),
        _row("nwc", "bs", "formula", values={"FY25": 135, "FY26": 150}, formula="revenue * nwc_ratio"),
        _row("ppe", "bs", "formula", values={"FY25": 380, "FY26": 400}, formula="prev(ppe) + capex - da"),
        _row("total_assets", "bs", "total", formula="sum(cash, nwc, ppe)", applyFormulaToActuals=True),
        _row("debt", "bs", "formula", values={"FY25": 200, "FY26": 200}, formula="prev(debt)"),
        _row("equity", "bs", "formula", values={"FY25": 415, "FY26": 508}, formula="prev(equity) + net_income - dividends"),
        _row("total_liabilities_and_equity", "bs", "total", formula="debt + equity", applyFormulaToActuals=True),
        _row("bs_balance_check", "bs", "check", formula="total_assets - total_liabilities_and_equity",
             applyFormulaToActuals=True, tolerance=0.001),
        _scalar("wacc", "dcf", 0.08, slider={"min": 0.05, "max": 0.12, "step": 0.0025, "featured": True}),
        _scalar("terminal_growth", "dcf", 0.02),
        _scalar("shares_outstanding", "dcf", 10, "count"),
        _row("ufcf", "dcf", "formula", formula="op_income - tax + da - capex - nwc_change"),
        _row("discount_factor", "dcf", "formula", "ratio", values={"FY26": 1}, formula="prev(discount_factor) / (1 + wacc)"),
        _row("pv_ufcf", "dcf", "formula", isScalar=True, formula="npv(wacc, ufcf)"),
        _row("total_ufcf", "dcf", "formula", isScalar=True, formula="total(ufcf)"),
        _row("terminal_value", "dcf", "formula", isScalar=True,
             formula="last(ufcf) * (1 + terminal_growth) / (wacc - terminal_growth)"),
        _row("pv_terminal", "dcf", "formula", isScalar=True, formula="terminal_value * last(discount_factor)"),
        _row("enterprise_value", "dcf", "subtotal", isScalar=True, formula="pv_ufcf + pv_terminal"),
        _row("net_cash", "dcf", "formula", isScalar=True, formula='val(cash, "FY26") - val(debt, "FY26")'),
        _row("equity_value", "dcf", "total", isScalar=True, formula="enterprise_value + net_cash"),
        _row("share_price", "dcf", "total", "jpy", isScalar=True, formula="equity_value / shares_outstanding"),
    ],
    "scenarios": [
        {"id": "base", "label": "Base", "overrides": {}},
        {"id": "bull", "label": "Bull", "description": "増収と資本コスト低下",
         "overrides": {"rev_growth": {"FY27E": 0.15, "FY28E": 0.12}, "wacc": 0.075}},
        {"id": "bear", "label": "Bear",
         "overrides": {"rev_growth": {"FY27E": 0.02, "FY28E": 0.0, "FY29E": -0.03}, "op_margin": {"FY29E": 0.18}}},
    ],
    "kpiCards": [
        {"label": "理論株価", "rowId": "share_price", "compareTo": "currentPrice"},
        {"label": "営業利益", "rowId": "op_income", "periodId": "FY27E", "compareTo": "prevPeriod"},
        {"label": "BS チェック", "rowId": "bs_balance_check", "periodId": "FY29E"},
    ],
    "charts": [
        {"id": "pl", "title": "売上と営業利益", "type": "bar_line", "periodIds": PERIODS,
         "series": [{"rowId": "revenue", "chartType": "bar", "yAxis": "left"},
                    {"rowId": "op_margin", "label": "営業利益率", "chartType": "line", "yAxis": "right"}]},
    ],
    "sensitivity": {
        "title": "理論株価の感度",
        "targetRowId": "share_price",
        "rowParam": {"rowId": "wacc", "label": "WACC", "values": [0.07, 0.08, 0.09]},
        "colParam": {"rowId": "terminal_growth", "label": "永久成長率", "values": [0.01, 0.02, 0.03]},
    },
}


def sample_doc() -> dict[str, Any]:
    return copy.deepcopy(_SAMPLE)


def tiny_doc(rows: list[dict[str, Any]], periods: list[tuple[str, str]] | None = None, **extra: Any) -> dict[str, Any]:
    chosen = periods or [("A1", "actual"), ("A2", "actual"), ("F1", "forecast"), ("F2", "forecast"), ("F3", "forecast")]
    return {
        "schemaVersion": "1.0",
        "meta": copy.deepcopy(_SAMPLE["meta"]),
        "periods": [{"id": period_id, "label": period_id, "type": kind} for period_id, kind in chosen],
        "sections": [{"id": "s", "label": "s", "tab": "drivers", "order": 1}],
        "rows": [{"label": row["id"], "sectionId": "s", "unit": "ratio",
                  "kind": "formula" if "formula" in row else "input", **row} for row in rows],
        "scenarios": [],
        "kpiCards": [],
        "charts": [],
        **extra,
    }
