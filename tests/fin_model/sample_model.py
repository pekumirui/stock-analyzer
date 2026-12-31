from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

GUIDE = Path(__file__).resolve().parents[2] / "app" / "fin_model" / "guide.md"
V2_DOC = Path(__file__).with_name("v2_doc.json")
MARKET = {"price": 450, "netShares": 2_000_000, "marketCapM": 900, "netCashM": 100}
ACTUALS = {
    "quarters": {"2027-1Q": {"net_sales": 180, "operating_income": 35, "net_income": 26, "eps": 13}},
    "guidance": {"fy": "FY27", "net_sales": 950, "operating_income": 190, "net_income": 140, "eps": 70},
}


def row(key: str, formula: str | None = None, **extra: Any) -> dict[str, Any]:
    fields = {"id": key, "label": key, "basis": "決算資料", "kind": "input", "block": "kpi", "unit": "jpy_m", "agg": "sum"}
    if formula is not None:
        fields.update(kind="formula", formula=formula)
    return {**fields, **extra}


def forecast(row_id: str, low: float, high: float) -> dict:
    return {
        "nextQuarter": {"quarter": "2027-2Q", "drivers": [
            {"rowId": row_id, "source": "月次", "published": "2026-10-01", "observed": "増加",
             "assumption": "継続", "invalidate": "減少"},
        ]},
        "scenarios": [
            {"id": "bear", "label": "弱気", "overrides": {row_id: {"2027-2Q": low}}},
            {"id": "bull", "label": "強気", "overrides": {row_id: {"2027-2Q": high}}},
        ],
    }


def retarget(doc: dict, target: str) -> None:
    old = doc["nextQuarter"]["quarter"]
    doc["nextQuarter"]["quarter"] = target
    for case in doc["scenarios"]:
        if case["id"] in ("bear", "bull"):
            for cells in case["overrides"].values():
                cells[target] = cells.pop(old)


def sample_doc() -> dict[str, Any]:
    doc = {
        **forecast("staff", 90, 110),
        "schemaVersion": "2.0",
        "meta": {"code": "9556", "companyName": "テスト", "asOfDate": "2026-12-13", "fiscalYearEndMonth": 7},
        "horizon": {"startQuarter": "2026-3Q", "actualThrough": "2027-1Q", "endQuarter": "2028-4Q", "currentFy": "FY27"},
        "theses": [
            {"id": key, "title": title, "hypothesis": "採用増", "evidence": "説明資料", "nextQuarterCheck": "採用数",
             "rowIds": [key]} for key, title in [("staff", "人員"), ("net_sales", "売上")]
        ],
        "plAnchors": {
            "eps": {"formula": 'net_income * 1000000 / market("netShares")', "basis": "純利益と株数"},
            "net_income": {"formula": "operating_income * 0.75", "basis": "税率25%"},
            "operating_income": {"formula": "net_sales - cost", "basis": "費用控除"},
            "net_sales": {"formula": "staff * price", "basis": "人員と単価"},
        },
        "rows": [
            row("margin", "operating_income / net_sales", unit="pct", agg="formula"),
            row("cost", block="pl_breakdown", parentAnchor="operating_income", values={"FY27": 640, "FY28": 800}),
            row("staff", unit="count", agg="end", step=1, values={"FY27": 100, "FY28": 120}),
            row("price", agg="avg", values={"FY27": 2, "FY28": 2.5}),
        ],
    }
    doc["scenarios"].insert(0, {"id": "slow", "label": "採用難", "overrides": {"staff": {"2027-4Q": 95, "FY28": 110}}})
    return doc


def tiny_doc(rows: list[dict[str, Any]]) -> dict[str, Any]:
    doc = sample_doc()
    doc["rows"] = [*rows, row("expense", "60")]
    doc["theses"][0]["rowIds"] = ["eps"]
    doc["horizon"]["startQuarter"] = "2027-1Q"
    doc["horizon"]["endQuarter"] = "2027-4Q"
    doc["plAnchors"]["net_sales"]["formula"] = "100"
    doc["plAnchors"]["operating_income"]["formula"] = "net_sales - expense"
    doc.update(forecast("expense", 65, 55))
    return doc


def guide_example() -> dict[str, Any]:
    [block] = re.findall(r"```json\n(.*?)\n```", GUIDE.read_text(encoding="utf-8"), re.S)
    return json.loads(block)


def v2_doc(code: str = "9556") -> dict[str, Any]:
    doc = json.loads(V2_DOC.read_text(encoding="utf-8"))
    doc["meta"]["code"] = code
    return doc


@pytest.fixture(name="engine")
def engine_fixture():
    import app.fin_model as fm

    return fm


def core_cases(doc: dict | None = None) -> list[dict]:
    return [case for case in (doc or v2_doc())["scenarios"] if case["id"] in {"bear", "bull"}]


def report_doc() -> dict[str, Any]:
    return {
        "schemaVersion": "1.0",
        "stance": "neutral",
        "stanceReason": "受注残の消化が 2 四半期続けば強気、採用が計画を下回れば慎重に変える",
        "bullSurvived": [{"claim": "受注残が売上の 1.5 年分ある", "evidence": "決算説明資料の受注残 1,500 百万円"}],
        "bearSurvived": [{"claim": "採用難で売上が伸びない", "evidence": "期末人員が計画を 5% 下回った"}],
        "rejected": [{"side": "bull", "claim": "単価が毎年 10% 上がる", "reason": "過去 3 年の単価の伸びは 3% 前後"}],
        "sections": {
            "summary": "**中立**。受注は強いが人が足りない。",
            "business": "受託開発が売上の 8 割。",
            "recentResults": "1Q は売上 180 百万円、営業利益 35 百万円。",
            "growth": "人員 × 単価で伸びる。",
            "financials": "ネットキャッシュ 100 百万円。配当性向 30%。",
            "debate": "ブルの受注残は残り、ベアの採用難も残った。",
            "outlook": "次の決算では期末人員と単価を見る。",
        },
        "sources": [{"title": "会社の採用ページ", "url": "https://example.com/recruit", "date": "2026-12-01"}],
    }
